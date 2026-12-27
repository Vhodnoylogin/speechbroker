"""Test the staging plan with temporary files, no game or local installations."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare_trial as trial


class TrialTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = root = Path(folder.name)
        self.fixture = root / "input"
        self.fixture.mkdir()
        self.connect = root / "config.json"
        self.config = dict(schemaVersion=1, game_edition="vr", mods=str(root / "mods"),
                           overwrite=str(root / "overwrite"), required_mods=["DevBench 1.43.0"],
                           skse_logs=str(root / "logs"), extra_files=["original"],
                           staged_plugins=[{"destination": trial.PLUGINS + "devbench/config.json"}])
        self.connect.write_text(json.dumps(self.config))
        for name, cfg in trial.game_check.cpu_settings().items():
            (self.fixture / name).write_text(json.dumps(cfg))
        (self.fixture / "scenario.json").write_text(json.dumps(trial.game_check.scenario("vr", 55)))
        trial.game_check.recording(self.fixture / "speech-test.wav", 55)
        devbench = root / "mods/DevBench 1.43.0" / trial.PLUGINS / "devbench.dll"
        devbench.parent.mkdir(parents=True)
        devbench.write_bytes(b"devbench")
        self.weights = root / "mods/test-weights" / trial.WEIGHTS / "ggml-small.bin"
        self.weights.parent.mkdir(parents=True)
        self.weights.write_bytes(b"wrong")
        for name in (*trial.check_build.PLUGINS, "whisper", "ggml-base", "ggml", "ggml-cpu-x64"):
            (root / f"{name}.dll").write_bytes(b"test")
        (root / "SpeechBrokerWhisperChild.exe").write_bytes(b"test")
        for name in trial.game_check.papyrus_sources():
            (root / Path(name).with_suffix(".pex")).write_bytes(b"\xfa\x57\xc0\xdeTrace")
        for language in ("english", "russian"):
            for name in ("SpeechBroker", "SpeechBrokerDemo", "SpeechBrokerVoiceAdapter"):
                (root / f"{name}_{language}.txt").write_bytes(b"translation")

    def plan(self, mod="test-weights"):
        root = self.root
        return trial.make_trial(self.connect, self.fixture, root, root, root, root, mod)

    def assume_weights(self):
        digest = trial.digest
        checksum = (trial.game_check.DEVELOPMENT / "model-whisper-ru/weights/"
                    "whisper-ru-small/SHA256SUMS").read_text().split()[0]
        return patch.object(trial, "digest", lambda p: checksum if p == self.weights else digest(p))

    def test_no_deployment_or_weight_copy(self):
        with self.assume_weights():
            cfg = self.plan()
        self.assertEqual(trial.load(self.connect), self.config)
        self.assertFalse((self.root / "overwrite").exists())
        self.assertFalse((self.root / "logs").exists())
        self.assertEqual(cfg["required_mods"], ["DevBench 1.43.0", "test-weights"])
        self.assertEqual(cfg["extra_files"], ["original", *cfg["collected_files"]])
        self.assertEqual(len(cfg["collected_files"]), 3)
        staged = {item["destination"]: item for item in cfg["staged_plugins"][1:]}
        self.assertEqual(len(staged) + 1, len(cfg["staged_plugins"]))
        self.assertIn(trial.VOICE + "speech-test.wav", staged)
        self.assertIn(trial.WEIGHTS + "SHA256SUMS", staged)
        self.assertFalse(any(name.endswith(".bin") for name in staged))
        for item in cfg["vfs_pins"]:
            if item["path"] != trial.PLUGINS + "devbench.dll":
                self.assertEqual(item["sha256"], staged[item["path"]]["sha256"])

    def test_wrong_edition_and_live_source_refused(self):
        (self.fixture / "scenario.json").write_text(json.dumps(trial.game_check.scenario("se", 55)))
        with self.assertRaisesRegex(ValueError, "same edition"):
            self.plan()
        path = self.fixture / "speechbroker-voice.json"
        data = trial.load(path)
        data["ears"]["capture"]["source"] = "device"
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "file-only"):
            self.plan()

    def test_bad_weights_and_collisions_refused(self):
        with self.assertRaisesRegex(ValueError, "Incorrect test weights"):
            self.plan()
        with self.assertRaisesRegex(ValueError, "separate test mod"):
            self.plan("../test-weights")
        collision = self.root / "overwrite" / trial.PLUGINS / "SpeechBroker.dll"
        collision.parent.mkdir(parents=True)
        collision.write_bytes(b"original")
        with self.assume_weights(), self.assertRaisesRegex(ValueError, "Existing overwrite"):
            self.plan()
        self.assertEqual(collision.read_bytes(), b"original")

    def test_type_changes_and_duplicate_keys_are_not_valid_cpu_settings(self):
        voice = self.fixture / "speechbroker-voice.json"
        original = trial.load(voice)
        original["ears"]["capture"]["fileLoop"] = 0
        voice.write_text(json.dumps(original))
        with self.assume_weights(), self.assertRaisesRegex(ValueError, "file-only"):
            self.plan()
        config = json.dumps(trial.game_check.cpu_settings()[voice.name])
        voice.write_text(config.replace('"fileLoop": false', '"fileLoop": true, "fileLoop": false'))
        with self.assume_weights(), self.assertRaisesRegex(ValueError, "Duplicate"):
            self.plan()

    def test_replay_must_match_the_scenario_before_staging(self):
        recording = self.fixture / "speech-test.wav"
        scenario = self.fixture / "scenario.json"
        original = trial.load(scenario)
        for mutation in ("custody", "extra", "wrong-lead", "wrong-turns"):
            data = trial.load(scenario)
            if mutation == "custody":
                data["requireSaveCustody"] = False
            elif mutation == "extra":
                data["steps"].append(data["steps"][4])
            elif mutation == "wrong-lead":
                data = trial.game_check.scenario("vr", 54)
            else:
                data = trial.game_check.scenario("vr", 55, 2)
            scenario.write_text(json.dumps(data))
            with self.subTest(mutation=mutation), self.assume_weights(), self.assertRaisesRegex(ValueError, "scenario"):
                self.plan()
            scenario.write_text(json.dumps(original))
        damaged = bytearray(recording.read_bytes())
        damaged[len(damaged) // 2] ^= 1
        recording.write_bytes(damaged)
        with self.assume_weights(), self.assertRaisesRegex(ValueError, "recording"):
            self.plan()

    def test_single_and_double_clips_at_lead_limits(self):
        recording = self.fixture / "speech-test.wav"
        for turns, lead in ((1, 5), (2, 5), (1, 120), (2, 120)):
            recording.unlink()
            trial.game_check.recording(recording, lead, turns)
            scenario = trial.game_check.scenario("vr", lead, turns)
            (self.fixture / "scenario.json").write_text(json.dumps(scenario))
            with self.subTest(turns=turns, lead=lead), self.assume_weights():
                self.plan()

    def test_release_demo_and_missing_cpu_backend_refused(self):
        pex = self.root / "SpeechBrokerDemoGreedy.pex"
        pex.write_bytes(b"\xfa\x57\xc0\xdeMessageBox")
        with self.assume_weights(), self.assertRaisesRegex(ValueError, "nonmodal"):
            self.plan()
        pex.write_bytes(b"\xfa\x57\xc0\xdeTrace")
        (self.root / "ggml-cpu-x64.dll").unlink()
        with self.assume_weights(), self.assertRaisesRegex(ValueError, "CPU backend"):
            self.plan()


    def test_radio_and_repeated_door_scenarios_are_not_interchangeable(self):
        clip = self.fixture / "radio-check.wav"
        scenario = self.fixture / "scenario.json"
        samples = b"\x04\x02" * 4000
        clip.write_bytes(trial.game_check.encode_wav(samples))
        (self.fixture / "speech-test.wav").write_bytes(trial.game_check.recording_bytes(55, 2, samples))
        scenario.write_text(json.dumps(trial.game_check.scenario("vr", 55, 2)))
        with self.assertRaises(ValueError):
            trial.check_replay(self.fixture, "vr")
        scenario.write_text(json.dumps(trial.game_check.scenario("vr", 55, 2, radio=True)))
        self.assertEqual(trial.check_replay(self.fixture, "vr"), 2)
        clip.write_bytes(trial.game_check.encode_wav(samples[::-1]))
        with self.assertRaises(ValueError):
            trial.check_replay(self.fixture, "vr")


if __name__ == "__main__":
    unittest.main()
