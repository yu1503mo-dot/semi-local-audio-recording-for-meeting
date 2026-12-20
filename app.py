from __future__ import annotations

import os
import sys
import backup
import backup_dialog
from importlib.util import find_spec
import queue
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

import numpy as np
import sounddevice as sd
import webrtcvad
import api_keys
from output_audio import output_warning
from key_dialog import KeyDialog

FROZEN = getattr(sys, "frozen", False)
OUTPUT = (Path(os.environ["LOCALAPPDATA"]) / "MeetingTranscriber" if FROZEN
          else Path(__file__).resolve().parent) / "meetings"
RATE = 16000
BLOCK = 0.2
PC, MIC = "PC再生音声", "マイク"
BOTH = "PC再生音声 ＋ マイク"


def ensure_output():
    OUTPUT.mkdir(parents=True, exist_ok=True)


class Speech:
    """One independent speech detector per input."""
    def __init__(self):
        self.vad = webrtcvad.Vad(1)
        self.before = deque(maxlen=2)
        self.parts = []
        self.quiet = 0

    def add(self, stamp, samples):
        pcm = (np.clip(samples, -1, 1) * 32767).astype('<i2').tobytes()
        voiced = sum(self.vad.is_speech(pcm[i:i+640], RATE)
                     for i in range(0, len(pcm), 640)) >= 3
        if not self.parts:
            if not voiced:
                self.before.append(samples)
                return None
            self.start = stamp
            self.parts.extend(self.before)
            self.before.clear()
        self.parts.append(samples)
        self.quiet = 0 if voiced else self.quiet + 1
        if self.quiet >= 3 or len(self.parts) >= 30:
            return self.flush()

    def flush(self):
        if not self.parts:
            return None
        audio = np.concatenate(self.parts)
        self.parts.clear()
        self.quiet = 0
        rms = float(np.sqrt(np.mean(audio * audio)))
        gain = min(4.0, 0.05 / max(rms, 1e-8),
                   0.95 / max(float(np.max(np.abs(audio))), 1e-8))
        return self.start, audio * max(1.0, gain)


class Session:
    def __init__(self, model, source, device, events):
        self.name, self.device, self.events = model, device, events
        self.cloud = model.startswith("gpt-")
        self.inputs = {s: Speech() for s in ([PC, MIC] if source == BOTH else [source])}
        self.audio = queue.Queue(maxsize=600 * len(self.inputs))
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.dropped = 0
        self.failure = None
        self.path = None
        self.streams = []

    def callback(self, source):
        def receive(data, frames, timing, status):
            with self.lock:
                if self.stop.is_set():
                    return
                if status:
                    if source == PC:
                        self.failure = str(status)
                        self.stop.set()
                        return
                    self.events.put(("warning", f"マイク入力に乱れがあります {status}"))
                try:
                    self.audio.put_nowait((source, datetime.now() - timedelta(seconds=BLOCK),
                                           data[:, 0].copy()))
                except queue.Full:
                    self.dropped += 1
        return receive

    def open_inputs(self):
        if PC in self.inputs:
            from loopback import LoopbackInput
            stream = LoopbackInput(self.callback(PC))
            stream.start()
            self.streams.append(stream)
        if MIC in self.inputs:
            stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32",
                                    device=self.device, blocksize=3200, callback=self.callback(MIC))
            self.streams.append(stream)
            stream.start()

    def close_inputs(self):
        while self.streams:
            stream = self.streams.pop()
            try:
                try:
                    stream.stop()
                finally:
                    stream.close()
            except Exception as exc:
                self.failure = f"入力停止エラー {exc}"

    def recognize(self, source, part):
        stamp, audio = part
        began = time.perf_counter()
        if self.cloud:
            segments, _ = self.model.transcribe(audio, source=source)
        else:
            segments, _ = self.model.transcribe(audio, language="ja", beam_size=5,
                                               temperature=0, vad_filter=True,
                                               condition_on_previous_text=False)
        for segment in segments:
            text = segment.text.strip()
            if text:
                line = f"[{stamp:%H:%M:%S}] [{source}] {text}"
                self.events.put(("line", line))
                if self.path is None:
                    path = OUTPUT / f"{self.started:%Y-%m-%d_%H-%M-%S_%f}.md"
                    with path.open("x", encoding="utf-8") as file:
                        file.write("# 文字起こし\n\n" + line + "\n\n")
                    self.path = path
                    self.events.put(("file", path))
                else:
                    with self.path.open("a", encoding="utf-8") as file:
                        file.write(line + "\n\n")
        api = f" ｜ API送信 {self.model.sent_seconds:.1f}秒" if self.cloud else ""
        self.events.put(("metrics", f"{source} {len(audio)/RATE:.1f}秒を "
                         f"{time.perf_counter()-began:.1f}秒で処理 ｜ 待機 {self.audio.qsize()*BLOCK:.1f}秒"
                         f" ｜ 欠落 {self.dropped*BLOCK:.1f}秒{api}"))

    def consume(self):
        while True:
            if self.stop.is_set():
                self.close_inputs()
                # Let any callback already inside the critical section finish.
                with self.lock:
                    if self.audio.empty():
                        break
            try:
                source, stamp, samples = self.audio.get(timeout=0.1)
            except queue.Empty:
                continue
            part = self.inputs[source].add(stamp, samples)
            if part is not None:
                self.recognize(source, part)
        tails = [(s, detector.flush()) for s, detector in self.inputs.items()]
        for source, part in sorted(((s, p) for s, p in tails if p), key=lambda x: x[1][0]):
            self.recognize(source, part)

    def run(self):
        self.model = None
        try:
            ensure_output()
            if self.cloud:
                from api_transcriber import APITranscriber
                self.model = APITranscriber(self.name)
            else:
                from faster_whisper import WhisperModel
                self.model = WhisperModel(self.name, device="cpu", compute_type="int8",
                                          cpu_threads=4, num_workers=1)
            if self.stop.is_set():
                return
            self.started = datetime.now()
            self.open_inputs()
            self.events.put(("status", "認識中 ｜ " + " ＋ ".join(self.inputs)))
            self.consume()
        except Exception as exc:
            self.failure = f"{exc}\n未処理の音声が残っている可能性があります。"
        finally:
            self.stop.set()
            self.close_inputs()
            try:
                if self.cloud and self.model is not None:
                    self.model.close()
            finally:
                self.model = None
                self.events.put(("done", self.failure))


class TranscriberApp:
    def __init__(self, root):
        self.root = root
        root.title("音声文字起こし v1.0.2")
        root.geometry("940x690")
        self.events = queue.Queue()
        self.session = None
        self.closing = False
        self.path = None
        devices = {f"{i}  {d['name']}": i for i, d in enumerate(sd.query_devices())
                   if d["max_input_channels"] > 0}
        self.devices = {"Windows 既定": None, **devices}
        panel = ttk.Frame(root, padding=14)
        panel.pack(fill="both", expand=True)
        row = ttk.Frame(panel)
        row.pack(fill="x")
        def choice(label, values, width):
            ttk.Label(row, text=label).pack(side="left")
            box = ttk.Combobox(row, values=values, width=width, state="readonly")
            box.current(0)
            box.pack(side="left", padx=(4, 14))
            box.bind("<<ComboboxSelected>>", self.configure)
            return box
        self.source = choice("入力", [BOTH, PC, MIC], 22)
        models = ["gpt-transcribe", "gpt-4o-transcribe", "gpt-4o-mini-transcribe"]
        if not FROZEN:
            models.extend(["base", "small", "medium"])
        self.model = choice("モデル", models, 25)
        self.start_button = ttk.Button(row, text="開始", command=self.start)
        self.start_button.pack(side="left", padx=4)
        self.stop_button = ttk.Button(row, text="停止", command=self.stop, state="disabled")
        self.stop_button.pack(side="left")
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=10)
        self.mic = choice("マイク", list(self.devices), 62)
        ttk.Button(row, text="保存先を開く", command=self.folder).pack(side="right")
        row = ttk.Frame(panel)
        row.pack(fill="x", pady=(0, 6))
        self.auto = tk.BooleanVar(value=True)
        self.auto_box = ttk.Checkbutton(row, variable=self.auto,
            text="停止時に原文をOpenAIに送信して議事録を作成（別途課金）")
        self.auto_box.pack(side="left")
        self.retry = ttk.Button(row, text="議事録を再試行", state="disabled", command=self.make_minutes)
        self.retry.pack(side="right")
        self.settings = ttk.Button(row, text="APIキー設定", command=self.open_settings)
        self.settings.pack(side="right", padx=6)
        self.generating = False
        self.sending = False
        self.backup_files = []
        row = ttk.Frame(panel)
        row.pack(fill="x")
        self.backup_button = ttk.Button(row, text="バックアップ設定",
            command=lambda: backup_dialog.show(root, self.refresh_backup))
        self.backup_button.pack(side="left")
        self.resend = ttk.Button(row, text="再送", command=self.send_backup, state="disabled")
        self.resend.pack(side="right")
        self.backup_label = ttk.Label(row, wraplength=670)
        self.backup_label.pack(side="left", padx=8)
        self.refresh_backup()
        def label(color):
            widget = ttk.Label(panel, foreground=color, wraplength=810)
            widget.pack(anchor="w", pady=2)
            return widget
        self.key_notice = label("#a52a2a")
        self.output_notice = label("#a52a2a")
        self.notice = label("#854500")
        self.status = label("#065b55")
        self.status.config(text="待機中")
        self.metrics = label("#424952")
        self.warning = label("#a52a2a")
        self.file = label("#424952")
        self.text = tk.Text(panel, wrap="word", font=("Yu Gothic UI", 11), padx=10, pady=8)
        self.text.pack(fill="both", expand=True, pady=6)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.prepare_output()
        self.configure()
        root.after(2000, self.check_audio)
        self.check_expiry()
        root.after(80, self.poll)

    def refresh_backup(self):
        try:
            cfg = backup.settings()
            msg = "自動保存先 ｜ " + cfg["repo"] if cfg and cfg["enabled"] else "GitHubへの自動保存はオフです"
        except Exception:
            msg = "バックアップ設定を読み取れません"
        self.backup_label.config(text=msg)

    def send_backup(self):
        self.sending = True
        for widget in (self.start_button, self.backup_button, self.resend, self.retry):
            widget.config(state="disabled")
        self.backup_label.config(text="バックアップ設定を確認中…")
        def worker():
            try:
                result = backup.send(self.backup_files)
            except backup.BackupError as exc:
                self.events.put(("backup_error", str(exc)))
            except Exception:
                self.events.put(("backup_error", "GitHubへの保存に失敗しました。設定と接続を確認してください。"))
            else:
                self.events.put(("backup_done", result))
        threading.Thread(target=worker).start()

    def open_settings(self):
        KeyDialog(self.root, self.model.get(), self.refresh_key)

    def refresh_key(self):
        try:
            current = api_keys.load()
            notice = current.warning() if current.key else "クラウドを使うには「APIキー設定」でキーを登録してください。"
        except api_keys.KeyErrorMessage as exc:
            notice = str(exc)
        self.key_notice.config(text=notice)

    def check_expiry(self):
        self.refresh_key()
        self.root.after(60000, self.check_expiry)

    def prepare_output(self):
        try:
            ensure_output()
        except OSError:
            messagebox.showerror("保存先エラー", f"保存先を作成できません。書き込み権限を確認してください。\n{OUTPUT}")
            return False
        return True

    def folder(self):
        if self.prepare_output():
            os.startfile(str(OUTPUT))

    def refresh_audio(self):
        self.output_notice.config(text="" if self.source.get() == MIC else output_warning())

    def check_audio(self):
        self.refresh_audio()
        self.root.after(2000, self.check_audio)

    def configure(self, event=None):
        self.refresh_audio()
        self.mic.config(state="disabled" if self.source.get() == PC else "readonly")
        cloud = self.model.get().startswith("gpt-")
        if event is not None and event.widget == self.model:
            self.auto.set(cloud)
        notice = ("選択した音声をOpenAI APIに送信します（従量課金）。" if cloud
                  else "PC内で認識します。")
        if self.source.get() != MIC:
            notice += " 既定の出力で鳴る通知音なども対象です。"
        if self.source.get() != PC:
            notice += " 会議アプリでミュート中もマイク音声を取得します。"
        if self.source.get() == BOTH:
            notice += " 二重認識を防ぐにはイヤホンを推奨します。"
        self.notice.config(text=notice)

    def start(self):
        if self.session or self.generating:
            return
        if not self.prepare_output():
            return
        self.refresh_audio()
        if not self.model.get().startswith("gpt-") and not find_spec("faster_whisper"):
            messagebox.showinfo("ローカル認識の追加", "アプリを閉じて Setup-Local.cmd を実行し、Start.cmd で起動してください。")
            return
        if self.model.get().startswith("gpt-") or self.auto.get():
            try:
                api_keys.require_key()
            except api_keys.KeyErrorMessage as exc:
                messagebox.showerror("APIキー設定", str(exc))
                self.open_settings()
                return
        self.session = Session(self.model.get(), self.source.get(),
                               self.devices[self.mic.get()], self.events)
        self.backup_button.config(state="disabled")
        self.resend.config(state="disabled")
        self.refresh_backup()
        for w in (self.source, self.mic, self.model, self.start_button, self.auto_box, self.retry, self.settings):
            w.config(state="disabled")
        self.stop_button.config(state="normal")
        self.text.delete("1.0", "end")
        self.path = None
        self.file.config(text="最初の認識結果から自動保存します")
        self.status.config(text="準備中…「認識中」になってから話してください")
        self.metrics.config(text="")
        self.warning.config(text="")
        threading.Thread(target=self.session.run).start()

    def stop(self):
        if self.session:
            self.session.stop.set()
            self.stop_button.config(state="disabled")
            self.status.config(text="停止処理中…残りの音声を認識・保存しています")

    def close(self):
        if self.sending:
            self.closing = True
            self.status.config(text="バックアップ完了後に終了します…")
        elif self.generating:
            self.closing = True
            self.status.config(text="議事録を保存してから終了します…")
        elif self.session:
            self.closing = True
            self.stop()
        else:
            self.root.destroy()

    def make_minutes(self):
        if self.generating or self.session or not self.path:
            return
        self.generating = True
        self.backup_button.config(state="disabled")
        self.resend.config(state="disabled")
        self.retry.config(state="disabled")
        self.status.config(text="原文保存済み ｜ クラウドで議事録を作成中…")
        for w in (self.start_button, self.auto_box, self.source, self.model, self.mic, self.settings):
            w.config(state="disabled")
        threading.Thread(target=self.minutes_worker, args=(self.path, self.dropped)).start()

    def minutes_worker(self, path, dropped):
        try:
            from minutes import generate
            result = generate(path, dropped)
        except api_keys.KeyErrorMessage as exc:
            self.events.put(("minutes_error", str(exc)))
        except RuntimeError as exc:
            self.events.put(("minutes_error", str(exc)))
        except Exception as exc:
            self.events.put(("minutes_error", f"生成または保存に失敗しました（{type(exc).__name__}）。"))
        else:
            self.events.put(("minutes", result))

    def poll(self):
        while not self.events.empty():
            kind, value = self.events.get_nowait()
            if kind == "line":
                self.text.insert("end", value + "\n")
                self.text.see("end")
            elif kind == "file":
                self.path = value
                self.file.config(text=f"自動保存中 ｜ {value.name}")
            elif kind in ("backup_done", "backup_error"):
                self.sending = False
                self.start_button.config(state="normal")
                self.backup_button.config(state="normal")
                if self.can_retry:
                    self.retry.config(state="normal")
                if kind == "backup_error":
                    self.closing = False
                    self.resend.config(state="normal")
                    self.backup_label.config(text="要確認 ｜ " + value)
                elif value:
                    self.backup_label.config(text=value)
                else:
                    self.refresh_backup()
                if self.closing:
                    self.root.destroy()
                    return
            elif kind in ("done", "minutes", "minutes_error"):
                if kind == "done":
                    self.dropped = self.session.dropped * BLOCK
                    self.session = None
                    if not value and self.path and self.auto.get():
                        self.make_minutes()
                        continue
                self.generating = False
                self.start_button.config(state="normal")
                self.settings.config(state="normal")
                self.auto_box.config(state="normal")
                self.stop_button.config(state="disabled")
                for w in (self.model, self.source):
                    w.config(state="readonly")
                self.configure()
                self.status.config(text="停止中")
                self.file.config(text=f"保存先 ｜ {self.path.name}" if self.path else "保存ファイルなし")
                if kind == "minutes":
                    try:
                        with value.open(encoding="utf-8") as saved:
                            title = saved.readline().strip().removeprefix("# ")
                    except (OSError, UnicodeError):
                        title = value.name
                    self.status.config(text="原文と議事録を保存しました ｜ " + title)
                    self.file.config(text=f"原文 ｜ {self.path.name}\n議事録 ｜ {value.name}")
                elif kind == "minutes_error":
                    self.closing = False
                    self.retry.config(state="normal")
                    self.status.config(text="原文保存済み ｜ 議事録の作成に失敗しました")
                    messagebox.showerror("議事録エラー", value + "\n原文は保存済みです。再試行で原文を再送します。")
                elif value:
                    self.status.config(text="文字起こしエラー")
                    self.closing = False
                    messagebox.showerror("文字起こしエラー", value)
                if self.path:
                    self.can_retry = kind == "minutes_error"
                    self.backup_files = [self.path] + ([value] if kind == "minutes" else [])
                    self.send_backup()
                    continue
                self.backup_button.config(state="normal")
                if self.closing:
                    self.root.destroy()
                    return
            elif kind != "status" or not self.session.stop.is_set():
                getattr(self, kind).config(text=value)
        self.root.after(80, self.poll)


if __name__ == "__main__":
    window = tk.Tk()
    if "--smoke-test" in sys.argv:
        window.withdraw()
        import minutes, loopback, api_transcriber
        from openai import OpenAI
        with OpenAI(api_key="offline-test") as client:
            assert client.audio.transcriptions and client.responses
        Speech()
        window.after(300, window.destroy)
    TranscriberApp(window)
    window.mainloop()
