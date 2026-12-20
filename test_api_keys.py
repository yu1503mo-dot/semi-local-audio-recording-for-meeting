from datetime import date, timedelta
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import api_keys as keys


class KeyTests(unittest.TestCase):
    def setUp(self):
        self.items = {}
        def read(*args):
            if not self.items:
                raise keys.pywintypes.error(1168, "CredRead", "not found")
            return self.items.copy()
        def write(item, flags):
            self.items.update(item, CredentialBlob=item["CredentialBlob"].encode("utf-16-le"))
        self.enterContext(patch.object(keys.win32cred, "CredRead", side_effect=read))
        self.write = self.enterContext(patch.object(keys.win32cred, "CredWrite", side_effect=write))
        self.enterContext(patch.dict("os.environ", OPENAI_API_KEY="env-example"))
        self.conn = self.enterContext(patch.object(keys, "HTTPSConnection")).return_value
        self.conn.getresponse.side_effect = [
            SimpleNamespace(status=200, read=lambda name=name: '{"id":"' + name + '"}')
            for name in [keys.DEFAULT_MODEL, keys.MINUTES_MODEL] * 3
        ]

    def test_switch_and_reject(self):
        self.assertEqual(keys.require_key(), "env-example")
        keys.check_or_save("first-example", "", keys.DEFAULT_MODEL, True)
        self.assertEqual(keys.require_key(), "first-example")
        self.conn.getresponse.side_effect = [SimpleNamespace(status=401, read=lambda: b"secret")]
        with self.assertRaises(keys.KeyErrorMessage) as error:
            keys.check_or_save("bad-example", "", keys.DEFAULT_MODEL, True)
        self.assertNotIn("secret", str(error.exception))
        self.assertEqual(keys.require_key(), "first-example")
        self.write.assert_called_once()

    def test_probe_only(self):
        keys.check_or_save("", "", keys.DEFAULT_MODEL)
        self.assertEqual(self.conn.request.call_count, 2)
        self.write.assert_not_called()

    def test_warning(self):
        today = date.today()
        for days in (8, 7, 1, 0, -1):
            value = keys.Credential("sample", today + timedelta(days=days))
            self.assertEqual(bool(value.warning(today)), days <= 7)
        self.assertFalse(keys.Credential("sample").warning())

    def test_update(self):
        expiry = str(date.today() + timedelta(days=6))
        keys.check_or_save("", expiry, keys.DEFAULT_MODEL, True)
        self.assertTrue(keys.load().warning())
        keys.check_or_save("replacement", "", keys.DEFAULT_MODEL, True)
        self.assertEqual(keys.require_key(), "replacement")
        self.assertFalse(keys.load().warning())
        self.assertNotIn("replacement", repr(keys.load()))

    def test_invalid_expiry(self):
        with self.assertRaises(keys.KeyErrorMessage):
            keys.check_or_save("example", "2028-02-31", keys.DEFAULT_MODEL, True)
        self.conn.request.assert_not_called()
        self.write.assert_not_called()
