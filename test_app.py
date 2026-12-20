import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import app
import api_transcriber
import output_audio


class AudioWarningTests(unittest.TestCase):
    def test_endpoint_states(self):
        import ctypes as ct

        def simulate(obj, slot, types=(), *args):
            if slot == 15:
                ct.cast(args[0], ct.POINTER(ct.c_int))[0] = muted
            elif slot == 9:
                ct.cast(args[0], ct.POINTER(ct.c_float))[0] = volume

        with patch.object(output_audio.ct.windll, "ole32") as ole, patch.object(
                output_audio, "_invoke", side_effect=simulate):
            ole.CoInitialize.return_value = ole.CoCreateInstance.return_value = 0
            for muted, volume, expected in [(1, 0.5, "ミュート中"), (0, 0, "音量が0"), (0, 0.5, "")]:
                result = output_audio.output_warning()
                if expected:
                    self.assertIn(expected, result)
                else:
                    self.assertEqual("", result)
            ole.CoCreateInstance.return_value = -1
            self.assertIn("確認できません", output_audio.output_warning())
            self.assertEqual(ole.CoUninitialize.call_count, 4)


class SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(app, "OUTPUT", Path(tmp.name) / "MeetingTranscriber" / "meetings"))
        self.enterContext(patch("api_keys.require_key", return_value="test"))
        client = self.enterContext(patch.object(api_transcriber, "OpenAI")).return_value
        self.create = client.audio.transcriptions.create
        self.s = app.Session("gpt-transcribe", app.BOTH, None, queue.Queue())
        self.s.open_inputs = self.feed
        for speech in self.s.inputs.values():
            speech.vad = SimpleNamespace(is_speech=lambda frame, rate: any(frame))

    def feed(self):
        for i in range(31):
            self.s.callback(app.PC)(np.full((3200, 1), 0.1, np.float32), 3200, None, None)
        self.s.callback(app.MIC)(np.full((3200, 1), 0.2, np.float32), 3200, None, None)

    def test_stop_during_request_drains_both_inputs(self):
        partial = []
        def answer(**kwargs):
            self.s.stop.set()
            if self.s.path:
                partial.append(self.s.path.read_text(encoding="utf-8"))
            return SimpleNamespace(text=f"発言{len(partial)}")
        self.create.side_effect = answer
        self.s.run()
        self.assertIsNone(self.s.failure)
        self.assertEqual(len(partial), 2)
        self.assertIn("発言0", partial[0])
        self.assertNotIn("発言1", partial[0])
        result = self.s.path.read_text(encoding="utf-8")
        self.assertEqual(result.count("[PC再生音声]"), 2)
        self.assertEqual(result.count("[マイク]"), 1)
        args = [c.kwargs for c in self.create.call_args_list]
        self.assertEqual(args[0]["languages"], ["ja"])
        self.assertIn("発言0", args[1]["prompt"])
        self.assertNotIn("prompt", args[2])
        self.assertEqual([len(a["file"][1])-44 for a in args], [192000, 6400, 6400])

    def test_error_preserves_previous_result(self):
        self.create.side_effect = [SimpleNamespace(text="保存済み"), RuntimeError("offline")]
        def stop_after_feed():
            self.feed()
            self.s.stop.set()
        self.s.open_inputs = stop_after_feed
        self.s.run()
        self.assertIn("offline", self.s.failure)
        self.assertIn("保存済み", self.s.path.read_text(encoding="utf-8"))

    def test_silence(self):
        def silence():
            self.s.callback(app.MIC)(np.zeros((3200, 1)), 3200, None, None)
            self.s.stop.set()
        self.s.open_inputs = silence
        self.s.run()
        self.assertIsNone(self.s.failure)
        self.create.assert_not_called()
        self.assertIsNone(self.s.path)


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "MeetingTranscriber" / "meetings"
        self.enterContext(patch.object(app, "OUTPUT", folder))
        self.enterContext(patch.object(app.sd, "query_devices", return_value=[]))
        self.enterContext(patch("api_keys.load", return_value=app.api_keys.Credential("")))
        self.enterContext(patch("backup.settings", return_value=None))
        self.audio = self.enterContext(patch.object(app, "output_warning", return_value="ミュート中"))
        self.root = app.tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.assertFalse(folder.parent.exists())
        self.ui = app.TranscriberApp(self.root)

    def test_creates_missing_parents_and_recreates_on_open(self):
        self.assertTrue(app.OUTPUT.is_dir())
        app.OUTPUT.rmdir()
        app.OUTPUT.parent.rmdir()
        with patch("app.os.startfile") as start:
            self.ui.folder()
            start.assert_called_once_with(str(app.OUTPUT))
        self.assertTrue(app.OUTPUT.is_dir())

    def test_warning_tracks_source_and_unmute(self):
        self.assertIn("ミュート", self.ui.output_notice.cget("text"))
        self.ui.source.set(app.MIC)
        self.ui.configure()
        self.assertFalse(self.ui.output_notice.cget("text"))
        self.ui.source.set(app.PC)
        self.ui.configure()
        self.assertIn("ミュート", self.ui.output_notice.cget("text"))
        self.audio.return_value = ""
        self.ui.check_audio()
        self.assertFalse(self.ui.output_notice.cget("text"))


if __name__ == "__main__":
    unittest.main()
