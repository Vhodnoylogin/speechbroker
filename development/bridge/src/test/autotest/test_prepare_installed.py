"""Prove the installed test cannot stage substitute plugins or silently change inputs."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prepare_installed as installed
from prepare_installed import DEMO, HOME, PLUGINS, VOICE, WHISPER, game_check


class InstalledTrialTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = root = Path(folder.name).resolve()
        self.mods = mods = root / "mods"
        self.fixture = fixture = root / "fixture"
        fixture.mkdir()
        self.connect = root / "connect.json"
        host = mods / "DevBench 1.44" / PLUGINS / "devbench.dll"
        host.parent.mkdir(parents=True)
        host.write_bytes(b"test")
        self.connect.write_text(json.dumps(dict(
            game_edition="se", schemaVersion=1, mods=str(mods), overwrite=str(root / "overwrite"),
            required_mods=["DevBench 1.44"], skse_logs=str(root / "logs"), extra_files=[],
            staged_plugins=[{"destination": PLUGINS + "devbench/config.json"}])))
        self.settings = game_check.cpu_settings("turbo")
        for name, data in self.settings.items():
            (fixture / name).write_text(json.dumps(data))
        (fixture / "scenario.json").write_text(json.dumps(game_check.scenario("se", 5)))
        game_check.recording(fixture / "speech-test.wav", 5)
        self.packages = []

        def package(name, entries):
            archive = root / (name + ".zip")
            with ZipFile(archive, "x") as out:
                for key, value in entries.items():
                    out.writestr(key, value)
                    path = mods / name / key
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(value)
            self.packages.append((name, archive))

        def data(names):
            return {key: (json.dumps(self.settings[Path(key).name]).encode() if key in installed.SETTINGS
                          else b"test") for key in names}

        package("Core", data([PLUGINS + "SpeechBroker.dll", HOME + "speechbroker.json", "SpeechBroker.esp",
                              "Scripts/SpeechBroker.pex", "Scripts/SpeechBrokerQuest.pex"]))
        package("Voice", data([PLUGINS + "SpeechBrokerVoiceAdapter.dll", VOICE + "speechbroker-voice.json"]))
        model = data([PLUGINS + "SpeechBrokerModelWhisperRu.dll", WHISPER + "child/SpeechBrokerWhisperChild.exe",
                      WHISPER + "child/whisper.dll", WHISPER + "whisper-ru.json", WHISPER + "whisper-ru-small.json"])
        for kind in ("small", "turbo"):
            prefix = WHISPER + f"weights/whisper-ru-{kind}/"
            model[prefix + "test.bin"] = kind.encode()
            model[prefix + "SHA256SUMS"] = (hashlib.sha256(kind.encode()).hexdigest() + "  test.bin").encode()
        package("Model", model)
        package("Demo", data(DEMO))

    def plan(self, model="turbo"):
        return installed.make_plan(self.connect, self.fixture, model, self.packages, [])

    def test_only_the_wav_and_devbench_are_staged(self):
        cfg = self.plan()
        self.assertEqual([s["destination"] for s in cfg["staged_plugins"]],
                         [PLUGINS + "devbench/config.json", VOICE + "speech-test.wav"])
        self.assertEqual(cfg["plugin_order_pins"]["active"], ["SpeechBroker.esp", "SpeechBrokerDemo.esp"])
        self.assertEqual(len([p for p in cfg["vfs_pins"] if p["path"].endswith(".bin")]), 2)
        self.assertFalse((self.root / "overwrite").exists())
        self.assertFalse(self.settings["whisper-ru-small.json"]["enabled"])
        turbo = self.settings["whisper-ru.json"]
        self.assertTrue(turbo["enabled"] and turbo["requireSums"])
        self.assertEqual(turbo["child"]["device"], "cpu")
        defaults = installed.load(game_check.DEVELOPMENT / "model-whisper-ru/models/whisper-ru.json")
        self.assertEqual(turbo["budgetMs"], defaults["budgetMs"])
        self.assertEqual(turbo["child"]["threads"], defaults["child"]["threads"])
        with self.assertRaisesRegex(ValueError, "file-only"):
            self.plan("small")

    def test_paused_install_requires_documented_setting_and_no_wav(self):
        scenario = game_check.scenario("se", 55, paused=True)
        (self.fixture / "scenario.json").write_text(json.dumps(scenario))
        with self.assertRaisesRegex(ValueError, "installed settings"):
            self.plan("paused")
        core = installed.load(game_check.DEVELOPMENT / "bridge/config/speechbroker.default.json")
        core["adapters"]["listen"] = False
        (self.mods / "Core" / HOME / "speechbroker.json").write_text(json.dumps(core))
        self.assertEqual(len(self.plan("paused")["staged_plugins"]), 1)
        self.assertNotIn("speech.utterances", json.dumps(scenario))

    def test_stop_if_settings_or_binary_changed(self):
        path = self.mods / "Voice" / VOICE / "speechbroker-voice.json"
        original = path.read_bytes()
        value = installed.load(path)
        value["ears"]["capture"]["source"] = "device"
        path.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, "installed settings"):
            self.plan()
        path.write_bytes(original)
        (self.mods / "Model" / WHISPER / "child/whisper.dll").write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "differs from archive"):
            self.plan()

    def test_no_hidden_provider_or_directory_escape(self):
        path = self.mods / "Demo" / "Scripts/SpeechBroker.pex"
        path.write_bytes(b"unexpected")
        with self.assertRaisesRegex(ValueError, "Unexpected installed files"):
            self.plan()
        with self.assertRaises(ValueError):
            installed.member(self.mods, "../connect.json")


if __name__ == "__main__":
    unittest.main()
