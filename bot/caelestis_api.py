"""공동 작업 서버(Caelestis 백엔드) 관리자 API 클라이언트.

봇은 같은 compose 네트워크 안에서 백엔드를 직접 부른다(외부에 관리자 포트를 열 필요 없음).
- 발급: POST {base}/v1/admin/tokens {label, scope} -> {token, tokenHash, ...}
- 회수: DELETE {base}/v1/admin/tokens/{tokenHash} -> 204 (해당 토큰의 실시간 연결도 끊김)

토큰 라벨 끝의 "[wplace:<번호>]"가 그 토큰을 한 wplace 계정에 묶는다
(core/apps/backend/src/auth/painter-binding.ts).
"""
from __future__ import annotations

from dataclasses import dataclass

import httpx

MAX_LABEL_LENGTH = 128


def bound_label(name: str, wplace_id: int) -> str:
    tag = f" [wplace:{wplace_id}]"
    head = f"#{wplace_id}"
    room = MAX_LABEL_LENGTH - len(tag) - len(head)
    clean = " ".join(name.split())[: max(room, 0)] or "member"
    return f"{clean}{head}{tag}"


@dataclass(frozen=True)
class MintedToken:
    token: str
    token_hash: str


class CaelestisError(Exception):
    pass


class CaelestisAdmin:
    def __init__(self, base_url: str, admin_token: str, timeout: float = 10.0):
        self.base = base_url.rstrip("/")
        self.client = httpx.AsyncClient(
            timeout=timeout, headers={"authorization": f"Bearer {admin_token}"}
        )

    async def close(self) -> None:
        await self.client.aclose()

    async def mint(self, name: str, wplace_id: int, scope: str) -> MintedToken:
        try:
            resp = await self.client.post(
                f"{self.base}/v1/admin/tokens",
                json={"label": bound_label(name, wplace_id), "scope": scope},
            )
        except httpx.HTTPError as error:
            raise CaelestisError(f"서버 연결 실패: {type(error).__name__}") from error
        if resp.status_code != 201:
            raise CaelestisError(f"토큰 발급 실패 (HTTP {resp.status_code})")
        body = resp.json()
        return MintedToken(token=body["token"], token_hash=body["tokenHash"])

    async def revoke(self, token_hash: str) -> None:
        try:
            resp = await self.client.delete(f"{self.base}/v1/admin/tokens/{token_hash}")
        except httpx.HTTPError as error:
            raise CaelestisError(f"서버 연결 실패: {type(error).__name__}") from error
        if resp.status_code != 204:
            raise CaelestisError(f"토큰 회수 실패 (HTTP {resp.status_code})")
