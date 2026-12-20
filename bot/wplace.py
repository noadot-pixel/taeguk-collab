"""wplace 공유 링크 해석과 픽셀 작성자 조회.

미르봇/keibot-verify가 쓰는 방식과 같다: 사용자가 직접 칠한 픽셀의 공유 링크
(https://wplace.live/?lat=..&lng=..)를 받아 타일·픽셀 좌표로 바꾸고, wplace 백엔드에
그 칸을 마지막으로 칠한 계정(paintedBy)을 묻는다.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

import httpx

WPLACE_MAP_SIZE = 2048000.0
TILE_SIZE = 1000
MAX_LINK_LENGTH = 500
PIXEL_API = "https://backend.wplace.live/s0/pixel/{tx}/{ty}"


@dataclass(frozen=True)
class PixelCoords:
    tx: int
    ty: int
    px: int
    py: int

    @property
    def global_xy(self) -> tuple[int, int]:
        return self.tx * TILE_SIZE + self.px, self.ty * TILE_SIZE + self.py

    def as_text(self) -> str:
        return f"{self.tx},{self.ty},{self.px},{self.py}"

    @classmethod
    def from_text(cls, text: str) -> "PixelCoords":
        tx, ty, px, py = (int(p) for p in text.split(","))
        return cls(tx, ty, px, py)


@dataclass(frozen=True)
class Painter:
    wplace_id: int
    name: str


def extract_latlng(url: str) -> tuple[float, float] | None:
    """wplace.live(또는 하위 도메인) 링크에서 lat/lng만 뽑는다. 아니면 None."""
    if len(url) > MAX_LINK_LENGTH:
        return None
    try:
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").lower()
        if host != "wplace.live" and not host.endswith(".wplace.live"):
            return None
        qs = parse_qs(parsed.query)
        lat = float(qs["lat"][0])
        lng = float(qs["lng"][0])
    except (KeyError, IndexError, ValueError):
        return None
    if not (-90.0 < lat < 90.0 and -180.0 <= lng <= 180.0):
        return None
    return lat, lng


def parse_link(url: str) -> PixelCoords | None:
    """공유 링크를 (tx, ty, px, py)로 바꾼다. 실패하면 None.

    wplace가 공유하는 좌표는 픽셀 정중앙(N.5)이라, round() 대신 floor()를 써야 부동소수점
    오차로 옆 칸이 조회되는 일이 없다(keibot-verify에서 실제로 겪고 고친 문제).
    """
    latlng = extract_latlng(url)
    if latlng is None:
        return None
    lat, lng = latlng
    global_x = WPLACE_MAP_SIZE * (lng + 180.0) / 360.0
    y_norm = math.log(math.tan((math.radians(lat) + math.pi / 2) / 2)) / math.pi
    global_y = WPLACE_MAP_SIZE * (1.0 - y_norm) / 2.0
    tx, px = divmod(math.floor(global_x), TILE_SIZE)
    ty, py = divmod(math.floor(global_y), TILE_SIZE)
    return PixelCoords(tx, ty, px, py)


def canonical_link(url: str) -> str | None:
    """관리 채널에 올릴 때 쓰는, lat/lng만 남긴 링크."""
    latlng = extract_latlng(url)
    if latlng is None:
        return None
    return f"https://wplace.live/?lat={latlng[0]}&lng={latlng[1]}"


async def fetch_painter(coords: PixelCoords, client: httpx.AsyncClient | None = None) -> Painter | None:
    """그 칸을 칠한 계정. 빈칸이거나 조회에 실패하면 None."""
    owns_client = client is None
    client = client or httpx.AsyncClient(timeout=10.0)
    try:
        resp = await client.get(
            PIXEL_API.format(tx=coords.tx, ty=coords.ty),
            params={"x": coords.px, "y": coords.py},
        )
        if resp.status_code != 200:
            return None
        painted = resp.json().get("paintedBy") or {}
        wplace_id, name = painted.get("id"), painted.get("name")
        if not isinstance(wplace_id, int) or wplace_id <= 0 or not isinstance(name, str):
            return None
        return Painter(wplace_id=wplace_id, name=name)
    except (httpx.HTTPError, ValueError):
        return None
    finally:
        if owns_client:
            await client.aclose()
