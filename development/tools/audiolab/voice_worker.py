"""Speech Broker local voice provider. One UTF-8 JSON request per line."""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))  # python -I, never import from the host's cwd

from audiolab.voice import MAX_SECONDS, RATE, Voice, VoiceError, check_time, is_local

MAX_LINE = 65536
REQUEST_FIELDS = {"version", "id", "op", "timeoutMs", "args"}


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate key")
    return data


def reject_constant(_):
    raise ValueError("Invalid number")


def failure(key, code, message):
    return {"version": 1, "id": key, "ok": False, "error": {"code": code, "message": message}}


def discard_result(reply, code, message):
    """Even a late or oversized transcript cannot undo confirmed playback."""
    result = reply.get("result")
    played = result.get("playback") if isinstance(result, dict) else None
    if (isinstance(played, dict) and set(played) == {"played", "outputId", "audioMs", "sampleRate"}
            and played["played"] is True and played["sampleRate"] == RATE
            and type(played["audioMs"]) is int and 0 < played["audioMs"] <= MAX_SECONDS * 1000
            and isinstance(played["outputId"], str) and 0 < len(played["outputId"]) <= 96
            and played["outputId"].isprintable()):
        return {**reply, "result": {"playback": played,
                                    "listenError": {"code": code, "message": message}}}
    return failure(reply["id"], code, message)


def handle(raw, voice, used):
    key = None
    started = time.monotonic()
    try:
        request = json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                             parse_constant=reject_constant)
        if not isinstance(request, dict) or not isinstance(request.get("id"), str) or not re.fullmatch(
                r"[A-Za-z0-9._:-]{1,96}", request["id"]):
            raise ValueError()
        key = request["id"]
        if (set(request) != REQUEST_FIELDS or type(request["version"]) is not int
                or request["version"] != 1 or type(request["timeoutMs"]) is not int
                or not 100 <= request["timeoutMs"] <= 180000
                or not isinstance(request["op"], str) or not isinstance(request["args"], dict)):
            raise ValueError()
    except (ValueError, RecursionError):
        return failure(key, "invalid_request", "Invalid v1 request")
    if key in used:
        return failure(key, "invalid_request", "Request id already used")
    used.add(key)
    deadline = started + request["timeoutMs"] / 1000
    try:
        result = voice.perform(key, request["op"], request["args"], deadline)
    except VoiceError as error:
        return failure(key, error.code, str(error))
    except Exception:
        # Do not leak paths, transcripts or exception text on the protocol stream.
        return failure(key, "internal_error", "Voice operation failed")
    reply = {"version": 1, "id": key, "ok": True, "result": result}
    try:
        check_time(deadline)
    except VoiceError as exc:
        return discard_result(reply, exc.code, str(exc))
    return reply


def serve(reader, writer, voice):
    used = set()
    while raw := reader.readline(MAX_LINE + 1):
        if len(raw) > MAX_LINE or not raw.endswith(b"\n"):
            while raw and not raw.endswith(b"\n"):
                raw = reader.readline(MAX_LINE + 1)
            reply = failure(None, "invalid_request", "Oversized or incomplete frame")
        else:
            reply = handle(raw, voice, used)
        try:
            line = json.dumps(reply, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
            if len(line) >= MAX_LINE:
                raise ValueError()
        except (ValueError, TypeError, RecursionError):
            fallback = discard_result(reply, "internal_error", "Invalid or oversized result")
            line = json.dumps(fallback, allow_nan=False).encode()
        writer.write(line + b"\n")
        writer.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "audio.json")
    parser.add_argument("--listen-lock", type=Path)
    options = parser.parse_args()
    if any(p and not is_local(p) for p in (options.config, options.listen_lock)):
        parser.error("Use absolute local paths")
    # A missing local model must never cause an implicit Hub request.
    os.environ["HF_HUB_OFFLINE"] = "1"
    # Keep library diagnostics off the wire, including native writes to fd 1.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as output:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        voice = Voice(options.config, options.listen_lock)
        serve(sys.stdin.buffer, output, voice)


if __name__ == "__main__":
    main()
