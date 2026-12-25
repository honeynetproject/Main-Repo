"""Sign-in for the dashboard (D-430). Standard library only; the Flask glue (cookie, forms, route gate) is in
``dashboard/app.py``.

What it is: one administrator account, checked by the dashboard's own server process before it serves any page, live
block, download or chart data. It is not a browser-side gate: a request without a valid signed session cookie gets the
sign-in page (or 401 for a live block), whatever the client.

What it stores, in ``DASHBOARD_STATE_DIR`` (a writable volume; the rest of the container stays read-only):

* ``admin-account.json``: the user name, an scrypt hash of the password (never the password), whether it must be
  changed, a generation counter (bumped by every change, so older session cookies stop working) and the last sign-in.
* ``session-key``: 32 random bytes that sign the session cookie.
* ``initial-admin-password.txt``: written once, on the first start, with a random one-time password; deleted when the
  administrator chooses their own password.

Every file is written atomically with mode 0600. Nothing here talks to AI Core.

Limits, stated on the Admin page too (the sign-in card shows none, owner 2026-12-25, D-438): the dashboard is served over plain HTTP on the management
network, so a password typed into it crosses that network unencrypted; there is one account; the failed-attempt counter
lives in memory and starts again when the dashboard restarts.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

USERNAME = "admin"
ACCOUNT_FILE = "admin-account.json"
INITIAL_FILE = "initial-admin-password.txt"
KEY_FILE = "session-key"
MIN_LENGTH, MAX_LENGTH = 12, 256
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 1          # about 32 MiB and 0.1 s per check
SESSION_SECONDS = 8 * 3600


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_password(password: str, n: int = SCRYPT_N) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=SCRYPT_R, p=SCRYPT_P, maxmem=128 * SCRYPT_R * n * 2,
                        dklen=32)
    return f"scrypt${n}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(dk)}"


def check_password(password: str, stored: str) -> bool:
    try:
        kind, n, r, p, salt, want = stored.split("$")
        n, r, p = int(n), int(r), int(p)
        if kind != "scrypt" or not (2 ** 10 <= n <= 2 ** 20 and 1 <= r <= 32 and 1 <= p <= 4):
            return False
        got = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), n=n, r=r, p=p,
                             maxmem=128 * r * n * 2, dklen=32)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, base64.b64decode(want))


def password_problem(new: str, confirm: str, current: str = "") -> Optional[str]:
    """Why a new password is refused, in words, or None."""
    if new != confirm:
        return "The two new passwords are not the same."
    if len(new) < MIN_LENGTH:
        return f"Use at least {MIN_LENGTH} characters."
    if len(new) > MAX_LENGTH:
        return f"Use at most {MAX_LENGTH} characters."
    if new.strip() != new or not new.strip():
        return "The password must not start or end with a space."
    if current and hmac.compare_digest(new.encode("utf-8"), current.encode("utf-8")):
        return "Choose a password different from the current one."
    if new.lower() in (USERNAME, "password", "administrator") or USERNAME in new.lower() and len(set(new.lower())) < 6:
        return "Choose a password that is not built from the user name."
    return None


def _write_private(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically, readable by the owner only."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp, path)


class AccountStore:
    """The administrator account in ``state_dir``. ``n`` is the scrypt cost of new hashes (tests use a smaller one)."""

    def __init__(self, state_dir, n: int = SCRYPT_N):
        self.dir = Path(state_dir) if state_dir else None
        self.n = n
        self._lock = threading.Lock()
        self._dummy = hash_password(secrets.token_urlsafe(16), n)   # equal work for an unknown user name

    # ---- set-up --------------------------------------------------------------------------------------------------
    def problem(self) -> Optional[str]:
        """Why sign-in cannot work here, in words for the administrator, or None."""
        if self.dir is None:
            return "Sign-in is not set up: DASHBOARD_STATE_DIR is not set, so no page can be shown."
        if not self.dir.is_dir():
            return f"Sign-in is not set up: the folder {self.dir} does not exist, so no page can be shown."
        if not os.access(self.dir, os.W_OK | os.X_OK):
            return f"Sign-in is not set up: the dashboard cannot write {self.dir}, so no page can be shown."
        return None

    def setup(self) -> None:
        """Create the cookie key and, on the very first start, the account with a random one-time password."""
        if self.problem():
            return
        with self._lock:
            key = self.dir / KEY_FILE
            if not key.exists():
                _write_private(key, secrets.token_hex(32))
            if not (self.dir / ACCOUNT_FILE).exists():
                first = secrets.token_urlsafe(18)
                self._save({"username": USERNAME, "hash": hash_password(first, self.n), "must_change": True,
                            "generation": 1, "created_at": _now(), "changed_at": None, "last_login_at": None})
                _write_private(self.dir / INITIAL_FILE,
                               "Dashboard sign-in, written once by the dashboard on its first start (D-430).\n"
                               f"User name: {USERNAME}\nOne-time password: {first}\n"
                               "The dashboard asks for a new password at the first sign-in and then deletes this file.\n")

    def secret_key(self) -> Optional[bytes]:
        try:
            return bytes.fromhex((self.dir / KEY_FILE).read_text("ascii").strip()) if self.dir else None
        except (OSError, ValueError):
            return None

    # ---- the account ---------------------------------------------------------------------------------------------
    def account(self) -> Optional[dict]:
        try:
            doc = json.loads((self.dir / ACCOUNT_FILE).read_text("utf-8")) if self.dir else None
        except (OSError, ValueError):
            return None
        ok = isinstance(doc, dict) and doc.get("username") == USERNAME and isinstance(doc.get("hash"), str)
        return doc if ok and isinstance(doc.get("generation"), int) else None

    def _save(self, doc: dict) -> None:
        _write_private(self.dir / ACCOUNT_FILE, json.dumps(doc, indent=1, sort_keys=True) + "\n")

    def verify(self, username: str, password: str) -> bool:
        acct = self.account()
        known = acct is not None and hmac.compare_digest((username or "").encode("utf-8"), USERNAME.encode("utf-8"))
        ok = check_password(password or "", acct["hash"] if known else self._dummy)
        return known and ok

    def set_password(self, new: str, *, must_change: bool = False) -> int:
        """Store a new password; returns the new generation (older session cookies stop working)."""
        with self._lock:
            acct = self.account() or {"username": USERNAME, "generation": 0, "created_at": _now(), "last_login_at": None}
            acct.update(hash=hash_password(new, self.n), must_change=must_change, generation=acct["generation"] + 1,
                        changed_at=_now())
            self._save(acct)
            if not must_change:
                try:
                    (self.dir / INITIAL_FILE).unlink()
                except FileNotFoundError:
                    pass
            return acct["generation"]

    def note_login(self, source: str) -> None:
        with self._lock:
            acct = self.account()
            if acct:
                acct.update(last_login_at=_now(), last_login_from=(source or "")[:64])
                self._save(acct)


class Throttle:
    """Failed attempts per key (the client address, and ``*`` for everyone). ``limit`` failures within ``window``
    seconds lock that key for ``lock_s`` seconds. In memory: a restart starts again."""

    def __init__(self, limit: int = 5, window: float = 300, lock_s: float = 60, every_limit: int = 20,
                 clock: Callable[[], float] = time.monotonic):
        self.limit, self.window, self.lock_s, self.every_limit, self.clock = limit, window, lock_s, every_limit, clock
        self._fails: dict = {}
        self._until: dict = {}
        self._lock = threading.Lock()

    def wait(self, key: str) -> int:
        """Seconds until ``key`` may try again (0: now)."""
        now = self.clock()
        with self._lock:
            return max(0, int(round(max(self._until.get(k, 0) for k in (key, "*")) - now)))

    def failure(self, key: str) -> None:
        now = self.clock()
        with self._lock:
            for k, limit in ((key, self.limit), ("*", self.every_limit)):
                recent = [t for t in self._fails.get(k, []) if now - t < self.window] + [now]
                self._fails[k] = recent
                if len(recent) >= limit:
                    self._until[k], self._fails[k] = now + self.lock_s, []

    def success(self, key: str) -> None:
        with self._lock:
            self._fails.pop(key, None)
            self._until.pop(key, None)


def safe_next(target: Optional[str]) -> Optional[str]:
    """A same-site path to return to after sign-in, or None (no other host, no scheme, no backslash tricks)."""
    if not target or not target.startswith("/") or target.startswith("//") or "\\" in target or len(target) > 512:
        return None
    if any(ord(ch) < 32 for ch in target):
        return None
    return target
