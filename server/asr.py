from __future__ import annotations
import asyncio
import json
from typing import Any, Optional

from fastapi import WebSocket

_ASR_MODEL = None  # lazy-loaded faster-whisper model


def _load_asr_model():
    global _ASR_MODEL
    if _ASR_MODEL is not None:
        return _ASR_MODEL
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception as e:
        raise RuntimeError(
            "faster-whisper is not installed. Add it to requirements.txt and rebuild the image."
        ) from e
    # CPU-friendly defaults
    _ASR_MODEL = WhisperModel("base", device="cpu", compute_type="int8")
    return _ASR_MODEL


class ASRSession:
    def __init__(self, sample_rate: int = 16000, buffer_seconds: float = 4.0):
        self.model = _load_asr_model()
        self.sample_rate = sample_rate
        self.live_audio_buffer: list[int] = []
        self.full_audio_data: list[int] = []
        self.max_buffer_samples = int(buffer_seconds * sample_rate)
        self._last_live: str = ""
        self._counter = 0

    def add_audio_chunk(self, pcm_bytes: bytes):
        import numpy as np  # local import to avoid module load if unused
        arr = np.frombuffer(pcm_bytes, dtype=np.int16)
        self.full_audio_data.extend(arr)
        self.live_audio_buffer.extend(arr)
        if len(self.live_audio_buffer) > self.max_buffer_samples:
            excess = len(self.live_audio_buffer) - self.max_buffer_samples
            self.live_audio_buffer = self.live_audio_buffer[excess:]

    def live_transcript(self) -> str:
        import numpy as np
        if len(self.live_audio_buffer) < self.sample_rate * 1.0:
            return ""
        audio = (np.array(self.live_audio_buffer, dtype=np.float32) / 32768.0)
        self._counter += 1
        try:
            segments, _ = self.model.transcribe(
                audio,
                language="en",
                beam_size=1,
                no_speech_threshold=0.3,
                vad_filter=True,
                vad_parameters=dict(min_silence_duration_ms=200),
                word_timestamps=False,
            )
            text = " ".join(s.text.strip() for s in segments).strip()
            if text and (text != self._last_live or self._counter % 3 == 0):
                self._last_live = text
                return text
        except Exception:
            pass
        return ""

    def final_transcript(self) -> str:
        import numpy as np
        if not self.full_audio_data:
            return "No audio recorded"
        audio = (np.array(self.full_audio_data, dtype=np.float32) / 32768.0)
        try:
            segments, _ = self.model.transcribe(
                audio,
                language="en",
                beam_size=5,
                vad_filter=True,
            )
            return ("".join(s.text for s in segments)).strip()
        except Exception:
            return "Error generating final transcript"


class FFmpegBridge:
    def __init__(self):
        self.proc: Optional[asyncio.subprocess.Process] = None
        self.running = False

    async def start(self):
        cmd = [
            "ffmpeg",
            "-f", "webm", "-i", "pipe:0",
            "-f", "s16le", "-ar", "16000", "-ac", "1",
            "-hide_banner", "-loglevel", "error",
            "-y", "pipe:1",
        ]
        self.proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self.running = True

    async def write(self, data: bytes):
        if self.proc and self.proc.stdin and not self.proc.stdin.is_closing():
            self.proc.stdin.write(data)
            await self.proc.stdin.drain()

    async def read_stdout(self, n: int = 8192) -> bytes:
        if not self.proc or not self.proc.stdout:
            return b""
        return await self.proc.stdout.read(n)

    async def stop(self):
        self.running = False
        if self.proc:
            if self.proc.stdin and not self.proc.stdin.is_closing():
                self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                self.proc.kill()
                await self.proc.wait()


async def asr_websocket(ws: WebSocket):
    await ws.accept()
    # Lazy check for model availability
    try:
        _load_asr_model()
    except Exception as e:
        await ws.send_json({"type": "error", "message": str(e)})
        await ws.close()
        return

    session = ASRSession()
    bridge = FFmpegBridge()
    await bridge.start()

    async def pump_pcm():
        while bridge.running:
            chunk = await bridge.read_stdout(8192)
            if not chunk:
                break
            session.add_audio_chunk(chunk)

    async def live_loop():
        while bridge.running:
            await asyncio.sleep(0.8)
            text = session.live_transcript()
            if text:
                try:
                    await ws.send_json({"type": "live_transcript", "text": text})
                except Exception:
                    break

    pcm_task = asyncio.create_task(pump_pcm())
    live_task = asyncio.create_task(live_loop())

    disconnected = False
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                disconnected = True
                break
            if "bytes" in msg and msg["bytes"]:
                await bridge.write(msg["bytes"])  # webm/opus chunk
                continue
            if "text" in msg and msg["text"]:
                try:
                    data = json.loads(msg["text"]) or {}
                    if data.get("type") == "stop_recording":
                        break
                except Exception:
                    # ignore unparsable text
                    pass
    finally:
        await bridge.stop()
        live_task.cancel()
        pcm_task.cancel()
        try:
            await asyncio.gather(live_task, pcm_task, return_exceptions=True)
        except Exception:
            pass
        # Send final transcript only if socket is still open from our side
        if not disconnected:
            try:
                final_text = session.final_transcript()
                await ws.send_json({"type": "final_transcript", "text": final_text})
            except Exception:
                pass
            # Try closing; swallow "already closed" situations
            try:
                await ws.close()
            except Exception:
                pass
