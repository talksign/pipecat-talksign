#
# Copyright 2026 Talksign
#
# SPDX-License-Identifier: Apache-2.0
#

"""Talksign video service: an Echo 2.0 avatar that signs the bot's replies."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any, Literal

from loguru import logger
from pipecat.frames.frames import (
    CancelFrame,
    EndFrame,
    Frame,
    InterruptionFrame,
    LLMFullResponseEndFrame,
    LLMTextFrame,
    OutputImageRawFrame,
    StartFrame,
    TextFrame,
    TTSStoppedFrame,
    TTSTextFrame,
)
from pipecat.processors.frame_processor import FrameDirection
from pipecat.services.ai_service import AIService
from pipecat.services.settings import ServiceSettings

try:
    from talksign import AsyncTalksign
    from talksign.video import EchoFrameSource
except ModuleNotFoundError as e:  # pragma: no cover
    logger.error(f"Exception: {e}")
    logger.error("In order to use Talksign, you need to `pip install pipecat-talksign`.")
    raise ImportError(f"Missing module: {e}") from e


TextSource = Literal["tts", "llm"]


class TalksignVideoService(AIService):
    """Signs the bot's replies in sign language with a Talksign Echo 2.0 avatar.

    Place it after the TTS service. It reads the text the bot speaks (``TTSTextFrame``; or
    ``LLMTextFrame`` with ``text_source="llm"``), sends it to Echo 2.0 and pushes the avatar's
    video as ``OutputImageRawFrame`` at ``fps`` frames per second. Between answers the avatar
    plays its idle loop. An ``InterruptionFrame`` stops signing at once. Every frame, audio
    included, passes through unchanged, so the bot's voice still plays.

    Set the output transport's ``video_out_width`` / ``video_out_height`` to ``width`` /
    ``height`` and ``video_out_enabled=True``.
    """

    def __init__(
        self,
        *,
        api_key: str | None = None,
        avatar: str = "arthur",
        language: str = "asl",
        width: int = 1280,
        height: int = 720,
        fps: float = 30.0,
        text_source: TextSource = "tts",
        base_url: str | None = None,
        client: AsyncTalksign | None = None,
        source_options: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        """Initialize the Talksign video service.

        Args:
            api_key: Talksign API key. Defaults to the ``TALKSIGN_API_KEY`` environment variable.
            avatar: Avatar id, e.g. ``"arthur"``.
            language: Sign language, e.g. ``"asl"``.
            width: Output video width in pixels.
            height: Output video height in pixels.
            fps: Output frame rate.
            text_source: ``"tts"`` signs ``TTSTextFrame`` (what is actually spoken, default);
                ``"llm"`` signs ``LLMTextFrame`` (lower latency; place the service after the LLM).
            base_url: Talksign API base URL. Defaults to ``TALKSIGN_BASE_URL`` or the public API.
            client: An existing ``talksign.AsyncTalksign`` client to use (not closed by the service).
            source_options: Extra keyword arguments for ``talksign.video.EchoFrameSource``
                (e.g. ``crossfade_ms``, ``background``).
            **kwargs: Additional arguments passed to the parent AIService.
        """
        kwargs.setdefault("settings", ServiceSettings(model=None))
        super().__init__(**kwargs)
        if text_source not in ("tts", "llm"):
            raise ValueError('text_source must be "tts" or "llm"')
        self._api_key = api_key
        self._base_url = base_url
        self._avatar = avatar
        self._language = language
        self._width = int(width)
        self._height = int(height)
        self._fps = float(fps)
        self._text_source: TextSource = text_source
        self._client = client
        self._own_client = client is None
        self._source_options = dict(source_options or {})
        self._source: EchoFrameSource | None = None
        self._video_task: asyncio.Task[None] | None = None
        self._need_space = False
        self._end_of_text: type[Frame] = TTSStoppedFrame if text_source == "tts" else LLMFullResponseEndFrame

    def can_generate_metrics(self) -> bool:
        """Talksign does not report Pipecat metrics yet."""
        return False

    @property
    def is_signing(self) -> bool:
        """True while the avatar is signing (a word is playing or queued)."""
        return self._source is not None and self._source.is_signing

    # -- lifecycle --------------------------------------------------------------
    async def start(self, frame: StartFrame) -> None:
        """Opens the Echo stream and starts pushing video frames."""
        await super().start(frame)
        if self._source is not None:
            return
        if self._client is None:
            self._client = AsyncTalksign(api_key=self._api_key, base_url=self._base_url)
        self._source = EchoFrameSource.from_client(
            self._client,
            avatar=self._avatar,
            language=self._language,
            width=self._width,
            height=self._height,
            fps=self._fps,
            **self._source_options,
        )
        self._source.start()  # idle lookup + download now, so the avatar shows within ~0.3 s
        self._video_task = self.create_task(self._video_loop(), "talksign_video")

    async def stop(self, frame: EndFrame) -> None:
        """Stops the video and closes the Echo stream."""
        await super().stop(frame)
        await self._close()

    async def cancel(self, frame: CancelFrame) -> None:
        """Stops the video and closes the Echo stream at once."""
        await super().cancel(frame)
        await self._close()

    async def cleanup(self) -> None:
        """Releases everything still open."""
        await super().cleanup()
        await self._close()

    async def _close(self) -> None:
        source, self._source = self._source, None
        task, self._video_task = self._video_task, None
        if task is not None:
            await self.cancel_task(task)
        if source is not None:
            with contextlib.suppress(Exception):
                await source.aclose()
        if self._own_client and self._client is not None:
            client, self._client = self._client, None
            with contextlib.suppress(Exception):
                await client.aclose()

    async def _video_loop(self) -> None:
        source = self._source
        assert source is not None
        size = (self._width, self._height)
        try:
            async for image in source:
                await self.push_frame(OutputImageRawFrame(image=image.tobytes(), size=size, format="RGB"))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await self.push_error(error_msg=f"Talksign video stopped: {e}", exception=e)

    # -- frames -----------------------------------------------------------------
    def _wants(self, frame: Frame) -> bool:
        if self._text_source == "tts":
            return isinstance(frame, TTSTextFrame)
        return isinstance(frame, LLMTextFrame)

    def _push_text(self, frame: TextFrame) -> None:
        if self._source is None or not frame.text:
            return
        text = frame.text
        if not frame.includes_inter_frame_spaces and self._need_space and not text[:1].isspace():
            text = " " + text
        self._source.push_text(text)
        self._need_space = not text[-1:].isspace()

    async def process_frame(self, frame: Frame, direction: FrameDirection) -> None:
        """Feeds the bot's text to Echo and passes every frame through unchanged."""
        await super().process_frame(frame, direction)

        if direction == FrameDirection.DOWNSTREAM and self._source is not None:
            if isinstance(frame, InterruptionFrame):
                self._source.interrupt()
                self._need_space = False
            elif isinstance(frame, TextFrame) and self._wants(frame):
                self._push_text(frame)
            elif isinstance(frame, self._end_of_text):
                self._source.flush()
                self._need_space = False

        await self.push_frame(frame, direction)
