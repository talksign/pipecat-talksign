"""Offline fakes: a fake Talksign API (respx) serving tiny ffmpeg-made clips. No real hosts, no real keys."""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import numpy as np
import pytest
import respx

BASE = "https://api.example.invalid"  # never a real Talksign host
CDN = "https://cdn.example.invalid"
KEY = "sk-live-test_000000000000"
W, H = 48, 32


@pytest.fixture(autouse=True)
def _no_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TALKSIGN_API_KEY", raising=False)
    monkeypatch.delenv("TALKSIGN_BASE_URL", raising=False)


def _make_clip(path: Path, color: str, frames: int) -> bytes:
    subprocess.run(
        [
            "nice",
            "-n",
            "19",
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=64x48:r=30",
            "-frames:v",
            str(frames),
            "-pix_fmt",
            "yuv420p",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-threads",
            "1",
            str(path),
        ],
        check=True,
    )
    return path.read_bytes()


@pytest.fixture(scope="session")
def clips(tmp_path_factory: pytest.TempPathFactory) -> dict[str, bytes]:
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not installed")
    d = tmp_path_factory.mktemp("clips")
    return {
        "red": _make_clip(d / "red.mp4", "red", 6),
        "blue": _make_clip(d / "blue.mp4", "blue", 6),
        "green": _make_clip(d / "green.mp4", "green", 6),
        "idle": _make_clip(d / "idle.mp4", "black", 4),
    }


def color_of(frame: np.ndarray) -> str:
    r, g, b = frame[frame.shape[0] // 2, frame.shape[1] // 2].astype(int)
    if r > 150 and g < 100 and b < 100:
        return "red"
    if b > 150 and r < 100 and g < 100:
        return "blue"
    if g > 100 and r < 100 and b < 100:
        return "green"
    if r < 40 and g < 40 and b < 40:
        return "black"
    if r > 200 and g > 200 and b > 200:
        return "white"
    return "mix"


class FakeTalksign:
    """Records every realtime call; each word of the text maps to the clip of the same colour."""

    def __init__(self, router: respx.MockRouter, clips: dict[str, bytes], delay: float = 0.0) -> None:
        self.texts: list[str] = []
        self.auth: list[str | None] = []
        self.delay = delay
        router.post(BASE + "/v1/speech-to-sign/realtime").mock(side_effect=self._realtime)
        self.avatar_gets = 0
        router.get(url__startswith=BASE + "/v1/avatars/").mock(side_effect=self._avatar)
        router.get(url__startswith=CDN).mock(
            side_effect=lambda req: httpx.Response(200, content=clips[req.url.path.strip("/").removesuffix(".mp4")])
        )

    async def _avatar(self, req: httpx.Request) -> httpx.Response:
        self.avatar_gets += 1
        await asyncio.sleep(0.05)  # free idle-loop lookup at session start
        return httpx.Response(200, json={"success": True, "data": {"idle": {"url": f"{CDN}/idle.mp4?sig=1"}}})

    async def _realtime(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        self.texts.append(body["text"])
        self.auth.append(req.headers.get("authorization"))
        await asyncio.sleep(self.delay)
        words = [w.strip(".,!?").lower() for w in body["text"].split()]
        playlist = [{"gloss": w.upper(), "url": f"{CDN}/{w}.mp4?sig=1"} for w in words if w]
        return httpx.Response(
            200, json={"success": True, "data": {"playlist": playlist, "idle": {"url": f"{CDN}/idle.mp4?sig=1"}}}
        )


@pytest.fixture
def fake_api(clips):
    with respx.mock(assert_all_called=False) as router:  # unmocked hosts raise: nothing leaves the machine
        yield FakeTalksign(router, clips)
