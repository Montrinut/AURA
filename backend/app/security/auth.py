"""Host-issued pairing codes and persistent, revocable sessions."""

import hashlib
import hmac
import re
import secrets
from datetime import UTC, datetime, timedelta
from threading import Lock
from time import monotonic

from sqlalchemy import select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.db.models import SessionRecord

PAIRING_SECONDS = 5 * 60
SESSION_TTL = timedelta(hours=12)
_PAIRING_CODE = re.compile(r"[A-Za-z0-9_-]{22}")
_SESSION_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def csrf_for_session(token: str) -> str:
    """Derive a value distinct from the bearer credential for this session."""
    return hmac.digest(token.encode("ascii"), b"aura.session.csrf.v1", "sha256").hex()


class AuthService:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._pair_lock = Lock()
        self._pairing: tuple[str, float] | None = None

    def start_pairing(self) -> str:
        """Issue a new single-use code for presentation on the host console."""
        code = secrets.token_urlsafe(16)
        with self._pair_lock:
            self._pairing = (_digest(code), monotonic() + PAIRING_SECONDS)
        return code

    def pair(self, code: str) -> str | None:
        if not _PAIRING_CODE.fullmatch(code):
            return None
        with self._pair_lock:
            if self._pairing is None:
                return None
            expected, deadline = self._pairing
            if monotonic() >= deadline:
                self._pairing = None
                return None
            if not secrets.compare_digest(_digest(code), expected):
                return None

            token = secrets.token_urlsafe(32)
            now = datetime.now(UTC)
            with Session(self.engine) as session, session.begin():
                session.add(
                    SessionRecord(
                        token_hash=_digest(token),
                        created_at=now,
                        expires_at=now + SESSION_TTL,
                    )
                )
            self._pairing = None
            return token

    def is_active(self, token: str) -> bool:
        if not _SESSION_TOKEN.fullmatch(token):
            return False
        with Session(self.engine) as session:
            return (
                session.scalar(
                    select(SessionRecord.id).where(
                        SessionRecord.token_hash == _digest(token),
                        SessionRecord.expires_at > datetime.now(UTC),
                        SessionRecord.revoked_at.is_(None),
                    )
                )
                is not None
            )

    def revoke(self, token: str) -> None:
        with Session(self.engine) as session, session.begin():
            session.execute(
                update(SessionRecord)
                .where(
                    SessionRecord.token_hash == _digest(token),
                    SessionRecord.revoked_at.is_(None),
                )
                .values(revoked_at=datetime.now(UTC))
            )

    def revoke_all(self) -> None:
        now = datetime.now(UTC)
        with Session(self.engine) as session, session.begin():
            session.execute(
                update(SessionRecord)
                .where(
                    SessionRecord.revoked_at.is_(None), SessionRecord.expires_at > now
                )
                .values(revoked_at=now)
            )
