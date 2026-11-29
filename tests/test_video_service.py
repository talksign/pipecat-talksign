"""Runs TalksignVideoService inside a real Pipecat pipeline (pipecat.tests.utils.run_test) against a fake API."""

from __future__ import annotations

import numpy as np
from pipecat.frames.frames import (
    CancelFrame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    OutputImageRawFrame,
    TTSAudioRawFrame,
    TTSStartedFrame,
    TTSStoppedFrame,
    TTSTextFrame,
)
from pipecat.tests.utils import SleepFrame, run_test

from pipecat_talksign import TalksignVideoService

from .conftest import BASE, KEY, H, W, color_of

OPTS = {"crossfade_ms": 0}


def make_service(**kw):
    return TalksignVideoService(api_key=KEY, base_url=BASE, width=W, height=H, source_options=OPTS, **kw)


def images(frames):
    out = []
    for f in frames:
        if isinstance(f, OutputImageRawFrame):
            assert f.size == (W, H) and f.format == "RGB" and len(f.image) == W * H * 3
            out.append(np.frombuffer(f.image, dtype=np.uint8).reshape(H, W, 3))
    return out


def runs(colors):
    return [c for i, c in enumerate(colors) if i == 0 or colors[i - 1] != c]


def tts_words(*words):
    return [TTSTextFrame(text=w, text_type="word") for w in words]


async def test_signs_tts_text_in_order_and_passes_frames_through(fake_api):
    service = make_service()
    audio = TTSAudioRawFrame(audio=b"\x00\x01" * 160, sample_rate=16000, num_channels=1)
    llm = LLMTextFrame(text="ignored in tts mode")
    sent = [
        TTSStartedFrame(),
        audio,
        llm,
        *tts_words("Red", "blue."),
        *tts_words("Green"),
        TTSStoppedFrame(),
        SleepFrame(sleep=1.5),
    ]
    down, _ = await run_test(service, frames_to_send=sent)

    # text reached Echo in order, sentence by sentence (the TTS stop flushes the partial one)
    assert fake_api.texts == ["Red blue.", "Green"]
    assert all(a == f"Bearer {KEY}" for a in fake_api.auth)

    # every non-video frame passed through unchanged and in order
    others = [f for f in down if not isinstance(f, OutputImageRawFrame)]
    assert others[1] is audio and others[2] is llm
    assert [type(f).__name__ for f in others] == [
        "TTSStartedFrame",
        "TTSAudioRawFrame",
        "LLMTextFrame",
        "TTSTextFrame",
        "TTSTextFrame",
        "TTSTextFrame",
        "TTSStoppedFrame",
    ]

    imgs = images(down)
    assert len(imgs) >= 30  # ~30 FPS for ~1.5 s
    seq = [c for c in runs([color_of(i) for i in imgs]) if c in ("red", "blue", "green", "black")]
    assert seq.index("red") < seq.index("blue") < seq.index("green")
    assert seq[-1] == "black"  # back to the idle loop after the answer
    assert service._source is None  # EndFrame closed it


async def test_llm_text_source(fake_api):
    service = make_service(text_source="llm")
    sent = [
        LLMFullResponseStartFrame(),
        LLMTextFrame(text="Blue "),
        LLMTextFrame(text="red"),
        *tts_words("green."),
        LLMFullResponseEndFrame(),
        SleepFrame(sleep=0.6),
    ]
    down, _ = await run_test(service, frames_to_send=sent)
    assert fake_api.texts == ["Blue red"]
    assert sum(isinstance(f, TTSTextFrame) for f in down) == 1


async def test_interruption_stops_signing_and_returns_to_idle(fake_api):
    service = make_service()
    long = " ".join(["red", "blue"] * 10) + "."

    sent = [
        *tts_words("green."),
        SleepFrame(sleep=0.5),
        *tts_words(long),
        SleepFrame(sleep=0.5),
        InterruptionFrame(),
        SleepFrame(sleep=0.8),
    ]
    down, _ = await run_test(service, frames_to_send=sent)

    assert fake_api.texts[0] == "green."
    assert len(fake_api.texts) == 2
    idx = next(i for i, f in enumerate(down) if isinstance(f, InterruptionFrame))
    before = runs([color_of(i) for i in images(down[:idx])])
    after = [color_of(i) for i in images(down[idx:])]
    assert "red" in before or "blue" in before  # was signing the long answer
    # 20 words x 6 frames would take ~4 s; after the interruption only idle frames follow
    assert after[-10:] == ["black"] * 10
    assert after.count("red") + after.count("blue") <= 6


async def test_cancel_frame_shuts_down_cleanly(fake_api):
    service = make_service()
    sent = [*tts_words("red."), SleepFrame(sleep=0.4), CancelFrame()]
    down, _ = await run_test(service, frames_to_send=sent, send_end_frame=False)
    assert any(isinstance(f, OutputImageRawFrame) for f in down)
    assert service._source is None and service._video_task is None and service._client is None


async def test_external_client_is_not_closed(fake_api):
    from talksign import AsyncTalksign

    async with AsyncTalksign(api_key=KEY, base_url=BASE) as client:
        service = TalksignVideoService(client=client, width=W, height=H, source_options=OPTS)
        await run_test(service, frames_to_send=[*tts_words("blue."), SleepFrame(sleep=0.3)])
        assert service._client is client
        assert fake_api.texts == ["blue."]


def test_bad_text_source():
    import pytest

    with pytest.raises(ValueError):
        TalksignVideoService(api_key=KEY, text_source="audio")  # type: ignore[arg-type]


async def test_avatar_visible_almost_at_once_before_any_reply(fake_api):
    """The idle lookup + download start with the pipeline: the avatar shows within ~0.3 s, no reply needed."""
    service = make_service()
    down, _ = await run_test(service, frames_to_send=[SleepFrame(sleep=0.8)])
    cs = [color_of(f) for f in images(down)]
    assert fake_api.avatar_gets == 1 and fake_api.texts == []
    assert "black" in cs and cs.index("black") <= 9, cs[:12]  # <= 0.3 s of plain background at 30 FPS
