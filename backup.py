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
import meeting_index

TARGET = "AudioTranscriber2/GitHub"
NAME = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(?:_\d{6})?(?:_議事録)?\.md")


class BackupError(Exception):
    pass


class Conflict(BackupError):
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
        if response.status in (409, 422):
            raise Conflict("GitHubで更新が競合しました。再送してください。")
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


def update_index(config, token, entry, by_date):
    repo = config["repo"]
    filename = "meetings/README.md" if by_date else "README.md"
    endpoint = f"/repos/{repo}/contents/{filename}"
    for attempt in range(3):
        verify(repo, token, config["identity"])
        current = request(token, endpoint, missing=True)
        text = ""
        if current is not None:
            if current.get("type") != "file" or current.get("encoding") != "base64":
                raise BackupError(f"{filename} を安全に読み取れないため更新を中止しました。")
            text = base64.b64decode(current["content"]).decode("utf-8")
        try:
            revised = meeting_index.update(text, entry, by_date)
        except ValueError:
            raise BackupError(f"{filename} の一覧に編集があります。元の形式に戻して再送してください。") from None
        if revised == text:
            return
        payload = {"message": "Update meeting index by " + ("date" if by_date else "category"),
                   "content": base64.b64encode(revised.encode("utf-8")).decode("ascii")}
        if current is not None:
            payload["sha"] = current["sha"]
        try:
            request(token, endpoint, payload)
            return
        except Conflict:
            if attempt == 2:
                raise


def send(paths):
    config = settings()
    if not config or not config["enabled"]:
        return ""
    repo = repository(config["repo"])
    token = git_login() if config["git"] else config["token"]
    markdown = ""
    for path in paths:
        if not NAME.fullmatch(path.name) or path.is_symlink() or not path.is_file():
            raise BackupError("対象外のファイルです。")
        verify(repo, token, config["identity"])
        endpoint = f"/repos/{repo}/contents/meetings/{quote(path.name)}"
        contents = path.read_bytes()
        if path.name.endswith("_議事録.md"):
            markdown = contents.decode("utf-8")
        existing = request(token, endpoint, missing=True)
        if existing is not None:
            if base64.b64decode(existing.get("content", "")) != contents:
                raise BackupError("同名の異なるファイルがあります。上書きしませんでした。")
            continue
        request(token, endpoint, {"message": "Back up meeting Markdown",
                                  "content": base64.b64encode(contents).decode("ascii")})
    entry = meeting_index.recording(paths[0].stem, markdown)
    try:
        for by_date in (False, True):
            update_index(config, token, entry, by_date)
    except BackupError as exc:
        raise BackupError(f"記録は保存済み。一覧の更新失敗。{exc}") from None
    except Exception:
        raise BackupError("記録は保存済み。一覧の更新に失敗しました。再送してください。") from None
    return f"非公開バックアップ完了・一覧更新済み ｜ {repo}（{len(paths)}件）"
