import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import app
import api_transcriber


class SessionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(app, "OUTPUT", Path(tmp.name)))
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


if __name__ == "__main__":
    unittest.main()
