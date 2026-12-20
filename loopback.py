"""WASAPI loopback capture; only memory buffers are used."""
import math
import threading

import numpy as np
import pyaudiowpatch as pa
from scipy.signal import resample_poly


class LoopbackInput:
    def __init__(self, callback):
        self.callback = callback
        self.done = threading.Event()
        self.thread = None

    def start(self):
        self.manager = pa.PyAudio()
        try:
            device = self.manager.get_default_wasapi_loopback()
            self.name = device['name']
            self.rate = int(device['defaultSampleRate'])
            self.channels = int(device['maxInputChannels'])
            self.frames = self.rate // 5
            self.stream = self.manager.open(format=pa.paFloat32, channels=self.channels,
                                            rate=self.rate, input=True,
                                            input_device_index=device['index'],
                                            frames_per_buffer=self.frames)
        except Exception:
            self.manager.terminate()
            raise
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        divisor = math.gcd(self.rate, 16000)
        pending = np.empty(0, dtype=np.float32)
        try:
            self._read_blocks(divisor, pending)
        finally:
            self.stream.stop_stream()
            self.stream.close()
            self.manager.terminate()

    def _read_blocks(self, divisor, pending):
        while not self.done.is_set():
            try:
                data = self.stream.read(self.frames, exception_on_overflow=True)
                mono = np.frombuffer(data, dtype=np.float32).reshape(-1, self.channels).mean(axis=1)
                mono = resample_poly(mono, 16000 // divisor, self.rate // divisor).astype(np.float32)
                pending = np.concatenate((pending, mono))
                while len(pending) >= 3200:
                    self.callback(pending[:3200, None], 3200, None, None)
                    pending = pending[3200:]
            except Exception as exc:
                if not self.done.is_set():
                    self.callback(np.zeros((3200, 1), dtype=np.float32), 3200, None,
                                  f'再生音声の取得エラー: {exc}')
                break

    def stop(self):
        self.done.set()
        if self.thread:
            self.thread.join(timeout=2)

    def close(self):
        # The reader owns the native stream and closes it after read returns.
        # Never close a PortAudio stream concurrently with its blocking read.
        self.done.set()
