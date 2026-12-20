import queue
import threading
import tkinter as tk
from tkinter import ttk
import webbrowser

import api_keys


class KeyDialog:
    def __init__(self, parent, model, refresh):
        self.model, self.refresh = model, refresh
        self.busy = False
        self.results = queue.Queue()
        win = self.win = tk.Toplevel(parent)
        win.title("APIキー設定")
        win.transient(parent)
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self.close)
        box = ttk.Frame(win, padding=20)
        box.pack(fill="both")

        def label(text, color="#263744"):
            widget = ttk.Label(box, text=text, foreground=color, wraplength=505, justify="left")
            widget.pack(anchor="w", pady=4)
            return widget

        self.info = label("")
        label("新しいAPIキー（空欄なら現在のキーを使用）")
        self.entry = ttk.Entry(box, show="●", width=65, exportselection=False)
        self.entry.pack(fill="x")
        label("有効期限（任意）　例 2027-03-20")
        self.expiry = ttk.Entry(box, width=18)
        self.expiry.pack(anchor="w")
        label("期限は手入力です。7日前からアプリ内で警告します。新しいキーを入力すると旧期限はクリアされます。")
        label("「更新して保存」は接続確認後、このPCのWindows資格情報に専用キーを保存します。"
              "環境変数は変更しません。接続テストではモデル情報の参照のみ確認します。")
        self.result = label("未テスト")
        row = ttk.Frame(box)
        row.pack(fill="x", pady=8)
        self.test = ttk.Button(row, text="接続テスト", command=lambda: self.run(False))
        self.test.pack(side="left")
        self.save = ttk.Button(row, text="更新して保存", command=lambda: self.run(True))
        self.save.pack(side="left", padx=8)
        ttk.Button(row, text="閉じる", command=self.close).pack(side="right")
        ttk.Button(box, text="OpenAIのAPIキー管理画面を開く",
                   command=lambda: webbrowser.open("https://platform.openai.com/api-keys")).pack(anchor="w")
        self.populate()
        self.input = tk.StringVar(master=win)
        self.entry.config(textvariable=self.input)
        self.input.trace_add("write", self.changed)
        win.grab_set()
        self.entry.focus_set()

    def populate(self):
        self.expiry.delete(0, "end")
        self.previous = ""
        try:
            current = api_keys.load()
        except api_keys.KeyErrorMessage as exc:
            self.info.config(text=str(exc))
            return
        origin = "Windows資格情報" if current.updated else "環境変数"
        masked = "••••" + current.key[-4:] if len(current.key) >= 12 else "••••"
        info = f"現在のキー　{origin}　{masked}" if current.key else "現在のキー　未設定"
        if current.updated:
            info += f"\n最終更新日　{current.updated}　　有効期限　{current.expires or '未登録'}"
        if current.expires:
            self.previous = str(current.expires)
            self.expiry.insert(0, self.previous)
        self.info.config(text=info)

    def changed(self, *_):
        if self.busy:
            return
        self.result.config(text="未テスト", foreground="#263744")
        if self.previous and self.input.get() and self.expiry.get() == self.previous:
            self.expiry.delete(0, "end")
            self.previous = ""

    def run(self, save):
        if self.busy:
            return
        self.busy = True
        for w in (self.test, self.save, self.entry, self.expiry):
            w.config(state="disabled")
        self.result.config(text="OpenAIに接続中…", foreground="#263744")
        threading.Thread(target=self.worker, args=(self.input.get(), self.expiry.get(), save),
                         daemon=True).start()
        self.win.after(80, self.poll)

    def worker(self, key, expiry, save):
        try:
            api_keys.check_or_save(key, expiry, self.model, save)
        except api_keys.KeyErrorMessage as exc:
            self.results.put((False, str(exc)))
        except Exception:
            self.results.put((False, "接続または保存に失敗しました。"))
        else:
            self.results.put((save, None))

    def poll(self):
        if self.results.empty():
            self.win.after(80, self.poll)
            return
        saved, error = self.results.get()
        for w in (self.test, self.save, self.entry, self.expiry):
            w.config(state="normal")
        if saved:
            self.input.set("")
            self.populate()
            self.refresh()
        self.busy = False
        self.result.config(text=error or ("接続成功。保存しました。次の処理から使用します。" if saved
                                          else "接続成功。設定は変更していません。"),
                           foreground="#a52a2a" if error else "#065b55")

    def close(self):
        if not self.busy:
            self.win.destroy()
