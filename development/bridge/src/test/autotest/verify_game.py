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


def labels():
    table = Path(__file__).resolve().parents[4] / "bridge/localization/speechbroker.log.russian.txt"
    return dict(line.split("\t", 1) for line in table.read_text(encoding="utf-8-sig").splitlines()
                if line.startswith("$SPEECHBROKER_") and "\t" in line)


def matches(raw, expected):
    return isinstance(raw, str) and (raw == expected or raw.encode("cp1251") == expected.encode("utf-8"))


def radio_tie(row):
    # The two scripts must actually have tied. Simply observing DemoShared
    # as the winner would also succeed if the other script never bid.
    reasons = labels()
    greedy, shared = (row["subscribers"][name] for name in ("DemoGreedy", "DemoShared"))
    for vote in (greedy, shared):
        score = vote["vocabularyScore"]
        require(type(score) in (int, float) and score == 1.0, "Expected two exact vocabulary matches")
    require(matches(row["outcome"], "DemoShared - " + reasons["$SPEECHBROKER_REASON_SHARED_TAKES_TIE"]),
            "The award did not settle a tie on one phrase")
    require(matches(greedy["denial"], reasons["$SPEECHBROKER_REASON_LOST_AND_GREEDY"]) and shared["denial"] == "",
            "Exclusivity did not explain the losing bid")


def no_bids(row):
    # Empty winner flags alone can also mean that bidding is still open.
    reasons = labels()
    expected = reasons["$SPEECHBROKER_WORD_NOBODY"] + " - " + reasons["$SPEECHBROKER_REASON_NO_BIDS"]
    require(row["winner"] == "" and matches(row["outcome"], expected),
            "Expected a settled auction without any bids for the prohibition")
    for name in ("DemoGreedy", "DemoShared"):
        vote = row["subscribers"][name]
        require(type(vote["vocabularyScore"]) in (int, float) and vote["vocabularyScore"] == 0
                and vote["denial"] == "", "A subscriber matched or bid on the prohibition")


def check_record(row, *, radio=False, negative=False, recorded=False, model="small"):
    require(type(row["id"]) is int and 1 <= row["id"] <= 4, "Unexpected utterance ID")
    require(row["isFinal"] is True and row["topic"] == "world", "No final world utterance")
    require(model in ("small", "turbo") and row["engineId"] == "whisper-ru-" + model, "Unexpected model")
    phrase = row.get("textCandidate", row["text"])
    require(isinstance(phrase, str) and isinstance(row["text"], str), "Invalid command text")
    heard = phrase.strip().casefold().rstrip(".!?")
    # Turbo can quote an entire command. Ignore one balanced outer pair
    # for comparison only. Keep the raw bid and Papyrus text unchanged.
    if len(heard) >= 2 and (heard[0], heard[-1]) in (("«", "»"), ('"', '"')):
        heard = heard[1:-1].rstrip(".!?")
    if recorded and model == "small":
        # The original Small check measures the marker, not verb accuracy.
        words = heard.split()
        require(len(words) == 3 and words[:2] == ["дверьми", "не"]
                and words[2].isalpha() and words[2] not in ("не", "нет"), "Recorded negation changed")
    elif recorded:
        require(heard == "дверьми не хлопай", "Recorded Turbo phrase changed")
    else:
        expected = "не закрывай дверь" if negative else "проверка связи" if radio else "закрой дверь"
        require(heard == expected, "Unexpected command")
    if "textCandidate" in row:
        require(row["text"].encode("cp1251") == phrase.encode("utf-8"),
                "Display candidate does not represent the raw Papyrus text")
    require(type(row["latencyMs"]) is int and row["latencyMs"] > 0, "Model timing is missing")
    if negative or recorded:
        no_bids(row)
        return row["latencyMs"], 0.0
    winner = "DemoShared" if radio else "DemoGreedy"
    require(row["winner"] == winner, "Different subscriber won the utterance")
    if radio:
        radio_tie(row)
    score = row["subscribers"][winner]["vocabularyScore"]
    require(type(score) in (int, float) and 0.5 < score <= 1, "Vocabulary did not match the winner")
    return row["latencyMs"], score


def check_history(snapshots, records):
    # Polls may be empty while waiting. Compare the last observation from
    # each stage with the final snapshot, including the raw Papyrus text.
    kinds = (("speech.bid_outcomes",) if "speech.bid_outcomes" in snapshots
             else ("speech.door_recognition", "speech.door_awards"))
    for kind in kinds:
        earlier = snapshots.get(kind)
        require(isinstance(earlier, list) and len(earlier) == len(records), "Missing or incomplete " + kind)
        for row, final in zip(earlier, records, strict=True):
            require(type(row["id"]) is int and row["id"] == final["id"] and row["text"] == final["text"],
                    "Utterance identity changed during " + kind)
            if kind == "speech.bid_outcomes":
                expected = [final["winner"]] if final["winner"] else []
                require(row["winners"] == expected, "Unexpected recipient list")
                continue
            score = row["vocabularyScore"]
            require(type(score) in (int, float) and score == final["subscribers"]["DemoGreedy"]["vocabularyScore"],
                    "Vocabulary score changed during " + kind)
            if kind == "speech.door_awards":
                require(row["isWinner"] is True, "Winning bid not confirmed")


def check_loaded_plugins(result):
    """MO2 may list active 1.71 plugins which the VR runtime has skipped."""
    rows = result.get("plugins")
    require(isinstance(rows, list) and type(result.get("count")) is int and len(rows) == result["count"],
            "Incomplete runtime plugin list")
    loaded = {}
    for row in rows:
        name, index = row.get("name"), row.get("index")
        require(isinstance(name, str) and name and type(index) is int and 0 <= index < 255
                and name.casefold() not in loaded and index not in loaded.values(), "Ambiguous runtime plugin")
        loaded[name.casefold()] = index
    require("speechbroker.esp" in loaded and "speechbrokerdemo.esp" in loaded
            and loaded["speechbroker.esp"] < loaded["speechbrokerdemo.esp"],
            "Check VR ESL Support and the runtime order of the Speech Broker plugins")


def verify(receipt, state, steps, turns=1, *, published_ids=None, radio=False, model="small"):
    if model == "paused":
        require(type(turns) is int and turns == 0 and not radio and published_ids is None,
                "Unexpected audio in paused check")
    else:
        require(type(turns) is int and turns in (1, 2, 3, 4), "Unsupported number of turns")
        require((turns in (2, 3, 4) if radio else turns in (1, 2)), "Unexpected count for the radio fixture")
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
    vr = state.get("gameEdition") == "vr"
    checked_plugins = False
    for step in steps:
        if vr and step["kind"] == "new-game-loaded-plugins":
            require(not checked_plugins, "Repeated runtime plugin report")
            check_loaded_plugins(step["result"])
            checked_plugins = True
        if step["kind"] == "original-save-comparison":
            saved = step["status"]
            require(saved == "unchanged", "Original saves changed")
        if step["kind"] == "platform-speech-roundtrip-requested":
            require(not vr or checked_plugins, "Missing VR runtime plugin report before roundtrip")
            require(requested is None, "Multiple self-test requests")
            requested = step["token"]
            require(type(requested) is int and requested > 0, "Invalid self-test token")
        if step["kind"] == "platform-speech-roundtrip-observation" and step["completed"] is True:
            require(not completed and type(step["token"]) is int and requested == step["token"],
                    "Duplicate or unrelated Papyrus reply")
            completed = True
        if step["kind"] == "platform-speech-native-records":
            require(model != "paused", "Unexpected speech records in paused check")
            require(completed and observed is None, "Unrelated or repeated speech snapshot")
            require(step["noTextInjection"] is True and step["noBidsSubmitted"] is True, "Injected input")
            kind = step["observation"]
            if kind == "speech.door_recognition":
                require("speech.door_awards" not in snapshots, "Recognition after the award check")
            polls = ("speech.bid_outcomes",) if radio else ("speech.door_recognition", "speech.door_awards")
            if kind in polls:
                snapshots[kind] = step["records"]
                continue
            require(kind == "speech.utterances", "Unexpected speech observation")
            records = step["records"]
            require(isinstance(records, list) and len(records) == turns,
                    "Unexpected utterance count in the sampled range")
            observed = [check_record(row, model=model, radio=radio and i == turns - 1,
                                     negative=turns >= 3 and i == turns - 2, recorded=turns == 4 and i == 1)
                        for i, row in enumerate(records)]
            ids = [row["id"] for row in records]
            require(ids == sorted(set(ids)), "Duplicate or unordered utterance IDs")
            require(published_ids is None or published_ids == ids,
                    "Native publications disagree with Papyrus utterance IDs")
            check_history(snapshots, records)
    require(saved == "unchanged", "Original saves were not verified")
    require(completed, "Papyrus roundtrip was not proven")
    if model == "paused":
        return []
    require(observed is not None, "Final record missing")
    return observed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path, help="JSON output of the managed run")
    parser.add_argument("--turns", type=int, choices=(1, 2, 3, 4))
    parser.add_argument("--model", choices=("small", "turbo", "paused"), default="small")
    parser.add_argument("--fixture", type=Path, help="Also verify file capture and native publications")
    parser.add_argument("--full-vocabulary", action="store_true", help="Check all 40 hints for the entire replay")
    args = parser.parse_args()
    paused = args.model == "paused"
    if args.full_vocabulary and (paused or not args.fixture):
        parser.error("--full-vocabulary needs a replay --fixture")
    if paused and (not args.fixture or args.turns is not None):
        parser.error("Use --model paused with --fixture and no --turns")
    args.turns = 0 if paused else args.turns or 1
    receipt = json.loads(args.receipt.read_text(encoding="utf-8-sig"))
    try:
        run = run_directory(receipt)
    except ValueError as error:
        parser.error(str(error))
    state = json.loads((run / "state.json").read_text(encoding="utf-8"))
    require(state["id"] == run.name, "Run ID does not match the directory")
    published, audio = None, ""
    radio = False
    if args.fixture:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import check_capture
        if paused:
            detail = check_capture.check_inputs(args.fixture, state, paused=True)
        else:
            published, detail = check_capture.check_run(args.fixture, state, run, args.turns, model=args.model,
                                                       full_vocabulary=args.full_vocabulary)
            radio = (args.fixture / "radio-check.wav").is_file()
        audio = f", {detail}"
    with (run / "steps.jsonl").open(encoding="utf-8") as stream:
        readings = verify(receipt, state, (json.loads(line) for line in stream), args.turns,
                          published_ids=published, radio=radio, model=args.model)
    if paused:
        print(f"PASS {state['gameEdition']} with listening paused and Papyrus roundtrip{audio}, "
              "normal exit 0, restored, saves unchanged, ticket closed")
        return
    winners = ("DemoGreedy", "DemoShared") if radio else ("DemoGreedy",) * args.turns
    if args.turns >= 3:
        winners = ("DemoGreedy",) + ("no bids",) * (args.turns - 2) + ("DemoShared",)
    if args.turns == 4 and args.model == "small":
        audio += ", recorded marker checked independently of verb accuracy"
    timings = ", ".join(f"{latency} ms ({winner} {score:.3f})"
                        for winner, (latency, score) in zip(winners, readings, strict=True))
    print(f"PASS {state['gameEdition']} with Papyrus roundtrip and {len(readings)} final world record(s), "
          f"whisper-ru-{args.model} {timings}{audio}, normal exit 0, restored, saves unchanged, ticket closed")


if __name__ == "__main__":
    main()
