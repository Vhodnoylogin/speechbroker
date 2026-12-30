"""Offline checks for the source-side fixture and result verifier."""
import copy
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_build
import check_capture
import game_check
import prepare_trial
import verify_game


class FixtureTests(unittest.TestCase):
    def test_lfs_pointer_does_not_leave_an_empty_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            take = Path(directory) / "unavailable.wav"
            take.write_bytes(b"version https://git-lfs.github.com/spec/v1\n")
            output = Path(directory) / "disposable"
            args = ["game_check.py", "--edition", "se", "--output", str(output)]
            error = io.StringIO()
            with patch.object(game_check, "TAKE", take), patch.object(sys, "argv", args), \
                    redirect_stderr(error), self.assertRaises(SystemExit) as rejected:
                game_check.main()
            self.assertEqual(rejected.exception.code, 2)
            self.assertIn("Git LFS", error.getvalue())
            self.assertFalse(output.exists())

    def test_fresh_fixture_cannot_replace_previous_files(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "disposable"
            args = ["game_check.py", "--edition", "vr", "--turns", "2", "--output", str(output), "--papyrus"]
            with patch.object(sys, "argv", args):
                game_check.main()
                self.assertEqual((output / "speech-test.wav").read_bytes(), game_check.recording_bytes(55, 2))
                self.assertEqual({p.name: p.read_bytes() for p in (output / "psc").iterdir()},
                                 game_check.papyrus_sources())
                old = output / "scenario.json"
                old.write_bytes(b"keep")
                with self.assertRaises(FileExistsError):
                    game_check.main()
                self.assertEqual(old.read_bytes(), b"keep")

    def test_only_demo_dialogs_change(self):
        copies = game_check.papyrus_sources()
        count = 0
        for component in ("bridge", "subscribers/demo"):
            for script in (game_check.DEVELOPMENT / component / "papyrus").glob("*.psc"):
                before = script.read_bytes().splitlines(keepends=True)
                after = copies.pop(script.name).splitlines(keepends=True)
                for source, result in zip(before, after, strict=True):
                    if source == result:
                        continue
                    self.assertEqual(component, "subscribers/demo")
                    self.assertTrue(source.lstrip().startswith(b"Debug.MessageBox("))
                    self.assertEqual(result, source.replace(b"Debug.MessageBox(", b"Debug.Trace(", 1))
                    count += 1
        self.assertEqual(count, 7)
        self.assertFalse(copies)

    def test_full_vocabulary_changes_only_hints_in_the_test_observer(self):
        normal = game_check.papyrus_sources()
        expanded = game_check.papyrus_sources(full_vocabulary=True)
        name = "SpeechBrokerDemoObserver.psc"
        observer = expanded.pop(name).decode("utf-8-sig").splitlines()
        plain = normal.pop(name).decode("utf-8-sig").splitlines()
        self.assertEqual(normal, expanded)
        start = observer.index("    string[] hints = new string[37]")
        end = observer.index('    SpeechBroker.RegisterVocabulary("DemoObserver", hints)')
        self.assertEqual(plain, observer[:start] + observer[end + 1:])
        self.assertEqual(end - start, 38)
        hints = set()
        for i, line in enumerate(observer[start + 1:end]):
            self.assertTrue(line.startswith(f'    hints[{i}] = "'))
            hints.add(line.split('"')[1])
        self.assertEqual(len(hints), 37)
        self.assertFalse(hints.intersection({"закрой дверь", "дверьми не хлопай",
                                             "не закрывай дверь", "проверка связи"}))
        with self.assertRaises(ValueError):
            game_check.full_observer(b"missing declaration")

    def test_refuse_unexpected_demo_dialogs(self):
        read = Path.read_bytes

        def changed(script):
            contents = read(script)
            if script.stem == "SpeechBrokerDemoObserver":
                contents += b'\n  Debug.MessageBox("Extra dialog")\n'
            return contents

        with patch.object(Path, "read_bytes", changed), self.assertRaisesRegex(ValueError, "demo dialogs"):
            game_check.papyrus_sources()

    def test_test_settings_cannot_select_a_live_device_or_remote_model(self):
        configs = game_check.cpu_settings()
        self.assertFalse(configs["speechbroker.json"]["log"]["speechText"])
        voice = configs["speechbroker-voice.json"]
        capture = voice["ears"]["capture"]
        self.assertEqual((capture["source"], capture["file"]), ("file", "speech-test.wav"))
        self.assertTrue(capture["filePaced"])
        self.assertFalse(capture["fileLoop"])
        self.assertFalse(capture["device"]["allowDefault"])
        self.assertEqual(capture["device"]["input"], [])
        self.assertFalse(voice["models"]["arbiter"]["logSpeechText"])
        self.assertEqual({key for key, value in voice["models"]["allow"].items()
                          if value is True}, {"child"})
        self.assertFalse(configs["whisper-ru.json"]["enabled"])
        small = configs["whisper-ru-small.json"]
        self.assertTrue(small["enabled"] and small["requireSums"])
        self.assertEqual(small["child"]["device"], "cpu")
        self.assertEqual(small["budgetMs"], 8000)

    def test_no_world_changes_or_second_selftest(self):
        for edition, cell in (("se", "QASmoke"), ("vr", "RealmLorkhan")):
            plan = game_check.scenario(edition, 55)
            self.assertTrue(plan["requireSaveCustody"])
            self.assertEqual(plan["cell"], cell)
            self.assertEqual(plan.get("startMode") == "new-game", edition == "vr")
            actions = []
            for step in plan["steps"]:
                if step["tool"] == "inspect":
                    self.assertEqual(step["args"], {"kind": "scene"})
                    continue
                self.assertEqual(step["tool"], "platform")
                request = step["args"]["request"]
                if step["args"]["operation"] == "world.read":
                    self.assertTrue(request["observation"].startswith("speech."))
                else:
                    self.assertEqual(step["args"]["operation"], "object.perform")
                    self.assertNotIn("poll", step)
                    actions.append(request)
            self.assertEqual(actions, [{"action": "speech.event_roundtrip.request",
                                        "target": "speech-broker", "count": 1}])

    def test_materialized_take_is_unchanged_between_silences(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "test.wav"
            game_check.recording(target, 5)
            with wave.open(str(game_check.TAKE)) as clip, wave.open(str(target)) as out:
                self.assertEqual(out.getparams()[:3], (1, 2, 16000))
                self.assertEqual(out.readframes(80000), bytes(160000))
                self.assertEqual(out.readframes(clip.getnframes()), clip.readframes(clip.getnframes()))
                self.assertEqual(out.readframes(48001), bytes(96000))
            with self.assertRaises(FileExistsError):
                game_check.recording(target, 5)

    def test_sdk_metadata(self):
        for name in check_build.PLUGINS:
            fields = [1, 0x10000, name.encode(), 2, 5, 0x01070680]
            check_build.check_version(name, check_build.VERSION.pack(*fields))
            for index, value in ((0, 0), (1, 0), (2, b"Other"), (3, 0), (4, 1), (5, 0x01064920)):
                modified = fields.copy()
                modified[index] = value
                with self.assertRaises(ValueError):
                    check_build.check_version(name, check_build.VERSION.pack(*modified))

    def test_separate_turns_and_one_selftest(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "double.wav"
            game_check.recording(target, 5, 2)
            with wave.open(str(game_check.TAKE)) as clip, wave.open(str(target)) as out:
                samples = clip.readframes(clip.getnframes())
                expected = bytes(32000 * 5) + samples + bytes(32000 * 6) + samples + bytes(32000 * 3)
                self.assertEqual(out.readframes(out.getnframes()), expected)
        for edition in ("se", "vr"):
            steps = game_check.scenario(edition, 55, 2)["steps"]
            self.assertEqual(sum(s["args"].get("operation") == "object.perform" for s in steps), 1)
            checks = {rule["path"]: rule.get("equals") for step in steps for rule in step["assert"]}
            self.assertEqual(checks["speech.recognition.doorTextCount"], 2)
            self.assertEqual(checks["speech.auction.doorGreedyAwardCount"], 2)

    def test_radio_fixture_uses_an_explicit_second_clip(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "self-test.wav"
            samples = b"\x03\x10" * 16000
            source.write_bytes(game_check.encode_wav(samples))
            output = Path(directory) / "input"
            args = ["game_check.py", "--edition", "se", "--output", str(output), "--turns", "2",
                    "--radio-wav", str(source), "--lead-seconds", "10"]
            with patch.object(sys, "argv", args):
                game_check.main()
            self.assertEqual(source.read_bytes(), (output / "radio-check.wav").read_bytes())
            self.assertEqual((output / "speech-test.wav").read_bytes(),
                             game_check.recording_bytes(10, 2, samples))
            steps = json.loads((output / "scenario.json").read_text(encoding="utf-8"))["steps"]
            self.assertEqual(sum(s["args"].get("operation") == "object.perform" for s in steps), 1)
            self.assertEqual(steps[-2]["args"]["request"]["subscriberNamespaces"],
                             ["DemoGreedy", "DemoShared"])
            self.assertEqual(steps[-2]["assert"], [{"path": "speech.auction.awardedCount", "equals": 2}])
            for bad in (source.read_bytes() + b"extra", game_check.encode_wav(bytes(500))):
                source.write_bytes(bad)
                with self.assertRaises(ValueError):
                    game_check.worker_samples(source)
            with self.assertRaises(ValueError):
                game_check.recording_bytes(10, 1, samples)

    def test_prohibition_is_between_positive_controls_and_pinned_by_the_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            first, middle, last = b"\x03\x10" * 8000, b"\x02\x10" * 9000, b"\x01\x10" * 12000
            door, negative, radio = [base / f"{name}.wav" for name in ("door", "negative", "radio")]
            for path, data in ((door, first), (negative, middle), (radio, last)):
                path.write_bytes(game_check.encode_wav(data))
            target = base / "prepared"
            args = ["game_check.py", "--edition", "vr", "--output", str(target), "--turns", "3",
                    "--negative-wav", str(negative), "--radio-wav", str(radio), "--lead-seconds", "10"]
            with patch.object(game_check, "TAKE", door), patch.object(sys, "argv", args):
                game_check.main()
                self.assertEqual(prepare_trial.check_replay(target, "vr"), 3)
                gap = bytes(game_check.BYTES_PER_SECOND * game_check.TURN_GAP_SECONDS)
                samples = bytes(320000) + first + gap + middle + gap + last + bytes(96000)
                self.assertEqual((target / "speech-test.wav").read_bytes(), game_check.encode_wav(samples))
                plan = json.loads((target / "scenario.json").read_text(encoding="utf-8"))
                self.assertEqual(plan["steps"][-2]["assert"], [{"path": "speech.auction.awardedCount", "equals": 2}])
                (target / "negative-check.wav").write_bytes(game_check.encode_wav(last))
                with self.assertRaisesRegex(ValueError, "unmodified test recording"):
                    prepare_trial.check_replay(target, "vr")
            for turns, final, inserted in ((1, None, middle), (2, last, middle), (3, None, middle), (3, last, None)):
                with self.assertRaises(ValueError):
                    game_check.recording_bytes(10, turns, final, negative=inserted)

    def test_four_turn_replay_pins_the_recorded_prohibition_separately(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            door, recorded, synthetic, radio = [root / (name + ".wav")
                                               for name in ("door", "recorded", "synthetic", "radio")]
            clips = [bytes((n, 0)) * 8000 for n in range(1, 5)]
            for path, pcm in zip((door, recorded, synthetic, radio), clips, strict=True):
                path.write_bytes(game_check.encode_wav(pcm))
            target = root / "test"
            args = ["game_check.py", "--edition", "se", "--output", str(target), "--turns", "4",
                    "--negative-wav", str(synthetic), "--radio-wav", str(radio), "--lead-seconds", "10"]
            with patch.object(game_check, "TAKE", door), patch.object(game_check, "RECORDED", recorded), \
                    patch.object(sys, "argv", args):
                game_check.main()
                self.assertEqual(prepare_trial.check_replay(target, "se"), 4)
                gap = bytes(game_check.BYTES_PER_SECOND * game_check.TURN_GAP_SECONDS)
                expected = bytes(320000) + gap.join(clips) + bytes(96000)
                self.assertEqual((target / "speech-test.wav").read_bytes(), game_check.encode_wav(expected))
                recorded.write_bytes(game_check.encode_wav(clips[2]))
                with self.assertRaisesRegex(ValueError, "unmodified test recording"):
                    prepare_trial.check_replay(target, "se")

    def test_recorded_phase_moves_only_the_second_clip_and_is_verified(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            door, recorded, negative, radio = [root / f"{i}.wav" for i in range(4)]
            audio = [bytes((i, 0)) * (8000 + 64 * (i == 1)) for i in range(1, 5)]
            for file, data in zip((door, recorded, negative, radio), audio, strict=True):
                file.write_bytes(game_check.encode_wav(data))
            with patch.object(game_check, "TAKE", door), patch.object(game_check, "RECORDED", recorded):
                for phase in (0, 10, 21, 64, 319):
                    target = root / str(phase)
                    args = ["game_check.py", "--edition", "vr", "--turns", "4", "--output", str(target),
                            "--negative-wav", str(negative), "--radio-wav", str(radio), "--lead-seconds", "5",
                            "--recorded-phase", str(phase)]
                    with patch.object(sys, "argv", args):
                        game_check.main()
                    self.assertEqual(prepare_trial.check_replay(target, "vr"), 4)
                    start = 2 * (80000 + 8000 + 96000 + phase)
                    gap = bytes(192000)
                    expected = (bytes(160000) + audio[0] + bytes(192000 + 2 * (phase - 64)) + audio[1]
                                + bytes(192000 - 2 * (phase - 64)) + audio[2] + gap + audio[3] + bytes(96000))
                    self.assertEqual(expected.index(audio[1]), start)
                    self.assertEqual((target / "speech-test.wav").read_bytes(), game_check.encode_wav(expected))
                    for bad in ("true", "null", "-1", "320", str((phase + 1) % 320)):
                        (target / "recorded-phase.json").write_text(bad, encoding="utf-8")
                        with self.assertRaises(ValueError):
                            prepare_trial.check_replay(target, "vr")
                for phase in (True, 0.0, -1, 320):
                    with self.assertRaises(ValueError):
                        game_check.recording_bytes(5, 4, audio[3], negative=audio[2], recorded_phase=phase)
                with self.assertRaises(ValueError):
                    game_check.recording_bytes(5, 3, audio[3], negative=audio[2], recorded_phase=10)

    def test_library_format_matters_even_under_the_right_name(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "versionlib-1-7-104-0.bin"
            for version in (2, 5):
                path.write_bytes(struct.pack("<5I", version, 1, 7, 104, 0))
                if version == 2:
                    with self.assertRaises(ValueError):
                        check_build.check_library("se", path)
                else:
                    check_build.check_library("se", path)
            csv = path.with_name("version-1-4-15-0.csv")
            csv.write_bytes(b"id,offset\r\n15189,0.290.1\r\n")
            check_build.check_library("vr", csv)
            with self.assertRaises(ValueError):
                check_build.check_library("vr", path)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        table = check_capture.labels()
        source = r"D:\demo\speech-test.wav"

        def entry(key, *args):
            message = table["LOG_" + key].format(*args)
            return "[2026-12-27 01:02:03.004] [global log] [info] " + message + "\r\n"

        self.entry = entry
        self.events = [
            entry("EARS_DEVICE", source, 16000, 1, 16000),
            entry("PROBE_SENT", "whisper-ru-small", 1, 1000),
            entry("MODEL_INVENTS", "whisper-ru-small").replace("[info]", "[warning]"),
            entry("EARS_PASS", 1, 1, table["WORD_PASS_INTERIM"], 1500, 300, 0),
            entry("EARS_PASS", 1, 2, table["WORD_PASS_FINAL"], 1500, 1600, 0),
            entry("PIECE_NUMBERED", 1, 1, 0, 0, 0.85),
            entry("CAPTURE_FILE_END", source, 80000)]

    def test_probe_and_file_accounting(self):
        ids, summary = check_capture.verify("".join(self.events), 80000, 1)
        self.assertEqual(ids, [1])
        self.assertIn("text isolated", summary)
        self.assertNotIn("demo", summary)
        self.events[2] = self.entry("MODEL_PROBE_PASSED", "whisper-ru-small")
        ids, summary = check_capture.verify("".join(self.events), 80000, 1)
        self.assertEqual(ids, [1])
        self.assertIn("probe silent", summary)

    def test_full_vocabulary_must_cover_every_pass_in_the_native_log(self):
        full = self.entry("VOCABULARY", 40)
        partial = self.entry("VOCABULARY", 3)
        start, first, rest = "".join(self.events[:3]), self.events[3], "".join(self.events[4:])
        log = start + partial + full + first + full + rest
        ids, result = check_capture.verify(log, 80000, 1, full_vocabulary=True)
        self.assertEqual(ids, [1])
        self.assertIn("40 active hints", result)
        for before, middle in (("", ""), (partial, full), (full + partial, ""),
                               (full, partial + full), ("player text " + full, "")):
            with self.subTest(before=before, middle=middle), self.assertRaisesRegex(ValueError, "40 active"):
                check_capture.verify(start + before + first + middle + rest, 80000, 1, full_vocabulary=True)

    def test_requested_model_must_match_probe_and_result(self):
        original = "".join(self.events)
        with self.assertRaises(ValueError):
            check_capture.verify(original, 80000, 1, model="turbo")
        turbo = original.replace("whisper-ru-small", "whisper-ru-turbo")
        self.assertEqual(check_capture.verify(turbo, 80000, 1, model="turbo")[0], [1])
        with self.assertRaises(ValueError):
            check_capture.verify(turbo, 80000, 1)

    def test_reject_partial_capture_missing_or_repeated_events(self):
        for n in range(len(self.events)):
            for count in (0, 2):
                events = self.events[:n] + [self.events[n]] * count + self.events[n + 1:]
                with self.subTest(index=n, count=count), self.assertRaises(ValueError):
                    check_capture.verify("".join(events), 80000, 1)
        with self.assertRaises(ValueError):
            check_capture.verify("".join(self.events), 80001, 1)
        with self.assertRaises(ValueError):
            check_capture.verify("".join(self.events).replace("speech-test.wav", "other.wav"), 80000, 1)
        self.events[2] = self.events[2].replace("[warning] ", "[warning] echoed text ")
        with self.assertRaises(ValueError):
            check_capture.verify("".join(self.events), 80000, 1)

    def test_reject_dropped_samples_and_refinements(self):
        label = check_capture.labels()["WORD_PASS_FINAL"]
        for n, replacement in (
                (4, self.entry("EARS_PASS", 1, 2, label, 1500, 1600, 1)),
                (5, self.entry("PIECE_NUMBERED", 2, 2, 1, 0, 0.85)),
                (5, self.entry("PIECE_NUMBERED", 2, 2, 0, 1, 0.85))):
            events = self.events.copy()
            events[n] = replacement
            with self.assertRaises(ValueError):
                check_capture.verify("".join(events), 80000, 1)

    def test_paused_dispatch_needs_bound_core_and_adapter_without_audio(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            scenario = root / "scenario.json"
            scenario.write_text(json.dumps(game_check.scenario("se", 55, paused=True)))
            pins = dict(configurationSha256="1" * 64, scenarioPlanSha256="2" * 64,
                        scenarioBytesSha256=check_capture.digest(scenario), executorSourceSha256="3" * 64)
            (root / "pins.json").write_text(json.dumps(pins))
            adapter = root / "SpeechBrokerVoiceAdapter.dll"
            adapter.write_bytes(b"adapter")
            core = root / "speechbroker.json"
            core.write_text('{"adapters":{"listen":false}}')
            staged = [dict(destination=check_capture.PLUGINS + "devbench/config.json", sha256="a" * 64)]
            actual = [dict(staged[0], destination="D:/Demo/Overwrite/" + staged[0]["destination"])]
            vfs = [dict(path=folder + p.name, real=str(p), sha256=check_capture.digest(p))
                   for folder, p in ((check_capture.HOME, core), (check_capture.PLUGINS, adapter))]
            trial = dict(game_edition="se", overwrite="D:/Demo/Overwrite", staged_plugins=staged, vfs_pins=vfs)
            state = dict(gameEdition="se", dispatchInputs=dict(pins, verifiedFields=list(pins)),
                         preparedInputsAtDispatch=dict(stagedPlugins=actual), configuration=trial)

            def check():
                (root / "trial.json").write_text(json.dumps(trial))
                return check_capture.check_inputs(root, state, paused=True)

            self.assertIn(check_capture.digest(adapter)[:12], check())
            with self.assertRaises(ValueError):
                check_capture.check_inputs(root, state)
            extra = dict(destination=check_capture.VOICE + "speech-test.wav", sha256="b" * 64)
            staged.append(extra)
            actual.append(dict(extra, destination="D:/Demo/Overwrite/" + extra["destination"]))
            with self.assertRaisesRegex(ValueError, "only DevBench"):
                check()
            staged.pop()
            actual.pop()
            core.write_text('{"adapters":{"listen":true}}')
            with self.assertRaisesRegex(ValueError, "changed since dispatch"):
                check()
            vfs[0]["sha256"] = check_capture.digest(core)
            with self.assertRaisesRegex(ValueError, "not paused"):
                check()

    def test_dispatch_must_refer_to_this_wav_and_adapter(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            wav = root / "speech-test.wav"
            scenario = root / "scenario.json"
            wav.write_bytes(b"private test audio")
            scenario.write_bytes(b"{}")
            pins = dict(configurationSha256="1" * 64, scenarioPlanSha256="2" * 64,
                        scenarioBytesSha256=check_capture.digest(scenario), executorSourceSha256="3" * 64)
            (root / "pins.json").write_text(json.dumps(pins))
            staged = [dict(destination=check_capture.PLUGINS + "SpeechBrokerVoiceAdapter.dll", sha256="a" * 64),
                      dict(destination=check_capture.VOICE + wav.name, sha256=check_capture.digest(wav))]
            trial = dict(game_edition="se", overwrite=r"D:\demo\overwrite", staged_plugins=staged)
            (root / "trial.json").write_text(json.dumps(trial))
            actual = [dict(row, destination="D:/Demo/Overwrite/" + row["destination"]) for row in staged]
            state = dict(gameEdition="se", dispatchInputs=dict(pins, verifiedFields=list(pins)),
                         preparedInputsAtDispatch=dict(stagedPlugins=actual))
            self.assertIn("aaaaaaaaaaaa", check_capture.check_inputs(root, state))
            for key in pins:
                changed = copy.deepcopy(state)
                changed["dispatchInputs"][key] = "0" * 64
                with self.subTest(key=key), self.assertRaises(ValueError):
                    check_capture.check_inputs(root, changed)
            for replacement in (actual[:1], actual + actual[:1], [dict(actual[0], sha256="0" * 64), actual[1]]):
                changed = dict(state, preparedInputsAtDispatch=dict(stagedPlugins=replacement))
                with self.assertRaises(ValueError):
                    check_capture.check_inputs(root, changed)
            wav.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                check_capture.check_inputs(root, state)


class ResultTests(unittest.TestCase):
    def setUp(self):
        self.receipt = dict(result="passed", restored=True, launchNoticeClosed=True)
        self.state = dict(done=True, restored=True, restoreErrors=[],
                          gameTermination=dict(kind="normal_close", exitCode=0))
        self.record = dict(id=1, topic="world", winner="DemoGreedy", engineId="whisper-ru-small",
                           latencyMs=2250, isFinal=True, text="Закрой дверь.",
                           subscribers={"DemoGreedy": {"vocabularyScore": 1.0}})
        seen = dict(id=1, text=self.record["text"], vocabularyScore=1.0)
        self.steps = [
            dict(kind="platform-speech-roundtrip-requested", token=8),
            dict(kind="platform-speech-roundtrip-observation", token=8, completed=True),
            dict(kind="platform-speech-native-records", observation="speech.door_recognition",
                 records=[seen], noTextInjection=True, noBidsSubmitted=True),
            dict(kind="platform-speech-native-records", observation="speech.door_awards",
                 records=[dict(seen, isWinner=True)], noTextInjection=True, noBidsSubmitted=True),
            dict(kind="platform-speech-native-records", observation="speech.utterances",
                 records=[self.record], noTextInjection=True, noBidsSubmitted=True),
            dict(kind="original-save-comparison", status="unchanged")]

    def test_vr_requires_plugins_in_the_game_before_roundtrip(self):
        state = dict(self.state, gameEdition="vr")
        report = dict(kind="new-game-loaded-plugins",
                      result=dict(count=2, plugins=[dict(name="SpeechBroker.esp", index=7),
                                                    dict(name="SpeechBrokerDemo.esp", index=8)]))

        def check(rows):
            return verify_game.verify(self.receipt, state, rows)

        self.assertEqual(check([report, *self.steps]), [(2250, 1.0)])
        for rows in (self.steps, [*self.steps, report], [report, report, *self.steps]):
            with self.assertRaises(ValueError):
                check(rows)
        for field, value in (("name", "SkyrimVR.esm"), ("name", "speechbroker.esp"), ("index", 7),
                             ("index", 6), ("index", False), ("index", 255)):
            changed = copy.deepcopy(report)
            changed["result"]["plugins"][1][field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                check([changed, *self.steps])

    def test_paused_receipt_still_requires_roundtrip_and_restoration(self):
        steps = self.steps[:2] + self.steps[-1:]

        def check(rows):
            return verify_game.verify(self.receipt, self.state, rows, 0, model="paused")

        self.assertEqual(check(steps), [])
        for changed in (steps[1:], steps[:-1], steps[::2], self.steps):
            with self.assertRaises(ValueError):
                check(changed)
        with self.assertRaises(ValueError):
            verify_game.verify(self.receipt, self.state, steps, 0, model="turbo")

    def test_no_run_or_inferred_restoration_after_queue_timeout(self):
        old = dict(result="blocked", reason="Dashboard wait expired before launch")
        with self.assertRaisesRegex(ValueError, "Verify withdrawal"):
            verify_game.run_directory(old)
        for phase in ("queue", "host"):
            receipt = dict(result="blocked", code="queue_wait_expired", launchAttempts=[],
                           queueWait=dict(id="private-id", phase=phase, withdrawn=False))
            for withdrawn, closed in ((False, False), (True, False), (False, True), (True, True)):
                receipt["queueWait"]["withdrawn"] = withdrawn
                receipt["launchNoticeClosed"] = closed
                expected = "Automatic request withdrawn" if withdrawn and closed else "Check queueWait.id"
                with self.assertRaisesRegex(ValueError, expected) as error:
                    verify_game.run_directory(receipt)
                self.assertNotIn("private-id", str(error.exception))
            with self.assertRaisesRegex(ValueError, "Inconsistent queue receipt"):
                verify_game.run_directory(dict(receipt, launchAttempts=[{}]))
        with self.assertRaisesRegex(ValueError, "no game run"):
            verify_game.run_directory({"result": "blocked"})
        self.assertEqual(verify_game.run_directory({"run": "owned"}), Path("owned"))

    def test_turbo_requires_its_own_engine_id(self):
        with self.assertRaises(ValueError):
            verify_game.check_record(self.record, model="turbo")
        turbo = dict(self.record, engineId="whisper-ru-turbo")
        self.assertEqual(verify_game.check_record(turbo, model="turbo"), (2250, 1.0))
        with self.assertRaises(ValueError):
            verify_game.check_record(turbo)

    def test_turbo_keeps_complete_prohibitions_even_when_quoted(self):
        row = dict(self.record, engineId="whisper-ru-turbo", winner="", outcome="никто - никто не заявился",
                   subscribers={name: dict(vocabularyScore=0, denial="") for name in ("DemoGreedy", "DemoShared")})

        def check(text, *, recorded=False):
            return verify_game.check_record(dict(row, text=text), model="turbo",
                                            recorded=recorded, negative=not recorded)

        for phrase in ("«Не закрывай дверь».", '"Не закрывай дверь!"', "Не закрывай дверь"):
            self.assertEqual(check(phrase), (2250, 0.0))
        for phrase in ("«Закрывай дверь».", "«Не закрывай дверь.", '«Не закрывай дверь".',
                       "Не «закрывай дверь».", "«Не закрывай дверь» потом."):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                check(phrase)
        self.assertEqual(check("Дверьми не хлопай.", recorded=True), (2250, 0.0))
        for phrase in ("Дверьми хлопай.", "Не дверьми хлопай.", "Дверьми не хвапать."):
            with self.subTest(phrase=phrase), self.assertRaises(ValueError):
                check(phrase, recorded=True)

    def test_related_final_record_and_restoration(self):
        with self.assertRaisesRegex(ValueError, "Native publications"):
            verify_game.verify(self.receipt, self.state, self.steps, published_ids=[2])
        self.assertEqual(verify_game.verify(self.receipt, self.state, self.steps), [(2250, 1.0)])
        for key, value in (("id", True), ("topic", "dialogue"), ("winner", "DemoShared"),
                           ("engineId", "fake"), ("latencyMs", 0), ("isFinal", False),
                           ("text", "проверка связи"), ("subscribers", {"DemoGreedy": {"vocabularyScore": .5}})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_game.check_record({**self.record, key: value})

    def test_display_candidate_must_match_raw_text(self):
        original = self.record["text"]
        row = dict(self.record, text=original.encode("utf-8").decode("cp1251"), textCandidate=original)
        self.assertEqual(verify_game.check_record(row), (2250, 1.0))
        with self.assertRaises(ValueError):
            verify_game.check_record(dict(row, text="другие слова"))

    def radio_records(self):
        radio = dict(self.record, id=2, winner="DemoShared", text="Проверка связи.", latencyMs=1750,
                     subscribers={"DemoGreedy": {"vocabularyScore": 1.0, "denial": "проиграл, а делиться отказался"},
                                  "DemoShared": {"vocabularyScore": 1.0, "denial": ""}},
                     outcome="DemoShared - одну команду просят несколько, порядок не задан - её делают те, кто делится")
        rows = [self.record, radio]
        awards = [dict(id=row["id"], text=row["text"], winners=[row["winner"]]) for row in rows]
        steps = self.steps[:2] + [dict(self.steps[2], observation="speech.bid_outcomes", records=awards),
                                  dict(self.steps[4], records=rows), self.steps[-1]]
        return steps, awards, radio

    def test_negative_turn_needs_the_word_no_match_and_a_completed_no_bid_auction(self):
        steps, awards, radio = self.radio_records()
        radio["id"] = awards[1]["id"] = 3
        row = dict(self.record, id=2, text="Не закрывай дверь!", winner="", outcome="никто - никто не заявился",
                   subscribers={name: dict(vocabularyScore=0, denial="") for name in ("DemoGreedy", "DemoShared")})
        steps[3]["records"].insert(1, row)
        awards.insert(1, dict(id=2, text=row["text"], winners=[]))

        def check(data):
            return verify_game.verify(self.receipt, self.state, data, 3, radio=True, published_ids=[1, 2, 3])

        self.assertEqual(check(steps), [(2250, 1.0), (2250, 0.0), (1750, 1.0)])
        for key, bad in (("text", "Закрывай дверь!"), ("text", "Не открывай дверь."),
                         ("outcome", ""), ("outcome", "никто - слишком тихо"), ("winner", "DemoGreedy")):
            changed = copy.deepcopy(steps)
            changed[3]["records"][1][key] = bad
            if key == "text":
                changed[2]["records"][1]["text"] = bad
            with self.subTest(field=key, value=bad), self.assertRaises(ValueError):
                check(changed)
        for name in ("DemoGreedy", "DemoShared"):
            for key, bad in (("vocabularyScore", 0.1), ("vocabularyScore", False), ("denial", "no")):
                changed = copy.deepcopy(steps)
                changed[3]["records"][1]["subscribers"][name][key] = bad
                with self.subTest(name=name, key=key), self.assertRaises(ValueError):
                    check(changed)
        awards[1]["winners"] = ["DemoShared"]
        with self.assertRaisesRegex(ValueError, "recipient list"):
            check(steps)

    def test_both_prohibitions_must_retain_their_own_marker_and_have_no_bids(self):
        steps, awards, radio = self.radio_records()
        radio["id"] = awards[1]["id"] = 4
        for i, text in enumerate(("Дверьми не хлопай.", "Не закрывай дверь."), 1):
            row = dict(self.record, id=i + 1, text=text, winner="", outcome="никто - никто не заявился",
                       subscribers={name: dict(vocabularyScore=0, denial="") for name in ("DemoGreedy", "DemoShared")})
            steps[3]["records"].insert(i, row)
            awards.insert(i, dict(id=i + 1, text=text, winners=[]))

        def check(data):
            return verify_game.verify(self.receipt, self.state, data, 4, radio=True, published_ids=[1, 2, 3, 4])

        self.assertEqual(check(steps), [(2250, 1.0), (2250, 0.0), (2250, 0.0), (1750, 1.0)])
        steps[3]["records"][1]["text"] = awards[1]["text"] = "дверьми не хвапать"
        self.assertEqual(check(steps)[1], (2250, 0.0))
        for i, text in ((1, "Дверьми хлопай."), (1, "Не дверьми хлопай."), (1, "Дверьми не не."),
                        (1, "Закрывай не дверь."), (1, "Дверьми не."), (1, "Две ремени хвапать."),
                        (2, "Не закрывает дверь."), (2, "Дверьми не хлопай.")):
            changed = copy.deepcopy(steps)
            changed[3]["records"][i]["text"] = changed[2]["records"][i]["text"] = text
            with self.subTest(index=i, text=text), self.assertRaises(ValueError):
                check(changed)
        for i in (1, 2):
            changed = copy.deepcopy(steps)
            changed[3]["records"][i]["subscribers"]["DemoShared"]["vocabularyScore"] = .75
            with self.subTest(index=i), self.assertRaises(ValueError):
                check(changed)

    def test_radio_requires_two_bids_an_actual_tie_and_one_recipient(self):
        steps, awards, radio = self.radio_records()

        def check(data):
            return verify_game.verify(self.receipt, self.state, data, 2, radio=True, published_ids=[1, 2])

        self.assertEqual(check(steps), [(2250, 1.0), (1750, 1.0)])
        for field in ("outcome", "text"):
            value = radio[field]
            radio[field] = value.encode("utf-8").decode("cp1251")
            if field == "text":
                radio["textCandidate"] = value
                awards[1]["text"] = radio[field]
        self.assertEqual(check(steps), [(2250, 1.0), (1750, 1.0)])
        for key, value in (("winner", "DemoGreedy"), ("outcome", "DemoShared - alone"),
                           ("textCandidate", "Закрой дверь.")):
            changed = copy.deepcopy(steps)
            changed[3]["records"][1][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                check(changed)
        for name, key, value in (("DemoGreedy", "denial", ""), ("DemoShared", "denial", "no"),
                                 ("DemoGreedy", "vocabularyScore", .9), ("DemoShared", "vocabularyScore", True)):
            changed = copy.deepcopy(steps)
            changed[3]["records"][1]["subscribers"][name][key] = value
            with self.subTest(name=name, key=key), self.assertRaises(ValueError):
                check(changed)
        awards[1]["winners"].append("DemoGreedy")
        with self.assertRaisesRegex(ValueError, "recipient"):
            check(steps)

    def test_no_missing_extra_or_repeated_utterance_ids(self):
        steps = copy.deepcopy(self.steps)
        records = steps[-2]["records"]
        with self.assertRaises(ValueError):
            verify_game.verify(self.receipt, self.state, steps, 2)
        for observation in steps[2:4]:
            rows = observation["records"]
            rows.append(dict(rows[0], id=2))
        records.append(dict(self.record, id=2, latencyMs=1975))
        self.assertEqual(verify_game.verify(self.receipt, self.state, steps, 2),
                         [(2250, 1.0), (1975, 1.0)])
        with self.assertRaises(ValueError):
            verify_game.verify(self.receipt, self.state, steps)
        for ident in (1, 0, 5):
            records[1]["id"] = ident
            with self.assertRaises(ValueError):
                verify_game.verify(self.receipt, self.state, steps, 2)

    def test_reject_ambiguous_delivery_or_restore(self):
        for extra in (self.steps[0], self.steps[1], self.steps[-2],
                      dict(kind="original-save-comparison", status="changed")):
            with self.assertRaises(ValueError):
                verify_game.verify(self.receipt, self.state, self.steps[:-1] + [extra] + self.steps[-1:])

    def test_recognition_award_and_final_record_must_agree(self):
        for index, key, value in ((2, "id", 2), (2, "text", "отмена"), (2, "vocabularyScore", True),
                                  (3, "id", True), (3, "isWinner", False), (3, "vocabularyScore", 0.9)):
            steps = copy.deepcopy(self.steps)
            steps[index]["records"][0][key] = value
            with self.subTest(index=index, key=key), self.assertRaises(ValueError):
                verify_game.verify(self.receipt, self.state, steps)
        for index in (2, 3):
            with self.assertRaises(ValueError):
                verify_game.verify(self.receipt, self.state, self.steps[:index] + self.steps[index + 1:])
        pending = dict(self.steps[2], records=[])
        observed = self.steps[:2] + [pending] + self.steps[2:]
        self.assertEqual(verify_game.verify(self.receipt, self.state, observed), [(2250, 1.0)])

    def test_incomplete_or_ambiguous_run(self):
        for index, key, value in ((1, "token", 7), (1, "completed", False),
                                  (2, "noBidsSubmitted", False), (3, "noTextInjection", False),
                                  (4, "noBidsSubmitted", False), (5, "status", "changed")):
            steps = copy.deepcopy(self.steps)
            steps[index][key] = value
            with self.assertRaises(ValueError):
                verify_game.verify(self.receipt, self.state, steps)
        for key in self.receipt:
            with self.assertRaises(ValueError):
                verify_game.verify({**self.receipt, key: False}, self.state, self.steps)
        for key, value in (("restoreErrors", ["error"]), ("done", False), ("restored", False),
                           ("gameTermination", {"kind": "abnormal_exit", "exitCode": 1})):
            with self.assertRaises(ValueError):
                verify_game.verify(self.receipt, {**self.state, key: value}, self.steps)


if __name__ == "__main__":
    unittest.main()
