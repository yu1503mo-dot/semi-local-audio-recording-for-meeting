import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import time
from types import SimpleNamespace
from unittest.mock import patch

import backup


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.config = dict(repo="example/archive", identity=7, git=False, token="mock", enabled=True)
        self.enterContext(patch.object(backup, "settings", return_value=self.config))
        self.api = self.enterContext(patch.object(backup, "request"))
        self.info = dict(full_name="example/archive", private=True, visibility="private",
                         permissions={"push": True}, id=7)
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.paths = [folder / ("2026-12-20_13-47-33_200445" + suffix)
                      for suffix in (".md", "_議事録.md")]
        for path in self.paths:
            path.write_bytes(b"hello")

    def test_off(self):
        self.config["enabled"] = False
        self.assertFalse(backup.send(self.paths))
        self.api.assert_not_called()

    def test_public_and_recreated(self):
        for info in (dict(self.info, private=False), dict(self.info, id=9)):
            self.api.return_value = info
            with self.assertRaises(backup.BackupError):
                backup.send(self.paths)
            self.api.assert_called_once_with("mock", "/repos/example/archive")
            self.api.reset_mock()

    def test_recheck_between_files(self):
        self.api.side_effect = [self.info, None, {}, dict(self.info, visibility="public")]
        with self.assertRaises(backup.BackupError):
            backup.send(self.paths)
        self.assertEqual(self.api.call_count, 4)

    def test_retry_partial(self):
        self.api.side_effect = [self.info, {"content": "aGVsbG8="}, self.info, None, {}] + [self.info, None, {}]*2
        self.assertIn("2件", backup.send(self.paths))
        call = self.api.call_args_list[4].args
        self.assertIn("/contents/meetings/", call[1])
        self.assertEqual(base64.b64decode(call[2]["content"]), b"hello")

    def test_conflict(self):
        self.api.side_effect = [self.info, {"content": "YWJj"}]
        with self.assertRaises(backup.BackupError):
            backup.send(self.paths)
        self.assertEqual(self.api.call_count, 2)

    def test_other_files(self):
        with self.assertRaises(backup.BackupError):
            backup.send([self.paths[0].with_suffix(".wav")])
        self.api.assert_not_called()

    def test_stop_then_back_up_both_files(self):
        import app
        root = app.tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.enterContext(patch.object(app.sd, "query_devices", return_value=[]))
        self.enterContext(patch("api_keys.load", return_value=app.api_keys.Credential("mock")))
        generated = self.enterContext(patch("minutes.generate", return_value=self.paths[1]))
        self.api.side_effect = [self.info, None, {}]*4
        ui = app.TranscriberApp(root)
        ui.session = SimpleNamespace(dropped=0)
        ui.events.put(("file", self.paths[0]))
        ui.events.put(("done", None))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and (ui.session or ui.generating or ui.sending):
            root.update()
            time.sleep(0.01)
        generated.assert_called_once_with(self.paths[0], 0)
        self.assertIn("完了", ui.backup_label.cget("text"))
        self.assertEqual(self.api.call_count, 12)
        self.assertTrue(self.api.call_args_list[8].args[1].endswith("/contents/README.md"))
        self.assertTrue(self.api.call_args_list[11].args[1].endswith("/meetings/README.md"))

    def test_index_conflict_refreshes_sha(self):
        def read(sha):
            return dict(type="file", encoding="base64", sha=sha,
                        content=base64.b64encode(sha.encode()).decode())
        self.api.side_effect = [self.info, read("before"), backup.Conflict(), self.info, read("after"), {}]
        backup.update_index(self.config, "mock", backup.meeting_index.recording(self.paths[0].stem, ""), False)
        payload = self.api.call_args.args[2]
        self.assertEqual(payload["sha"], "after")
        self.assertTrue(base64.b64decode(payload["content"]).startswith(b"after"))
