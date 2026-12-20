import queue
import threading
import tkinter as tk
from tkinter import ttk
import webbrowser

import backup


def show(root, refresh):
    win = tk.Toplevel(root)
    win.title("非公開リポジトリへのバックアップ")
    win.transient(root)
    win.grab_set()
    body = ttk.Frame(win, padding=18)
    body.pack()
    def label(text):
        w = ttk.Label(body, text=text, wraplength=490)
        w.pack(anchor="w", pady=6)
        return w
    enabled = tk.BooleanVar(win)
    toggle = ttk.Checkbutton(body, variable=enabled, text="停止後に今回のMarkdownをGitHubへ自動保存する")
    toggle.pack(anchor="w")
    label("保存先の非公開リポジトリ（owner/repository または URL）")
    repo = ttk.Entry(body, width=64)
    repo.pack(fill="x")
    label("GitHub専用トークン（同じ保存先なら空欄で登録済みの認証を使用）")
    token = ttk.Entry(body, width=64, show="●", exportselection=False)
    token.pack(fill="x")
    label("Fine-grained token は対象リポジトリだけを選択し、Contents を Read and write にします。"
          "トークンは Windows 資格情報に保存されます。OpenAI のキーは使用できません。")
    ttk.Button(body, text="GitHubでトークンを作成", command=lambda:
               webbrowser.open("https://github.com/settings/personal-access-tokens/new")).pack(anchor="w")
    label("既定ブランチの meetings/ に保存し、直下と meetings/ の README.md の一覧を更新します。参加者の同意・共有メンバーを確認し、"
          "後から公開に変更しないでください。オフにして保存すると送信を停止します。")
    status = label("")
    try:
        config = backup.settings()
        if config:
            repo.insert(0, config["repo"])
            enabled.set(config["enabled"])
            if config["git"]:
                status.config(text="このPCのGit Credential Managerを使用中")
    except Exception:
        status.config(text="設定を読み取れませんでした。")
    results = queue.Queue()
    def worker(*args):
        try:
            backup.configure(*args)
        except backup.BackupError as exc:
            results.put(str(exc))
        except Exception:
            results.put("接続または設定保存に失敗しました。")
        else:
            results.put(None)
    def finish():
        if results.empty():
            win.after(100, finish)
            return
        error = results.get()
        if not error:
            refresh()
            win.destroy()
            return
        status.config(text=error)
        for widget in (repo, token, toggle, save):
            widget.config(state="normal")
        win.protocol("WM_DELETE_WINDOW", win.destroy)
    def apply():
        args = repo.get(), token.get().strip(), enabled.get()
        for widget in (repo, token, toggle, save):
            widget.config(state="disabled")
        win.protocol("WM_DELETE_WINDOW", lambda: None)
        status.config(text="設定を確認しています…")
        threading.Thread(target=worker, args=args).start()
        win.after(100, finish)
    save = ttk.Button(body, text="確認して保存", command=apply)
    save.pack(anchor="e")
