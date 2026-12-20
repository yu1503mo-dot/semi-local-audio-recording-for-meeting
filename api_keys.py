"""Application-specific Windows generic credential. Never log key values."""
import os
from dataclasses import dataclass, field
from datetime import date
from http.client import HTTPSConnection
import json
import re

import pywintypes
import win32cred

TARGET = "AudioTranscriber2/OpenAI"
BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-transcribe"
MINUTES_MODEL = "gpt-5.4-mini"


class KeyErrorMessage(Exception):
    """Safe to display to the user."""


@dataclass(frozen=True)
class Credential:
    key: str = field(repr=False)
    expires: date | None = None
    updated: date | None = None

    def warning(self, today=None):
        if not self.expires:
            return ""
        days = (self.expires - (today or date.today())).days
        if days > 7:
            return ""
        when = f"まであと{days}日" if days > 0 else ("は本日" if days == 0 else "を過ぎています")
        return f"APIキーの登録期限（{self.expires}）{when}。APIキー設定で更新してください。"


def load():
    try:
        item = win32cred.CredRead(TARGET, win32cred.CRED_TYPE_GENERIC, 0)
    except pywintypes.error as exc:
        if exc.winerror == 1168:  # ERROR_NOT_FOUND
            return Credential(os.environ.get("OPENAI_API_KEY", "").strip())
        raise KeyErrorMessage("Windows資格情報を読み取れません。ログイン状態を確認してください。") from None
    try:
        meta = json.loads(item["Comment"])
        key = item["CredentialBlob"].decode("utf-16-le")
        if not key.strip():
            raise ValueError
        return Credential(key, date.fromisoformat(meta["expires"]) if meta["expires"] else None,
                          date.fromisoformat(meta["updated"]))
    except (TypeError, ValueError, KeyError, AttributeError):
        raise KeyErrorMessage("保存済みの資格情報を読み取れません。キーを再登録してください。") from None


def require_key():
    key = load().key
    if not key:
        raise KeyErrorMessage("「APIキー設定」でキーを登録してください。")
    return key


def probe(key, model):
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise KeyErrorMessage("APIキーの形式を確認してください。")
    # Read metadata only. Do not follow redirects or send audio or meeting text.
    conn = HTTPSConnection("api.openai.com", timeout=10)
    try:
        for name in (model if model.startswith("gpt-") else DEFAULT_MODEL, MINUTES_MODEL):
            conn.request("GET", "/v1/models/" + name, headers={"Authorization": "Bearer " + key})
            res = conn.getresponse()
            data = res.read()
            if res.status == 401:
                raise KeyErrorMessage("認証できません。キーの入力、失効、有効期限を確認してください。")
            if res.status in (403, 404):
                raise KeyErrorMessage(f"{name} を確認できません。モデルの参照権限と利用設定を確認してください。")
            if res.status != 200:
                raise KeyErrorMessage(f"接続テスト失敗（HTTP {res.status}）。時間を置いて再試行してください。")
            if json.loads(data).get("id") != name:
                raise KeyErrorMessage("モデル情報を確認できませんでした。")
    except KeyErrorMessage:
        raise
    except Exception:
        raise KeyErrorMessage("OpenAIへの接続に失敗しました。ネットワークを確認してください。") from None
    finally:
        conn.close()


def check_or_save(candidate, expiry, model, save=False):
    current = None if candidate.strip() else load()
    key = current.key if current else candidate.strip()
    if not key:
        raise KeyErrorMessage("新しいAPIキーを入力してください。")
    expires = None
    if save and expiry.strip():
        raw = expiry.strip().replace("/", "-")
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
                raise ValueError
            expires = date.fromisoformat(raw)
        except ValueError:
            raise KeyErrorMessage("有効期限は YYYY-MM-DD で入力してください。") from None
        if expires < date.today():
            raise KeyErrorMessage("有効期限に過去の日付は指定できません。")
    probe(key, model)
    if save:
        updated = current.updated if current and current.updated else date.today()
        metadata = json.dumps({"expires": str(expires) if expires else None, "updated": str(updated)})
        try:
            win32cred.CredWrite({
                "Type": win32cred.CRED_TYPE_GENERIC, "TargetName": TARGET,
                "UserName": "OpenAI", "CredentialBlob": key,
                "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE, "Comment": metadata,
            }, 0)
        except Exception:
            raise KeyErrorMessage("Windows資格情報への保存に失敗しました。") from None
