"""OpenAI transcription adapter. WAV payloads remain in memory."""
import io
import api_keys
import wave
from types import SimpleNamespace

import numpy as np
from openai import OpenAI, APIStatusError, APIConnectionError


class APITranscriber:
    def __init__(self, model):
        self.client = OpenAI(api_key=api_keys.require_key(), base_url=api_keys.BASE_URL,
                             timeout=30, max_retries=0)
        self.model = model
        self.sent_seconds = 0.0
        self.previous_text = {}

    def transcribe(self, audio, source='', **kwargs):
        buffer = io.BytesIO()
        with wave.open(buffer, 'wb') as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(16000)
            wav.writeframes((np.clip(audio, -1, 1) * 32767).astype('<i2').tobytes())
        self.sent_seconds += len(audio) / 16000
        options = {}
        if self.model == 'gpt-transcribe':
            options['languages'] = ['ja']
            if source in self.previous_text:
                options['prompt'] = '直前の区間の文字起こし（文脈の参考）\n' + self.previous_text[source]
        else:
            options['language'] = 'ja'
        try:
            response = self.client.audio.transcriptions.create(
                model=self.model, file=('speech.wav', buffer.getvalue(), 'audio/wav'),
                response_format='json', **options)
        except APIStatusError as exc:
            raise RuntimeError(f'APIエラー HTTP {exc.status_code}。キー・残高・利用制限を確認してください。自動再送はしません。') from None
        except APIConnectionError:
            raise RuntimeError('APIに接続できませんでした。ネットワークを確認してください。自動再送はしません。') from None
        self.previous_text[source] = (response.text or '')[-500:]
        return [SimpleNamespace(text=response.text)], None

    def close(self):
        self.client.close()
