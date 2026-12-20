"""Opt-in backup to one verified private GitHub repository."""
import base64
import json
import os
import re
import subprocess
from http.client import HTTPSConnection
from pathlib import Path
from urllib.parse import quote

import pywintypes
import win32cred

TARGET = "AudioTranscriber2/GitHub"
NAME = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(?:_\d{6})?(?:_議事録)?\.md")


class BackupError(Exception):
    pass


def repository(value):
    name = value.strip().removeprefix("https://github.com/").rstrip("/").removesuffix(".git")
    if not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_-][A-Za-z0-9_.-]*", name):
        raise BackupError("保存先を owner/repository の形式で入力してください。")
    return name


def git_login():
    # Optional on machines that already use Git Credential Manager for GitHub.
    helper = Path(os.environ["ProgramFiles"]) / "Git/mingw64/bin/git-credential-manager.exe"
    proc = subprocess.run([str(helper), "get"], input="protocol=https\nhost=github.com\n\n",
                          capture_output=True, text=True, timeout=25, creationflags=subprocess.CREATE_NO_WINDOW,
                          env={**os.environ, "GCM_INTERACTIVE": "never"})
    token = next((s[9:] for s in proc.stdout.splitlines() if s.startswith("password=")), "")
    if proc.returncode or not token:
        raise BackupError("GitHubに接続できません。認証設定を確認してください。")
    return token


def request(token, path, payload=None, missing=False):
    con = HTTPSConnection("api.github.com", timeout=25)
    try:
        headers = {"Authorization": "Bearer " + token, "User-Agent": "MeetingTranscriber",
                   "Content-Type": "application/json"}
        con.request("GET" if payload is None else "PUT", path,
                    None if payload is None else json.dumps(payload).encode(), headers)
        response = con.getresponse()
        data = response.read()
        if missing and response.status == 404:
            return None
        if response.status not in (200, 201):
            raise BackupError(f"GitHub HTTP {response.status}。保存先・トークン・権限を確認してください。")
        return json.loads(data)
    finally:
        con.close()


def verify(repo, token, expected=None):
    info = request(token, "/repos/" + repository(repo))
    if (info.get("private") is not True or info.get("visibility") != "private"
            or info["full_name"].lower() != repo.lower() or info.get("archived")
            or (expected is not None and info["id"] != expected)):
        raise BackupError("非公開の保存先を確認できないため送信を中止しました。")
    if not info.get("permissions", {}).get("push"):
        raise BackupError("保存先の書き込み権限を確認してください。")
    return info["id"]


def settings():
    try:
        entry = win32cred.CredRead(TARGET, win32cred.CRED_TYPE_GENERIC, 0)
    except pywintypes.error as exc:
        if exc.winerror == 1168:
            return None
        raise BackupError("バックアップ設定を読み取れません。") from None
    return json.loads(entry["CredentialBlob"].decode("utf-16-le"))


def configure(repo, token, enabled, *, git=False):
    if not enabled:
        config = settings()
        if not config:
            return
        config["enabled"] = False
    else:
        repo = repository(repo)
        if not token and not git:
            old = settings()
            if not old or old["repo"] != repo:
                raise BackupError("この保存先専用のGitHubトークンを入力してください。")
            token, git = old["token"], old["git"]
        identity = verify(repo, git_login() if git else token)
        config = dict(repo=repo, token=token, git=git, enabled=True, identity=identity)
    win32cred.CredWrite(dict(Type=win32cred.CRED_TYPE_GENERIC, TargetName=TARGET,
                           UserName="GitHub", CredentialBlob=json.dumps(config),
                           Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE), 0)


def send(paths):
    config = settings()
    if not config or not config["enabled"]:
        return ""
    repo = repository(config["repo"])
    token = git_login() if config["git"] else config["token"]
    for path in paths:
        if not NAME.fullmatch(path.name) or path.is_symlink() or not path.is_file():
            raise BackupError("対象外のファイルです。")
        verify(repo, token, config["identity"])
        endpoint = f"/repos/{repo}/contents/meetings/{quote(path.name)}"
        contents = path.read_bytes()
        existing = request(token, endpoint, missing=True)
        if existing is not None:
            if base64.b64decode(existing.get("content", "")) != contents:
                raise BackupError("同名の異なるファイルがあります。上書きしませんでした。")
            continue
        request(token, endpoint, {"message": "Back up meeting Markdown",
                                  "content": base64.b64encode(contents).decode("ascii")})
    return f"非公開バックアップ完了 ｜ {repo}（{len(paths)}件）"
