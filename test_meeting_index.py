import unittest

from meeting_index import Entry, END, recording, safe_title, update


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.old = Entry("2025-10-12_19-20-21", "最初の授業", "講義")
        self.new = recording("2026-01-01_01-02-03_456789", "# 読書会の日程\n\n分類：動作テスト\n")

    def test_legacy_archive_and_retry(self):
        for by_date in (False, True):
            initial = update("", self.old, by_date)
            static = initial.split("\n", 1)[1].split(END)[0]
            if not by_date:
                static = static.replace("全1件。", "2025年10月12日〜10月12日の1件。")
            result = update(static, self.new, by_date)
            self.assertIn("最初の授業", result)
            self.assertIn("読書会の日程", result)
            self.assertEqual(result, update(result, self.new, by_date))
            if by_date:
                self.assertLess(result.index(self.new.stem), result.index(self.old.stem))
            else:
                self.assertIn("全2件", result)
                self.assertIn("動作テスト（1件）", result)

    def test_upgrade_and_no_downgrade(self):
        for by_date in (False, True):
            source = recording(self.new.stem, "")
            result = update("", source, by_date)
            self.assertNotIn("_議事録.md", result)
            titled = update(result, self.new, by_date)
            self.assertNotIn("原文のみ", titled)
            self.assertEqual(titled, update(titled, source, by_date))

    def test_keep_custom_sections(self):
        text = update("# Personal notes\r\n", self.old, False) + "footer\r\n"
        updated = update(text, self.new, False)
        self.assertTrue(updated.startswith("# Personal notes\r\n"))
        self.assertTrue(updated.endswith("footer\r\n"))
        with self.assertRaises(ValueError):
            update(text.replace(END, "edited\n" + END), self.new, False)

    def test_title_cannot_add_table_links(self):
        title = safe_title("[a](url) | 新規\n# タイトル")
        for char in "[|\n#":
            self.assertNotIn(char, title)

    def test_windows_minutes_correct_fallback_on_retry(self):
        data = "# 読書会の日程\r\n\r\n分類：動作テスト\r\n\r\n[原文](a.md)\r\n"
        entry = recording(self.new.stem, data)
        self.assertEqual(entry.category, "動作テスト")
        original = update("", Entry(entry.stem, entry.title, "その他"), False)
        corrected = update(original, entry, False)
        self.assertIn("動作テスト（1件）", corrected)
        self.assertNotIn("その他（", corrected)
        self.assertEqual(corrected, update(corrected, entry, False))
