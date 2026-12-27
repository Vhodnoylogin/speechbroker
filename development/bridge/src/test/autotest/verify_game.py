"""Cross-check one completed game_check.py run. Print only aggregate test facts."""
import argparse
import json
from pathlib import Path
import sys


def require(condition, message):
    if not condition:
        raise ValueError(message)


def run_directory(receipt):
    """A queue timeout is not a game run. Do not infer restoration from it."""
    run = receipt.get("run")
    if receipt.get("code") == "queue_wait_expired":
        detail = receipt.get("queueWait")
        require(receipt.get("result") == "blocked" and not run and receipt.get("launchAttempts") == []
                and isinstance(detail, dict) and detail.get("phase") in ("queue", "host"),
                "Inconsistent queue receipt. Check the original ticket before taking further action")
        closed = detail.get("withdrawn") is True and receipt.get("launchNoticeClosed") is True
        action = ("Automatic request withdrawn" if closed else
                  "Check queueWait.id on the board before submitting another request")
        raise ValueError(f"Wait expired before launch ({detail['phase']}). {action}")
    if not run and receipt.get("reason") == "Dashboard wait expired before launch":
        raise ValueError("Wait expired before launch. Verify withdrawal on the board")
    require(isinstance(run, str) and run.strip(), "Receipt has no game run directory")
    return Path(run)


def check_record(row):
    require(type(row["id"]) is int and 1 <= row["id"] <= 4, "Unexpected utterance ID")
    require(row["isFinal"] is True and row["topic"] == "world", "No final world utterance")
    require(row["engineId"] == "whisper-ru-small", "Unexpected model")
    phrase = row.get("textCandidate", row["text"])
    require(isinstance(phrase, str) and isinstance(row["text"], str), "Invalid command text")
    require(phrase.strip().casefold().rstrip(".!?") == "закрой дверь", "Unexpected command")
    if "textCandidate" in row:
        require(row["text"].encode("cp1251") == phrase.encode("utf-8"),
                "Display candidate does not represent the raw Papyrus text")
    require(row["winner"] == "DemoGreedy", "Different subscriber won the utterance")
    score = row["subscribers"]["DemoGreedy"]["vocabularyScore"]
    require(type(score) in (int, float) and 0.5 < score <= 1, "Vocabulary did not match the winner")
    require(type(row["latencyMs"]) is int and row["latencyMs"] > 0, "Model timing is missing")
    return row["latencyMs"], score


def check_history(snapshots, records):
    # Polls may be empty while waiting. Compare the last observation from
    # each stage with the final snapshot, including the raw Papyrus text.
    for kind in ("speech.door_recognition", "speech.door_awards"):
        earlier = snapshots.get(kind)
        require(isinstance(earlier, list) and len(earlier) == len(records), "Missing or incomplete " + kind)
        for row, final in zip(earlier, records, strict=True):
            require(type(row["id"]) is int and row["id"] == final["id"] and row["text"] == final["text"],
                    "Utterance identity changed during " + kind)
            score = row["vocabularyScore"]
            require(type(score) in (int, float) and score == final["subscribers"]["DemoGreedy"]["vocabularyScore"],
                    "Vocabulary score changed during " + kind)
            if kind == "speech.door_awards":
                require(row["isWinner"] is True, "Winning bid not confirmed")


def verify(receipt, state, steps, turns=1, *, published_ids=None):
    require(type(turns) is int and turns in (1, 2), "Unsupported number of turns")
    require(receipt["result"] == "passed", "Scenario did not pass")
    require(receipt["launchNoticeClosed"] is True, "Launch ticket is still open")
    require(receipt["restored"] is True and state["done"] is True and state["restored"] is True
            and state["restoreErrors"] == [], "Restoration incomplete")
    game = state["gameTermination"]
    require(game["kind"] == "normal_close" and type(game["exitCode"]) is int and game["exitCode"] == 0,
            "Game did not close normally")
    saved = None
    requested = None
    completed = False
    observed = None
    snapshots = {}
    for step in steps:
        if step["kind"] == "original-save-comparison":
            saved = step["status"]
            require(saved == "unchanged", "Original saves changed")
        if step["kind"] == "platform-speech-roundtrip-requested":
            require(requested is None, "Multiple self-test requests")
            requested = step["token"]
            require(type(requested) is int and requested > 0, "Invalid self-test token")
        if step["kind"] == "platform-speech-roundtrip-observation" and step["completed"] is True:
            require(not completed and type(step["token"]) is int and requested == step["token"],
                    "Duplicate or unrelated Papyrus reply")
            completed = True
        if step["kind"] == "platform-speech-native-records":
            require(completed and observed is None, "Unrelated or repeated speech snapshot")
            require(step["noTextInjection"] is True and step["noBidsSubmitted"] is True, "Injected input")
            kind = step["observation"]
            if kind == "speech.door_recognition":
                require("speech.door_awards" not in snapshots, "Recognition after the award check")
            if kind in ("speech.door_recognition", "speech.door_awards"):
                snapshots[kind] = step["records"]
                continue
            require(kind == "speech.utterances", "Unexpected speech observation")
            records = step["records"]
            require(isinstance(records, list) and len(records) == turns,
                    "Unexpected utterance count in the sampled range")
            observed = [check_record(row) for row in records]
            ids = [row["id"] for row in records]
            require(ids == sorted(set(ids)), "Duplicate or unordered utterance IDs")
            require(published_ids is None or published_ids == ids,
                    "Native publications disagree with Papyrus utterance IDs")
            check_history(snapshots, records)
    require(saved == "unchanged", "Original saves were not verified")
    require(completed, "Papyrus roundtrip was not proven")
    require(observed is not None, "Final record missing")
    return observed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path, help="JSON output of the managed run")
    parser.add_argument("--turns", type=int, choices=(1, 2), default=1)
    parser.add_argument("--fixture", type=Path, help="Also verify file capture and native publications")
    args = parser.parse_args()
    receipt = json.loads(args.receipt.read_text(encoding="utf-8-sig"))
    try:
        run = run_directory(receipt)
    except ValueError as error:
        parser.error(str(error))
    state = json.loads((run / "state.json").read_text(encoding="utf-8"))
    require(state["id"] == run.name, "Run ID does not match the directory")
    published, audio = None, ""
    if args.fixture:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import check_capture
        published, detail = check_capture.check_run(args.fixture, state, run, args.turns)
        audio = f", {detail}"
    with (run / "steps.jsonl").open(encoding="utf-8") as stream:
        readings = verify(receipt, state, (json.loads(line) for line in stream), args.turns,
                          published_ids=published)
    timings = ", ".join(f"{latency} ms (DemoGreedy {score:.3f})" for latency, score in readings)
    print(f"PASS {state['gameEdition']} with Papyrus roundtrip and {len(readings)} final world record(s), "
          f"whisper-ru-small {timings}{audio}, normal exit 0, restored, saves unchanged, ticket closed")


if __name__ == "__main__":
    main()
