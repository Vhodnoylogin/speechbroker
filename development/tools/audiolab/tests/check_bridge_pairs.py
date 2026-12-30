"""Send declared Russian pairs and joined forms through the offline C++ bridge."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dialogue_examples import CHECK_PAIRS, NEGATION_PAIRS

SUBSCRIBER = "test.pairs"


def cases(pairs):
    for affirmative, negative in pairs:
        if re.sub(r"\bне ", "", negative.lower()) != affirmative.lower():
            raise ValueError(f"Expected a single paired marker in {negative!r}")
        yield affirmative, affirmative
        yield negative, negative
        yield re.sub(r"\bне ", "не", negative.lower()), None
        if " не " in negative:
            # Remove an intervening comma too. It would still separate
            # the marker in "пожалуйста,не выключай свет".
            yield re.sub(r"[^\w\s]? не ", "не ", negative), None


def verify(report, expected):
    # Count a wrong bid even when the auction rejected it for low confidence.
    blocks = re.split(r"(?m)^utterance \d+: ", report)[1:]
    if len(blocks) != len(expected):
        raise RuntimeError(f"Expected {len(expected)} snapshots and found {len(blocks)}")
    errors = []
    for block, (heard, declared) in zip(blocks, expected):
        if not block.startswith(f"'{heard}'\n"):
            raise RuntimeError(f"Missing or modified utterance for {heard!r}")
        bids = re.findall(r"(?m)^    bids +: (\d+)$", block)
        winners = re.findall(r"(?m)^    won +: (.*)$", block)
        phrases = re.findall(r"(?m)^        test\.pairs .*  phrase '(.*)'$", block)
        if (bids != ["1" if declared else "0"] or winners != [SUBSCRIBER if declared else "nobody"]
                or phrases != ([declared] if declared else [])):
            errors.append(f"{heard!r} bids={bids} phrases={phrases} winners={winners}")
    if errors:
        raise RuntimeError(f"{len(errors)} unexpected decisions\n" + "\n".join(errors[:10]))


def run_host(host, vocabulary, expected):
    host = host.resolve(strict=True)
    subscriber = {"namespace": SUBSCRIBER, "topics": ["world"], "vocabulary": vocabulary}
    scenario = {"name": "Paired Russian commands",
                "steps": [{"text": text} for text, _ in expected]}
    with tempfile.TemporaryDirectory(prefix="speechbroker-pairs-") as tmp:
        root = Path(tmp)
        (root / "mods").mkdir()
        for path, body in (("mods/pairs.json", subscriber), ("steps.json", scenario)):
            (root / path).write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        subprocess.run([host, "--subscribers", "mods", "--scenario", "steps.json",
                        "--config", "settings.json", "--report", "result.txt"],
                       cwd=root, stdout=subprocess.DEVNULL, timeout=2 * len(expected) + 30, check=True)
        verify((root / "result.txt").read_text(encoding="utf-8"), expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", type=Path, help="Built speechbroker-host executable")
    args = parser.parse_args()
    pairs = NEGATION_PAIRS + CHECK_PAIRS
    expected = list(cases(pairs))
    run_host(args.host, [phrase for pair in pairs for phrase in pair], expected)
    print(f"PASS {2 * len(pairs)} exact declarations, {len(expected) - 2 * len(pairs)} "
          "joined forms without a bid")


if __name__ == "__main__":
    main()
