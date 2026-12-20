import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import minutes
import meeting_index


class MinutesTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("api_keys.require_key", return_value="test"))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "2026-12-20_10-00-00_123456.md"
        self.original = "# 文字起こし\n\n[10:00:01] [マイク] 来週、資料を配布します。"
        self.source.write_text(self.original, encoding="utf-8")
        client = self.enterContext(patch.object(minutes, "OpenAI")).return_value
        self.parse = client.__enter__.return_value.responses.parse
        self.parse.return_value = SimpleNamespace(status="completed", output_parsed=minutes.Minutes(
            title="来週の資料配布", category="会議・打ち合わせ",
            summary=["資料の配布について確認した。"], decisions=[], pending=[],
            tasks=[minutes.Task(action="資料を配布する", owner=None, deadline="来週")]))

    def test_separate_document(self):
        target = minutes.generate(self.source)
        entry = meeting_index.recording(self.source.stem, target.read_bytes().decode("utf-8"))
        self.assertEqual(entry.category, "会議・打ち合わせ")
        self.assertEqual(target.stem, self.source.stem + "_議事録")
        text = target.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# 来週の資料配布\n\n分類：会議・打ち合わせ"))
        self.assertIn("## 決定事項\n\n記録なし", text)
        self.assertIn("- [ ] 資料を配布する（担当：未定、期限：来週）", text)
        self.assertEqual(self.parse.call_args.kwargs["input"], self.original)
        self.assertFalse(self.parse.call_args.kwargs["store"])
        self.assertEqual(self.source.read_text(encoding="utf-8"), self.original)
        with self.assertRaises(RuntimeError):
            minutes.generate(self.source)
        self.parse.assert_called_once()

    def test_incomplete(self):
        self.parse.return_value.status = "incomplete"
        with self.assertRaises(RuntimeError):
            minutes.generate(self.source)
        self.assertEqual(list(self.source.parent.iterdir()), [self.source])
        self.assertEqual(self.source.read_text(encoding="utf-8"), self.original)

    def test_empty(self):
        self.source.write_text("# 文字起こし\n", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            minutes.generate(self.source)
        self.parse.assert_not_called()
