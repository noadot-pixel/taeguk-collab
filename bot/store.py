"""봇 자체 저장소(SQLite).

디스코드 계정 하나에 wplace 계정 여러 개를 묶어 기록한다(설계안 v3 5장).
- active   : 공동 작업에 쓰는 계정. 디스코드 계정당 하나만. 이 계정에만 토큰을 발급한다.
- reported : 본인이 신고해 관리자가 확인한 추가 계정. 기록만 하고 토큰은 발급하지 않는다.
- pending  : 관리자 검토 대기.
같은 wplace 번호는 한 디스코드 계정에만 연결된다(다른 사람 번호는 자동 이전하지 않음).
토큰은 원문을 저장하지 않고 해시만 남긴다(회수할 때만 필요).
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    wplace_id   INTEGER PRIMARY KEY,
    discord_id  TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    status      TEXT    NOT NULL CHECK (status IN ('pending', 'active', 'reported')),
    coords      TEXT,
    source      TEXT    NOT NULL DEFAULT 'pixel',
    created_at  INTEGER NOT NULL,
    decided_at  INTEGER,
    decided_by  TEXT
);
CREATE INDEX IF NOT EXISTS accounts_by_discord ON accounts (discord_id);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_per_discord ON accounts (discord_id) WHERE status = 'active';

CREATE TABLE IF NOT EXISTS tokens (
    token_hash  TEXT    PRIMARY KEY,
    wplace_id   INTEGER NOT NULL,
    discord_id  TEXT    NOT NULL,
    scope       TEXT    NOT NULL,
    issued_at   INTEGER NOT NULL,
    revoked_at  INTEGER
);
CREATE INDEX IF NOT EXISTS live_tokens_by_discord ON tokens (discord_id) WHERE revoked_at IS NULL;

CREATE TABLE IF NOT EXISTS bans (
    discord_id  TEXT    PRIMARY KEY,
    reason      TEXT    NOT NULL,
    banned_by   TEXT    NOT NULL,
    banned_at   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audit (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    at          INTEGER NOT NULL,
    actor_id    TEXT    NOT NULL,
    action      TEXT    NOT NULL,
    target      TEXT,
    detail      TEXT
);
"""


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True)
class Account:
    wplace_id: int
    discord_id: str
    name: str
    status: str
    coords: str | None
    source: str
    created_at: int


@dataclass(frozen=True)
class Token:
    token_hash: str
    wplace_id: int
    discord_id: str
    scope: str
    issued_at: int


class Conflict(Exception):
    """요청한 wplace 번호가 이미 다른 디스코드 계정에 연결돼 있음."""


class Store:
    def __init__(self, path: str | Path):
        self.db = sqlite3.connect(str(path), isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # --- accounts -------------------------------------------------------------------------

    def account(self, wplace_id: int) -> Account | None:
        row = self.db.execute("SELECT * FROM accounts WHERE wplace_id = ?", (wplace_id,)).fetchone()
        return _account(row)

    def accounts_of(self, discord_id: str) -> list[Account]:
        rows = self.db.execute(
            "SELECT * FROM accounts WHERE discord_id = ? ORDER BY status = 'active' DESC, created_at",
            (discord_id,),
        ).fetchall()
        return [_account(r) for r in rows]

    def active_account(self, discord_id: str) -> Account | None:
        row = self.db.execute(
            "SELECT * FROM accounts WHERE discord_id = ? AND status = 'active'", (discord_id,)
        ).fetchone()
        return _account(row)

    def request_account(self, discord_id: str, wplace_id: int, name: str, coords: str | None) -> Account:
        """검토 대기 등록. 이미 본인 것이면 이름/좌표만 갱신, 남의 것이면 Conflict."""
        with self._tx():
            existing = self.account(wplace_id)
            if existing is not None and existing.discord_id != discord_id:
                raise Conflict(existing.discord_id)
            if existing is None:
                self.db.execute(
                    "INSERT INTO accounts (wplace_id, discord_id, name, status, coords, created_at)"
                    " VALUES (?, ?, ?, 'pending', ?, ?)",
                    (wplace_id, discord_id, name, coords, now_ms()),
                )
            else:
                self.db.execute(
                    "UPDATE accounts SET name = ?, coords = ? WHERE wplace_id = ?",
                    (name, coords, wplace_id),
                )
        return self.account(wplace_id)  # type: ignore[return-value]

    def approve(self, wplace_id: int, decided_by: str) -> Account:
        """승인. 그 사람의 첫 계정이면 active, 이미 active가 있으면 reported(추가 계정)."""
        with self._tx():
            acc = self.account(wplace_id)
            if acc is None or acc.status != "pending":
                raise LookupError("검토 대기 중인 요청이 아닙니다")
            status = "reported" if self.active_account(acc.discord_id) else "active"
            self.db.execute(
                "UPDATE accounts SET status = ?, decided_at = ?, decided_by = ? WHERE wplace_id = ?",
                (status, now_ms(), decided_by, wplace_id),
            )
        return self.account(wplace_id)  # type: ignore[return-value]

    def reject(self, wplace_id: int) -> Account | None:
        with self._tx():
            acc = self.account(wplace_id)
            if acc is None or acc.status != "pending":
                return None
            self.db.execute("DELETE FROM accounts WHERE wplace_id = ?", (wplace_id,))
        return acc

    def set_active(self, discord_id: str, wplace_id: int, decided_by: str) -> None:
        """그 사람의 다른 계정을 active로 바꾼다(기존 active는 reported로)."""
        with self._tx():
            acc = self.account(wplace_id)
            if acc is None or acc.discord_id != discord_id or acc.status == "pending":
                raise LookupError("이 사람의 확인된 계정이 아닙니다")
            self.db.execute(
                "UPDATE accounts SET status = 'reported' WHERE discord_id = ? AND status = 'active'",
                (discord_id,),
            )
            self.db.execute(
                "UPDATE accounts SET status = 'active', decided_at = ?, decided_by = ? WHERE wplace_id = ?",
                (now_ms(), decided_by, wplace_id),
            )

    def remove_account(self, discord_id: str, wplace_id: int) -> Account | None:
        with self._tx():
            acc = self.account(wplace_id)
            if acc is None or acc.discord_id != discord_id:
                return None
            self.db.execute("DELETE FROM accounts WHERE wplace_id = ?", (wplace_id,))
        return acc

    def import_active(self, discord_id: str, wplace_id: int, name: str, coords: str | None, source: str) -> bool:
        """다른 봇의 인증 기록을 그대로 active로 가져온다. 충돌·중복이면 False."""
        with self._tx():
            if self.account(wplace_id) is not None or self.active_account(discord_id) is not None:
                return False
            self.db.execute(
                "INSERT INTO accounts (wplace_id, discord_id, name, status, coords, source, created_at,"
                " decided_at, decided_by) VALUES (?, ?, ?, 'active', ?, ?, ?, ?, 'import')",
                (wplace_id, discord_id, name, coords, source, now_ms(), now_ms()),
            )
        return True

    # --- tokens ---------------------------------------------------------------------------

    def add_token(self, token_hash: str, wplace_id: int, discord_id: str, scope: str) -> None:
        self.db.execute(
            "INSERT INTO tokens (token_hash, wplace_id, discord_id, scope, issued_at) VALUES (?, ?, ?, ?, ?)",
            (token_hash, wplace_id, discord_id, scope, now_ms()),
        )

    def live_tokens(self, discord_id: str, wplace_id: int | None = None) -> list[Token]:
        sql = "SELECT * FROM tokens WHERE discord_id = ? AND revoked_at IS NULL"
        args: tuple = (discord_id,)
        if wplace_id is not None:
            sql += " AND wplace_id = ?"
            args += (wplace_id,)
        return [
            Token(r["token_hash"], r["wplace_id"], r["discord_id"], r["scope"], r["issued_at"])
            for r in self.db.execute(sql, args).fetchall()
        ]

    def mark_revoked(self, token_hash: str) -> None:
        self.db.execute(
            "UPDATE tokens SET revoked_at = ? WHERE token_hash = ? AND revoked_at IS NULL",
            (now_ms(), token_hash),
        )

    # --- bans -----------------------------------------------------------------------------

    def ban(self, discord_id: str, reason: str, banned_by: str) -> None:
        self.db.execute(
            "INSERT INTO bans (discord_id, reason, banned_by, banned_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (discord_id) DO UPDATE SET reason = excluded.reason,"
            " banned_by = excluded.banned_by, banned_at = excluded.banned_at",
            (discord_id, reason, banned_by, now_ms()),
        )

    def unban(self, discord_id: str) -> bool:
        return self.db.execute("DELETE FROM bans WHERE discord_id = ?", (discord_id,)).rowcount > 0

    def ban_of(self, discord_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM bans WHERE discord_id = ?", (discord_id,)).fetchone()

    # --- audit ----------------------------------------------------------------------------

    def audit(self, actor_id: str, action: str, target: str | None = None, detail: str | None = None) -> None:
        self.db.execute(
            "INSERT INTO audit (at, actor_id, action, target, detail) VALUES (?, ?, ?, ?, ?)",
            (now_ms(), actor_id, action, target, detail),
        )

    def prune_audit(self, keep_days: int) -> int:
        cutoff = now_ms() - keep_days * 86_400_000
        return self.db.execute("DELETE FROM audit WHERE at < ?", (cutoff,)).rowcount

    # --- helpers --------------------------------------------------------------------------

    def _tx(self):
        return _Transaction(self.db)


class _Transaction:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def __enter__(self):
        self.db.execute("BEGIN IMMEDIATE")

    def __exit__(self, exc_type, exc, tb):
        self.db.execute("ROLLBACK" if exc_type else "COMMIT")
        return False


def _account(row: sqlite3.Row | None) -> Account | None:
    if row is None:
        return None
    return Account(
        row["wplace_id"], row["discord_id"], row["name"], row["status"],
        row["coords"], row["source"], row["created_at"],
    )
