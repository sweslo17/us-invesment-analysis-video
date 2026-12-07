"""edge-tts 握手版本守門 + 聲線退路(皆不連網)。

2026-10 Microsoft 對 v1 Sec-MS-GEC token 回 403;當時用墊片改走 api.msedgeservices.com,
但那條路 11–12 月起天天 429、終致斷片(12/4、12/7)。edge-tts 7.3.0 起改用 v2 token
走原 host,墊片已拆。這裡擋住依賴被降回 v1 token 的版本。
"""

import pytest
from edge_tts.constants import SEC_MS_GEC_VERSION, WSS_URL
from edge_tts.exceptions import NoAudioReceived

from pmb.tts import edge
from pmb.tts.edge import SynthResult, edge_synthesize

DEAD, ALIVE = "zh-TW-YunJheNeural", "zh-TW-HsiaoChenNeural"


def test_edge_tts_uses_v2_token():
    assert SEC_MS_GEC_VERSION.startswith("2-"), SEC_MS_GEC_VERSION


def test_edge_tts_uses_official_host():
    assert WSS_URL.startswith("wss://speech.platform.bing.com/"), WSS_URL


# ---- 聲線退路:某聲線在服務端失效(NoAudioReceived)時改用備援聲線,其他錯誤照常拋 ----


def _fake_edge(dead: set[str], calls: list[str], *, other_error: Exception | None = None):
    async def fake(text, out_path, voice, rate, pitch):
        calls.append(voice)
        if other_error is not None:
            raise other_error
        if voice in dead:
            raise NoAudioReceived("closed before audio")
        return SynthResult(audio_path=str(out_path), duration=1.0)

    return fake


def test_dead_voice_falls_back(monkeypatch, tmp_path):
    calls: list[str] = []
    monkeypatch.setattr(edge, "_edge_async", _fake_edge({DEAD}, calls))

    result = edge_synthesize(
        "我負成長", tmp_path / "a.mp3", voice=DEAD, fallback_voice=ALIVE, retry_delay=0
    )

    assert result.duration == 1.0
    assert calls == [DEAD, ALIVE]


def test_no_fallback_configured_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(edge, "_edge_async", _fake_edge({DEAD}, []))

    with pytest.raises(NoAudioReceived):
        edge_synthesize("我負成長", tmp_path / "a.mp3", voice=DEAD, retry_delay=0)


def test_fallback_same_as_voice_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(edge, "_edge_async", _fake_edge({DEAD}, []))

    with pytest.raises(NoAudioReceived):
        edge_synthesize(
            "我負成長", tmp_path / "a.mp3", voice=DEAD, fallback_voice=DEAD, retry_delay=0
        )


def test_network_error_not_masked_by_fallback(monkeypatch, tmp_path):
    # 429 之類是連線/限流,換聲線也沒用:照常重試後拋出,不偷換聲線
    calls: list[str] = []
    monkeypatch.setattr(
        edge, "_edge_async", _fake_edge(set(), calls, other_error=RuntimeError("429"))
    )

    with pytest.raises(RuntimeError, match="429"):
        edge_synthesize(
            "今天", tmp_path / "a.mp3", voice=DEAD, fallback_voice=ALIVE, retries=2, retry_delay=0
        )
    assert calls == [DEAD, DEAD]
