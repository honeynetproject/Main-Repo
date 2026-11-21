"""The HTTP adapter for the Cowrie control extension v3 (D-129, D-134, D-233; design v3 3.6).

Standard library only (``http.client``, ``json``, ``urllib.parse``). It talks to
``cowrie.output.cdpcontrol`` on the private ``control_plane`` address (``CDP_CONTROL_URL``, e.g.
``http://172.28.0.10:2224``) with a bearer token (``CDP_CONTROL_TOKEN``) that never appears in any
outcome, audit record or exception message.

Semantics (Phase 13 v2): the adapter trusts only ``cdp-cowrie-ext-v3``. ``supported_profiles()`` is the set of
profiles that ``/health`` (cached for ``health_ttl_s``) lists in ``supported_profiles`` **and** whose every module
(``PROFILE_MODULES``) the per-module health reports as pin-verified, applicable and lab-verified; without
``hook_ok: true`` it is empty, so the controller rejects every profile action as ``profile_unsupported``.
``session_info()`` is the ``/profile`` read-back with the commands and seconds since the last profile change and the
delay spent, which the controller's switch limit and delay budget use (D-224, D-239). ``apply_profile`` is POST then GET: ``ok`` only when
the read-back shows the requested profile. A 404 means the extension no longer holds the session
(``session_not_found``); a refused connection is ``adapter_unavailable``; a timeout is
``adapter_timeout``; anything else is ``adapter_error``. The registry write is atomic and the GET is
the truth.

Audit F-08 (2026-11-19): when the POST succeeded, the read-back is retried once within the
caller's deadline. If it still fails, or shows a different profile, the outcome is a failure with
``state_uncertain=True``: the POST may have taken effect, so the controller restores the last valid
profile (and verifies the restore by read-back) instead of believing nothing changed. A 404 on the
read-back means the session ended in between (``session_not_found``). The whole call, including
the retry, stays within ``deadline_s``.
"""
from __future__ import annotations

import http.client
import json
import os
import time
from typing import Callable, FrozenSet, Optional
from urllib.parse import urlsplit

from ai_core.rl.actions import PROFILES

from .adapter import (CODE_ADAPTER_ERROR, CODE_ADAPTER_TIMEOUT, CODE_ADAPTER_UNAVAILABLE, CODE_SESSION_NOT_FOUND,
                      AdapterOutcome)
from .audit import safe_code
from .profiles import PROFILE_TO_ACTION

ADAPTER_VERSION = "cdp-cowrie-http-adapter-v1"
EXTENSION_VERSION_EXPECTED = "cdp-cowrie-ext-v3"         # v3: every profile of cdp-actions-v2 (D-233)
# Historical: the D-130 binding set of extension v2. Kept only because the frozen Phase 13A tooling restates and
# compares it (ai_core/rl_training/support.py, scripts/phase13a/run_phase13a.py); it no longer limits anything.
BOUND_PROFILES: FrozenSet[str] = frozenset({"SAFE_BASELINE", "PROFILE_A", "PROFILE_G"})      # D-130 (history)
# Profile composition of extension v3 (docs/DECEPTION_ACTIONS.md §4), restated because the controller cannot import
# the extension; tests/unit/test_phase13v2_controller.py asserts equality with cdpdeception_core.PROFILE_MODULES.
PROFILE_MODULES = {
    "SAFE_BASELINE": ("M-NET-DENY",), "PROFILE_A": ("M-NET-OFFLINE",),
    "PROFILE_B": ("M-NET-SIMULATE", "M-EXEC-SIMULATE", "M-PKG-SIMULATE"), "PROFILE_C": ("M-NET-OFFLINE", "M-DELAY"),
    "PROFILE_D": ("M-NET-OFFLINE", "M-DECOY"), "PROFILE_E": ("M-NET-OFFLINE", "M-BREADCRUMB"),
    "PROFILE_F": ("M-NET-OFFLINE", "M-FRICTION"), "PROFILE_G": ("M-NET-OFFLINE", "M-TEMPLATES-CTX")}
SESSION_INFO_INT_FIELDS = ("command_count", "commands_since_change", "delay_spent_ms", "delay_budget_ms")
HEALTH_PATH = "/internal/v1/health"
MAX_RESPONSE_BYTES = 65536
ENV_URL = "CDP_CONTROL_URL"
ENV_TOKEN = "CDP_CONTROL_TOKEN"


class AdapterConfigError(ValueError):
    pass


def _clip(text: str, n: int = 160) -> str:
    text = "".join(ch if ch.isprintable() else "?" for ch in str(text))
    return text if len(text) <= n else text[: n - 1] + "~"


class CowrieHttpAdapter:
    name = "cowrie-http"
    version = ADAPTER_VERSION
    mechanism = "cdpcontrol-plugin-http"

    def __init__(self, base_url: Optional[str] = None, token: Optional[str] = None, *, timeout_s: float = 5.0,
                 health_ttl_s: float = 5.0, clock: Callable[[], float] = time.monotonic, env=None):
        env = os.environ if env is None else env
        base_url = env.get(ENV_URL) if base_url is None else base_url
        token = env.get(ENV_TOKEN) if token is None else token
        parts = urlsplit(base_url or "")
        if parts.scheme != "http" or not parts.hostname or parts.path not in ("", "/") or parts.query or parts.fragment:
            raise AdapterConfigError("base_url must be http://host[:port] with no path")
        if not isinstance(token, str) or len(token) < 32 or not token.isprintable() or " " in token:
            raise AdapterConfigError("the control token must be a printable string of at least 32 characters")
        if not (isinstance(timeout_s, (int, float)) and 0 < timeout_s <= 60):
            raise AdapterConfigError("timeout_s must be in (0, 60]")
        self._host, self._port = parts.hostname, parts.port or 80
        self._token = token
        self._timeout = float(timeout_s)
        self._health_ttl = float(health_ttl_s)
        self._clock = clock
        self._health: Optional[dict] = None
        self._health_at: Optional[float] = None
        self.cowrie_version: Optional[str] = None

    # ---- transport ------------------------------------------------------------------------------
    def _request(self, method: str, path: str, body: Optional[dict], timeout: float):
        """Returns (status, json_or_None). Raises OSError/TimeoutError/HTTPException/ValueError."""
        data = None if body is None else json.dumps(body, sort_keys=True).encode("utf-8")
        headers = {"Authorization": "Bearer " + self._token, "Connection": "close", "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(data))
        conn = http.client.HTTPConnection(self._host, self._port, timeout=timeout)
        try:
            conn.request(method, path, body=data, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
        finally:
            conn.close()
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ValueError("response too large")
        payload = json.loads(raw.decode("utf-8")) if raw.strip() else None
        return resp.status, payload

    def _call(self, method: str, path: str, body: Optional[dict], timeout: float):
        """Maps transport failures to adapter codes: (status, payload, code)."""
        try:
            status, payload = self._request(method, path, body, timeout)
        except TimeoutError:
            return None, None, CODE_ADAPTER_TIMEOUT
        except ConnectionError:
            return None, None, CODE_ADAPTER_UNAVAILABLE
        except OSError as e:
            if isinstance(e, TimeoutError) or "timed out" in str(e):
                return None, None, CODE_ADAPTER_TIMEOUT
            return None, None, CODE_ADAPTER_UNAVAILABLE
        except (http.client.HTTPException, ValueError):
            return None, None, CODE_ADAPTER_ERROR
        return status, payload, None

    # ---- health and support --------------------------------------------------------------------
    def health(self, *, force: bool = False) -> Optional[dict]:
        now = self._clock()
        if not force and self._health_at is not None and now - self._health_at <= self._health_ttl:
            return self._health
        status, payload, code = self._call("GET", HEALTH_PATH, None, self._timeout)
        self._health_at = now
        self._health = payload if (status == 200 and isinstance(payload, dict)) else None
        self._health_failure = None if self._health else (code or status)
        if self._health:
            v = self._health.get("cowrie_version")
            self.cowrie_version = v if isinstance(v, str) and safe_code(v) else None
        return self._health

    def hook_ok(self) -> bool:
        h = self.health()
        return bool(h) and h.get("hook_ok") is True and h.get("extension_version") == EXTENSION_VERSION_EXPECTED

    def _profiles(self, field: str, attr: str) -> FrozenSet[str]:
        if not self.hook_ok():
            return frozenset()
        claimed = self._health.get(field) if self._health else None
        modules = self._health.get("modules") if self._health else None
        if not isinstance(claimed, list) or not isinstance(modules, dict):
            return frozenset()
        out = set()
        for p in claimed:
            mods = PROFILE_MODULES.get(p) if isinstance(p, str) else None
            if mods and all(isinstance(modules.get(m), dict) and modules[m].get("pin_ok") is True
                            and modules[m].get("applicable") is True and modules[m].get(attr) is True for m in mods):
                out.add(p)
        return frozenset(out)

    def supported_profiles(self) -> FrozenSet[str]:
        """Profiles the controller may bind: listed as supported and every module lab-verified (D-233)."""
        return self._profiles("supported_profiles", "verified")

    def applicable_profiles(self) -> FrozenSet[str]:
        """Profiles the extension can apply (pins and content verified), lab-verified or not."""
        return self._profiles("applicable_profiles", "applicable")

    def session_info(self, session_id: str, *, deadline_s: float = 5.0) -> Optional[dict]:
        """The extension's ``/profile`` read-back with the v3 fields, validated; ``{"session_not_found": True}`` on
        404; None when it cannot be read (the controller then fails closed)."""
        if not safe_code(session_id):
            return None
        status, payload, code = self._call("GET", f"/internal/v1/sessions/{session_id}/profile", None,
                                           max(0.1, min(self._timeout, float(deadline_s))))
        if code is None and status == 404:
            return {"session_not_found": True}
        if code is not None or status != 200 or not isinstance(payload, dict):
            return None
        out = {"active_profile": payload.get("active_profile") if payload.get("active_profile") in PROFILES else None,
               "delay_budget_exhausted": payload.get("delay_budget_exhausted") is True}
        for key in SESSION_INFO_INT_FIELDS:
            v = payload.get(key)
            if v is not None and (not isinstance(v, int) or isinstance(v, bool) or v < 0):
                return None
            out[key] = v
        secs = payload.get("seconds_since_change")
        if secs is not None and (not isinstance(secs, (int, float)) or isinstance(secs, bool) or secs < 0):
            return None
        out["seconds_since_change"] = secs
        return out

    def instance_id(self) -> Optional[str]:
        h = self.health()
        v = h.get("instance_id") if h else None
        return v if isinstance(v, str) and safe_code(v) else None

    # ---- apply ----------------------------------------------------------------------------------
    def apply_profile(self, session_id: str, profile: str, *, previous: str, deadline_s: float,
                      decision_id: Optional[str] = None) -> AdapterOutcome:
        if not safe_code(session_id) or profile not in PROFILES:
            return AdapterOutcome(False, CODE_ADAPTER_ERROR, "invalid session id or profile")
        if self.health() is None:                         # never apply without knowing the extension's support
            fail = getattr(self, "_health_failure", None)
            if fail == 401:
                return AdapterOutcome(False, CODE_ADAPTER_ERROR, "control endpoint rejected the credentials (401)")
            if fail == CODE_ADAPTER_TIMEOUT:
                return AdapterOutcome(False, CODE_ADAPTER_TIMEOUT, "control endpoint health timed out")
            return AdapterOutcome(False, CODE_ADAPTER_UNAVAILABLE, "control endpoint health unavailable")
        if profile not in self.supported_profiles():
            return AdapterOutcome(False, "profile_unsupported", f"{profile} has no verified binding")
        started = time.monotonic()
        budget = max(0.1, float(deadline_s))

        def remaining() -> float:
            return budget - (time.monotonic() - started)

        timeout = max(0.1, min(self._timeout, remaining()))
        body = {"decision_id": decision_id or "00000000-0000-4000-8000-000000000000",
                "action_id": PROFILE_TO_ACTION[profile], "parameters": {}, "profile": profile,
                "previous": previous if previous in PROFILES else None}
        path = f"/internal/v1/sessions/{session_id}/actions"
        status, payload, code = self._call("POST", path, body, timeout)
        if code is not None:
            return AdapterOutcome(False, code, "control endpoint " + code.replace("adapter_", ""))
        inst = payload.get("instance_id") if isinstance(payload, dict) else None
        inst = inst if isinstance(inst, str) and safe_code(inst) else None
        observed_prev = payload.get("previous_profile") if isinstance(payload, dict) else None
        observed_prev = observed_prev if observed_prev in PROFILES else None
        if status == 404:
            return AdapterOutcome(False, CODE_SESSION_NOT_FOUND, "the extension holds no such live session",
                                  instance_id=inst)
        if status == 401:
            return AdapterOutcome(False, CODE_ADAPTER_ERROR, "control endpoint rejected the credentials (401)")
        if status == 503:
            detail = payload.get("code") if isinstance(payload, dict) else None
            return AdapterOutcome(False, CODE_ADAPTER_UNAVAILABLE, _clip(f"control endpoint unavailable: {detail or 503}"),
                                  instance_id=inst)
        if status != 200:
            return AdapterOutcome(False, CODE_ADAPTER_ERROR, _clip(f"control endpoint answered {status}"), instance_id=inst)
        # read-back is the truth; one retry within the deadline (F-08)
        observed, g_status = None, None
        for attempt in range(2):
            left = remaining()
            if attempt and left < 0.05:
                break
            g_status, g_payload, g_code = self._call("GET", f"/internal/v1/sessions/{session_id}/profile", None,
                                                     max(0.05, min(self._timeout, left)))
            if g_code is None and g_status == 404:
                return AdapterOutcome(False, CODE_SESSION_NOT_FOUND, "the session ended before the read-back",
                                      instance_id=inst, observed_previous=observed_prev)
            if g_code is None and g_status == 200 and isinstance(g_payload, dict):
                observed = g_payload.get("active_profile")
                observed = observed if observed in PROFILES else None
                break
            g_status = None
        if g_status is None:
            return AdapterOutcome(False, CODE_ADAPTER_ERROR, "profile read-back failed after apply; state uncertain",
                                  instance_id=inst, observed_previous=observed_prev, state_uncertain=True)
        if observed != profile:
            return AdapterOutcome(False, CODE_ADAPTER_ERROR, "read-back shows a different profile than requested",
                                  observed_profile=observed, instance_id=inst, observed_previous=observed_prev,
                                  state_uncertain=True)
        return AdapterOutcome(True, "profile_applied", "registry state configured and verified by read-back",
                              observed_profile=observed, instance_id=inst, observed_previous=observed_prev)
