"""配音:edge-tts(免費、zh-TW、逐字時間戳)+ dry-run 用的靜音合成。

``edge_synthesize`` 走非官方 endpoint,包 retry;``silent_synth`` 不連網(產靜音),
供 dry-run 煙霧測試。兩者皆回傳 ``SynthResult``,介面一致(日後可替換 OpenAI/ElevenLabs)。
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from loguru import logger
from pydantic import BaseModel

from pmb.data.retry import call_with_retry

DEFAULT_VOICE = "zh-TW-HsiaoChenNeural"


class WordBoundary(BaseModel):
    text: str
    start: float  # 秒
    duration: float


class SynthResult(BaseModel):
    audio_path: str
    duration: float
    words: list[WordBoundary] = []


async def _edge_async(
    text: str, out_path: Path, voice: str, rate: str, pitch: str
) -> SynthResult:
    import edge_tts

    communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    words: list[WordBoundary] = []
    with open(out_path, "wb") as fh:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                fh.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                words.append(
                    WordBoundary(
                        text=chunk["text"],
                        start=chunk["offset"] / 1e7,  # 100ns → 秒
                        duration=chunk["duration"] / 1e7,
                    )
                )
    duration = (words[-1].start + words[-1].duration) if words else probe_duration(out_path)
    return SynthResult(audio_path=str(out_path), duration=duration, words=words)


def edge_synthesize(
    text: str,
    out_path: str | Path,
    *,
    voice: str = DEFAULT_VOICE,
    rate: str = "+30%",
    pitch: str = "+0Hz",
    retries: int = 3,
    retry_delay: float = 2.0,
    fallback_voice: str | None = None,
) -> SynthResult:
    """以 edge-tts 合成單段語音(含逐字時間戳)。

    ``rate`` 控制語速(短影片用快語速);``pitch`` 微調音高(如 "+5Hz" 可降低單調感,
    幅度別超過 ±15Hz)。

    ``fallback_voice``:``voice`` 在服務端合成不出音訊(``NoAudioReceived``,edge-tts 內部已
    重試過)時改用的聲線。微軟會無預警讓個別聲線失效(2026-12 起 zh-TW-YunJheNeural 對多數
    中文句子一律斷線),單一聲線不該拖垮整支片。連線/限流錯誤(如 429)換聲線也沒用,不走退路。
    """
    from edge_tts.exceptions import NoAudioReceived

    out_path = Path(out_path)

    def attempt() -> SynthResult:
        try:
            return asyncio.run(_edge_async(text, out_path, voice, rate, pitch))
        except NoAudioReceived as exc:
            if not fallback_voice or fallback_voice == voice:
                raise
            logger.warning(
                "聲線 {} 合成不出 {}({}),改用備援聲線 {}",
                voice, out_path.name, type(exc).__name__, fallback_voice,
            )
            return asyncio.run(_edge_async(text, out_path, fallback_voice, rate, pitch))

    return call_with_retry(
        attempt,
        retries=retries,
        delay=retry_delay,
        what=f"edge-tts {out_path.name}",
    )


def silent_synth(text: str, out_path: str | Path, *, duration: float = 4.0) -> SynthResult:
    """dry-run 用:產生 ``duration`` 秒靜音(不連網),介面同 edge_synthesize。"""
    out_path = Path(out_path)
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
            "-t", f"{duration}", "-q:a", "9", str(out_path),
        ],
        check=True,
        capture_output=True,
    )
    logger.debug("靜音配音 {}s → {}", duration, out_path)
    return SynthResult(audio_path=str(out_path), duration=duration, words=[])


def probe_duration(audio_path: str | Path) -> float:
    """用 ffprobe 量音檔長度(秒)。"""
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return float(result.stdout.strip())
