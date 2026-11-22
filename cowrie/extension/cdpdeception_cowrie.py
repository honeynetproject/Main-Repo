"""Cowrie 3.1.5 binding of the CDP deception modules (``cdp-cowrie-ext-v3``; D-217 to D-220, D-233 to D-240).

The pure behaviour lives in ``cdpdeception_core``; this module turns its decisions into Cowrie command classes and
filesystem changes. Every class answers from vetted content or from the core's text functions: nothing here opens
a network connection, starts a process, writes to the host filesystem or interprets attacker input. Exercised against the real
Cowrie classes by ``cdpdeception_trial`` during the image build.

``Binder.bind`` is what the ``getCommand`` hook calls for every resolution:
1. it prepares the session once (the /etc/hosts reader of M-BREADCRUMB) and applies pending D/E overlays;
2. it asks ``cdpdeception_core.decide`` which module answers;
3. it returns a class: a project class, a subclass of the stock class (observers, M-DELAY), the stock class, or
   None (``SAFE_BASELINE``'s "command not found"). A stock egress class is never returned (D-218).

Telemetry goes through the session's own ``EventLog`` (``protocol.events.dispatch``), which binds ``session``,
``src_ip`` and ``protocol`` authoritatively (D-220); per-session caps and de-duplication come from the core.
"""
from __future__ import annotations

import getopt
import posixpath
import re
import stat
import time
import weakref
from typing import Callable, Optional

from cowrie.shell import fs as cfs
from cowrie.shell.command import HoneyPotCommand

try:
    from . import cdpcontrol_core as core
    from . import cdpdeception_core as dc
except ImportError:  # pragma: no cover - top-level import outside the package
    import cdpcontrol_core as core  # type: ignore[no-redef]
    import cdpdeception_core as dc  # type: ignore[no-redef]

EVENT_FORMAT = "CDP deception %(eventid)s (profile %(profile)s)"
SSH_OPTIONS = "-1246AaCfgKkMNnqsTtVvXxYb:c:D:e:F:i:L:l:m:O:o:p:R:S:w:"     # Command_ssh's getopt string (pinned)
REMOTE_RE = re.compile(r"^(?:([A-Za-z0-9._-]{1,32})@)?([A-Za-z0-9._-]{1,253}|\[[0-9A-Fa-f:.]{2,45}\]):(.*)$")
AUTH_TRIES = 3


def write_virtual_file(fs, path: str, data: bytes, uid: int, gid: int, mode: int, ctime=None) -> bool:
    """Create ``path`` in the session's virtual filesystem holding ``data`` (the node keeps the bytes, so copies made
    by Cowrie's cp keep them too). Raises Cowrie's PermissionDenied/FileNotFound like ``mkfile``."""
    if not fs.mkfile(path, uid, gid, len(data), stat.S_IFREG | mode, ctime):
        return False
    node = fs.getfile(path, follow_symlinks=False)
    if node is None:
        return False
    node[cfs.A_CONTENTS] = bytes(data)
    node[cfs.A_SIZE] = len(data)
    node[cfs.A_REALFILE] = None
    return True


def ensure_dirs(fs, directory: str, uid: int, gid: int, ctime: float) -> None:
    parts = [p for p in directory.split("/") if p]
    for i in range(1, len(parts) + 1):
        path = "/" + "/".join(parts[:i])
        if fs.exists(path):
            continue
        private = parts[i - 1].startswith(".")
        fs.mkdir(path, uid, gid, 4096, stat.S_IFDIR | (0o700 if private else 0o755), ctime)


def _last_date(stamp: float, *, seconds: bool = False) -> str:
    """util-linux ``last`` date format (as Cowrie's own last command prints it)."""
    t = time.localtime(stamp)
    text = time.strftime("%a %b ", t) + f"{t.tm_mday:2d}" + time.strftime(" %H:%M", t)
    if seconds:
        text += time.strftime(":%S %Y", t)
    return text


def _systemd_span(seconds: float) -> str:
    s = max(0, int(seconds))
    w, s = divmod(s, 604800)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    if w:
        return f"{w} week{'s' if w > 1 else ''} {d} day{'s' if d != 1 else ''}"
    if d:
        return f"{d} day{'s' if d > 1 else ''} {h}h"
    if h:
        return f"{h}h {m}min"
    return f"{m}min {s}s"


def _docker_span(seconds: float) -> str:
    s = max(0, int(seconds))
    for unit, size in (("week", 604800), ("day", 86400), ("hour", 3600), ("minute", 60)):
        if s >= size:
            n = s // size
            return f"{n} {unit}{'s' if n > 1 else ''}"
    return "Less than a second"


def template_values(proto, user: dict, service: Optional[str] = None) -> dict:
    """Template values from stock Cowrie's own facts, so templates agree with what stock commands show (D-234)."""
    from cowrie.core import utils as cutils
    now = time.time()
    up = proto.uptime()
    boot = proto.boot_time()
    login = float(getattr(proto, "logintime", now))
    client = str(getattr(proto, "clientIP", "") or "")
    host_ip = str(getattr(proto, "kippoIP", "") or "")
    username = str(user.get("username", "root"))
    values = {"time": time.strftime("%H:%M:%S"), "uptime": cutils.uptime(up), "uptime_ago": _systemd_span(up),
              "uptime_short": _docker_span(up), "boot_start": time.strftime("%b%d", time.localtime(boot)),
              "boot_long": time.strftime("%a %Y-%m-%d %H:%M:%S %Z", time.localtime(boot)),
              "user8": f"{username:8s}", "client_ip": client, "client_port": str(getattr(proto, "realClientPort", "")),
              "client16": f"{client:16s}", "client17": client[:17].ljust(17),
              "login_hm": time.strftime("%H:%M", time.localtime(login)), "last_login": _last_date(login),
              "wtmp_begins": _last_date(boot, seconds=True), "host_ip": host_ip,
              "host_net": host_ip.rsplit(".", 1)[0] if host_ip.count(".") == 3 else host_ip,
              "service": service or ""}
    for key, ago, dur in (("last_prev1", 11520, 2280), ("last_prev2", 35220, 3900), ("last_prev3", 68700, 720)):
        start = login - ago
        values[key] = (f"{_last_date(start)} - {time.strftime('%H:%M', time.localtime(start + dur))}  "
                       f"({dur // 3600:02d}:{dur % 3600 // 60:02d})")
    try:
        import cowrie.commands.ifconfig as ifc
        live = max(0.0, now - login)
        rx = ifc.base_rx_bytes + int(live * ifc.rx_rate)
        tx = ifc.base_tx_bytes + int(live * ifc.tx_rate)
        lo = ifc.base_lo_bytes + int(live * ifc.lo_rate)
        values.update({"hwaddr": ifc.HWaddr, "inet6": ifc.inet6, "rx_packets": str(int(rx / ifc.avg_packet_size)),
                       "tx_packets": str(int(tx / ifc.avg_packet_size)), "lo_packets": str(int(lo / ifc.avg_packet_size)),
                       "rx_bytes": f"{rx} ({rx / 1e6:.1f} MB)", "tx_bytes": f"{tx} ({tx / 1e6:.1f} MB)",
                       "lo_bytes": f"{lo} ({lo / 1e6:.1f} MB)"})
    except Exception:  # noqa: BLE001 - interface values unavailable: placeholders render empty
        pass
    return values


def _command_word(obj) -> Optional[str]:
    argv0 = getattr(getattr(obj, "pp", None), "argv0", None)
    if argv0:
        return argv0
    name = type(obj).__name__
    return name[len("Command_"):] if name.startswith("Command_") else None


# ---- the mixin every project class uses ------------------------------------------------------------------------------

class CdpMixin:
    """Helpers shared by project classes; the binder sets ``_cdp_*`` class attributes on each per-call subclass."""
    _cdp_binder: "Binder" = None  # type: ignore[assignment]
    _cdp_sid: Optional[str] = None
    _cdp_stock = None
    _cdp_cmd = ""
    _cdp_decision: Optional[dc.Decision] = None
    _cdp_mode: Optional[str] = None

    def cdp_state(self) -> dc.DeceptionState:
        return self._cdp_binder.state_for(self._cdp_sid)

    def cdp_emit(self, eventid: str, dedupe=None, **fields) -> None:
        self._cdp_binder.emit(self.protocol, self._cdp_sid, eventid, dedupe, **fields)

    def cdp_observe(self, response_class: str) -> None:
        self._cdp_binder.observe_consistency(self.protocol, self._cdp_sid, self._cdp_cmd, response_class)

    def cdp_resolve(self, arg) -> str:
        return self.fs.resolve_path(str(arg), self.cwd)

    def cdp_interactive(self) -> bool:
        return (not getattr(self.pp, "stdin_from_pipe", False) and getattr(self.protocol, "terminal", None) is not None
                and hasattr(self.protocol, "historyLines"))

    def cdp_fallback(self) -> None:
        """Hand the command to the stock class, or answer exactly as Cowrie does when stock has none."""
        self.cdp_observe("stock")
        if self._cdp_stock is not None:
            self.exec_command(self.pp, self._cdp_stock, *self.args)
            return
        name = self._cdp_cmd
        self.protocol.events.dispatch("cowrie.command.failed", "Command not found: %(input)s",
                                      input=" ".join([name] + [str(a) for a in self.args]))
        self.errorWrite(self.shell.command_not_found_message(name))
        self.exit(127)

    def cdp_lure_check(self, host, tool: str) -> None:
        binder = self._cdp_binder
        if not host or binder.content is None or "E" not in self.cdp_state().overlays_applied:
            return
        lure = binder.content.lure_for(host)
        if lure is not None:
            self.cdp_emit(dc.EV_LURE_FOLLOWED, dedupe=(lure.lure_id, tool), lure_id=lure.lure_id,
                          host=dc.normalize_host(host) or lure.names[0], tool=tool)

    def cdp_decoy_check(self, args, operation: str) -> None:
        binder = self._cdp_binder
        if binder.content is None or "D" not in self.cdp_state().overlays_applied:
            return
        for arg in args:
            path = self.cdp_resolve(arg)
            decoy = binder.content.decoy_at(path)
            if decoy is not None:
                self.cdp_emit(dc.EV_DECOY_ACCESS, dedupe=(decoy.file_id, operation), decoy_id=decoy.file_id,
                              path=decoy.path, operation=operation)

    # -- the password-prompt flows (sudo/passwd friction, auth refused by a lure host) ---------------------------
    def cdp_prompt_flow(self, mode: str, prompt: str, finish: Callable[[], None]) -> None:
        self._cdp_mode, self._cdp_prompt, self._cdp_finish, self._cdp_tries = mode, prompt, finish, 0
        self.protocol.password_input = True
        self.write(prompt)

    def lineReceived(self, line: str) -> None:
        mode = getattr(self, "_cdp_mode", None)
        if mode is None:
            return super().lineReceived(line)
        self._cdp_tries += 1
        self.write("\n")
        if mode == "passwd" and self._cdp_tries == 1:
            self.write("Retype new password: ")
            return
        if mode in ("sudo", "auth") and self._cdp_tries < (dc.SUDO_TRIES if mode == "sudo" else AUTH_TRIES):
            self.errorWrite("Sorry, try again.\n" if mode == "sudo" else "Permission denied, please try again.\n")
            self.write(self._cdp_prompt)
            return
        self._cdp_end_prompt()
        self._cdp_finish()

    def _cdp_end_prompt(self) -> None:
        self._cdp_mode = None
        if getattr(self, "protocol", None) is not None:
            self.protocol.password_input = False

    def handle_CTRL_C(self) -> None:
        if getattr(self, "_cdp_mode", None) is not None:
            self._cdp_end_prompt()
        super().handle_CTRL_C()

    def connectionLost(self) -> None:
        self._cdp_mode = None
        super().connectionLost()


class CdpCommand(CdpMixin, HoneyPotCommand):
    pass


# ---- network modules -------------------------------------------------------------------------------------------

class NetCommand(CdpCommand):
    """M-NET-OFFLINE / M-NET-SIMULATE for one egress tool. No connection, no reactor network call (D-218)."""
    _cdp_tool = "wget"
    _cdp_net_mode = "offline"
    _cdp_listening = False

    def start(self) -> None:
        tool, mode = self._cdp_tool, self._cdp_net_mode
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        if mode == "simulate":
            plan = dc.net_simulate_plan(tool, self.args)
            if plan is not None and self._simulate(plan, now):
                return
        res = dc.net_offline(tool, self.args, now)
        self.cdp_lure_check(res.host, tool)
        self.cdp_emit(dc.EV_NET_BLOCKED, tool=tool, mode="offline", host=res.host)
        if tool == "nc" and res.exit_code == 0 and not res.stderr:
            self._cdp_listening = True                     # nc -l: a listener nobody connects to, until ^C/EOF
            return
        if res.stdout:
            self.write(res.stdout)
        if res.stderr:
            self.errorWrite(res.stderr)
        self.exit(res.exit_code)

    def eofReceived(self) -> None:
        if self._cdp_listening:
            self.exit(0)

    def _stdout_is_terminal(self) -> bool:
        targets = getattr(self.pp, "targets", None) or {}
        return targets.get(1, ("terminal", None))[0] == "terminal"

    def _write_error(self, tool: str, target: str) -> None:
        if tool == "wget":
            self.errorWrite(f"{target}: No such file or directory\n")
            self.exit(3)
        elif tool == "curl":
            self.errorWrite(f"Warning: Failed to open the file {target}: No such file or directory\n"
                            "curl: (23) Failure writing output to destination\n")
            self.exit(23)
        else:
            self.errorWrite(f"{tool}: can't open '{target}': No such file or directory\n")
            self.exit(1)

    def _simulate(self, plan: dc.SimPlan, now: str) -> bool:
        content = self._cdp_binder.content
        data = content.placeholders.get(plan.kind) if content is not None else None
        if data is None:
            return False
        host = plan.url.host
        ip = host if dc.is_ip_literal(host) else dc.fake_resolve(host)
        self.cdp_lure_check(host, plan.tool)
        if plan.to_stdout:
            _, err = dc.net_simulate_output(plan, len(data), None, now, ip)
            if err:
                self.errorWrite(err)
            code = 0
            if plan.tool == "curl" and plan.kind in dc.BINARY_KINDS and self._stdout_is_terminal():
                self.errorWrite(dc.BINARY_STDOUT_WARNING)
                code = 23
            else:
                self.writeBytes(data)
            self.cdp_emit(dc.EV_DOWNLOAD_SIMULATED, tool=plan.tool, url=plan.url.url, host=host, path=None,
                          size=len(data))
            self.exit(code)
            return True
        path = self.cdp_resolve(plan.target)
        saved = plan.target
        if plan.tool == "wget" and "/" not in plan.target:
            base, n = path, 1
            while self.fs.exists(path) and n < 10:
                path, n = f"{base}.{n}", n + 1
            saved = posixpath.basename(path)
        if not self.fs.isdir(posixpath.dirname(path) or "/") or self.fs.isdir(path):
            self._write_error(plan.tool, plan.target)
            return True
        try:
            ok = write_virtual_file(self.fs, path, data, self.user.get("uid", 0), self.user.get("gid", 0), 0o644)
        except (cfs.PermissionDenied, cfs.FileNotFound, OSError):
            ok = False
        if not ok:
            self._write_error(plan.tool, plan.target)
            return True
        out, err = dc.net_simulate_output(plan, len(data), saved, now, ip)
        if out:
            self.write(out)
        if err:
            self.errorWrite(err)
        self.cdp_state().add_simulated(path, plan.kind, plan.url.url)
        self.cdp_emit(dc.EV_DOWNLOAD_SIMULATED, tool=plan.tool, url=plan.url.url, host=host, path=path, size=len(data))
        self.exit(0)
        return True


class ExecSimCommand(CdpCommand):
    """M-EXEC-SIMULATE: executing a simulated download under Profile B is a silent success; nothing is interpreted."""
    _cdp_path: Optional[str] = None

    def start(self) -> None:
        _kind, url = self.cdp_state().simulated.get(self._cdp_path, (None, None))
        self.cdp_observe("exec_sim")
        self.cdp_emit(dc.EV_EXEC_SIMULATED, path=self._cdp_path, source_url=url)
        self.exit(0)


class PkgSimCommand(CdpCommand):
    """M-PKG-SIMULATE: package installs appear to succeed; anything else goes to the stock class."""

    def start(self) -> None:
        names = dc.pkg_names(self.args)
        if names is None:
            return self.cdp_fallback()
        manager = self._cdp_decision.tool
        text = dc.pkg_transcript(manager, names)
        self.cdp_observe(f"pkg:{manager}")
        if manager.startswith("pip") and not names:
            self.errorWrite(text)
            self.exit(1)
            return
        self.write(text)
        self.cdp_emit(dc.EV_PKG_SIMULATED, manager=manager, packages=names)
        self.exit(0)


class TemplateCommand(CdpCommand):
    """M-TEMPLATES-CTX (Profile G) and the breadcrumb templates (Profile E); unknown patterns go to stock."""

    def start(self) -> None:
        which, name = self._cdp_decision.mode, self._cdp_decision.tool
        content = self._cdp_binder.content
        if content is None:
            return self.cdp_fallback()
        sel = dc.select_template(which, name, self.args, exact=content.template_exact, services=content.services)
        if sel is None:
            return self.cdp_fallback()
        tid, service = sel
        text = dc.TEMPLATE_BUILTIN.get(tid, content.templates.get(tid))
        if text is None:
            return self.cdp_fallback()
        out = dc.render_template(text, template_values(self.protocol, self.user, service))
        if out:
            self.write(out)
        self.cdp_observe(f"template_{which.lower()}:{name}")
        self.cdp_emit(dc.EV_TEMPLATE_SERVED, template_id=tid)
        self.exit(dc.TEMPLATE_EXIT.get(tid, 0))


class FrictionCommand(CdpCommand):
    """M-FRICTION (Profile F): plausible permission errors on persistence and privilege operations."""

    def start(self) -> None:
        d = self._cdp_decision
        tool = d.tool
        if d.observe_decoy and tool in ("cp", "mv"):
            pos = [a for a in self.args if not str(a).startswith("-")]
            self.cdp_decoy_check(pos[:-1], tool)
        if tool in ("cp", "mv", "touch", "chmod"):
            return self._paths(tool)
        f = dc.friction_command(tool, self.args, self.cdp_state().rng, self.cdp_resolve)
        if f is None:
            return self.cdp_fallback()
        self.cdp_observe(f"friction:{tool}")
        self.cdp_emit(dc.EV_FRICTION, dedupe=(f.operation_class, tool), operation_class=f.operation_class, tool=tool)
        if f.interactive == "sudo":
            return self._sudo(f)
        if f.interactive == "passwd":
            if self.cdp_interactive():
                return self.cdp_prompt_flow("passwd", "New password: ", lambda: self._fail(f))
        self._fail(f)

    def _fail(self, f: dc.Friction) -> None:
        self.errorWrite(f.stderr)
        self.exit(f.exit_code)

    def _sudo(self, f: dc.Friction) -> None:
        prompt = f"[sudo] password for {self.user.get('username', 'root')}: "
        if self.cdp_interactive():
            return self.cdp_prompt_flow("sudo", prompt, lambda: self._fail(f))
        if "-S" in self.args and self.input_data:
            tries = min(dc.SUDO_TRIES, len(self.input_data.decode("utf-8", "replace").splitlines()) or 1)
            self.errorWrite((prompt + "\nSorry, try again.\n") * (tries - 1) + prompt + "\n")
            self.errorWrite(f"sudo: {tries} incorrect password attempt{'s' if tries != 1 else ''}\n")
            self.exit(1)
            return
        self.errorWrite("sudo: a terminal is required to read the password; either use the -S option to read from "
                        "standard input or configure an askpass helper\nsudo: a password is required\n")
        self.exit(1)

    def _paths(self, tool: str) -> None:
        targets = dc.friction_targets(tool, self.args, self.cdp_resolve)
        if not targets:
            return self.cdp_fallback()
        self.cdp_observe(f"friction:{tool}")
        for arg, _path, op in targets:
            self.errorWrite(dc.friction_target_message(tool, arg))
            self.cdp_emit(dc.EV_FRICTION, dedupe=(op, tool), operation_class=op, tool=tool)
        if tool in ("touch", "chmod") and self._cdp_stock is not None:
            protected = {t[0] for t in targets}
            rest = [a for a in self.args if a not in protected]
            if len([a for a in rest if not str(a).startswith("-")]) >= (1 if tool == "touch" else 2):
                self.exec_command(self.pp, self._cdp_stock, *rest)     # the unprotected targets (exit from stock)
                return
        self.exit(1)


# ---- per-call subclasses of stock classes ---------------------------------------------------------------------------

def _sh_exec_start(stock_start):
    def start(self) -> None:
        state = self.cdp_state()
        content = self._cdp_binder.content
        target = None
        if self.args and not str(self.args[0]).startswith("-"):
            path = self.cdp_resolve(self.args[0])
            if path in state.simulated:
                target = (path, state.simulated[path][1])
        if target is None and self.input_data and content is not None:
            kind = content.placeholder_kind_of(self.input_data)
            if kind is not None:
                target = (None, state.last_download_url.get(kind))
        if target is None:
            self.cdp_observe("stock")
            return stock_start(self)
        self.cdp_observe("exec_sim")
        self.cdp_emit(dc.EV_EXEC_SIMULATED, path=target[0], source_url=target[1])
        self.exit(0)
    return start


def _tee_start(stock_start):
    def start(self) -> None:
        targets = dc.friction_targets("tee", self.args, self.cdp_resolve)
        if not targets:
            self.cdp_observe("stock")
            return stock_start(self)
        self.cdp_observe("friction:tee")
        for arg, _path, op in targets:
            self.errorWrite(dc.friction_target_message("tee", arg))
            self.cdp_emit(dc.EV_FRICTION, dedupe=(op, "tee"), operation_class=op, tool="tee")
        protected = {t[0] for t in targets}
        self.args = [a for a in self.args if a not in protected]
        self.exit_code = 1
        return stock_start(self)
    return start


def _ssh_start(stock_start):
    def start(self) -> None:
        try:
            optlist, args = getopt.getopt(self.args, SSH_OPTIONS)
        except getopt.GetoptError:
            return stock_start(self)
        user, host = "root", args[0] if args else None
        for opt, val in optlist:
            if opt == "-l":
                user = val
        if host and "@" in host:
            user, host = host.split("@", 1)
        content = self._cdp_binder.content
        lure = content.lure_for(host) if (host and content is not None
                                          and "E" in self.cdp_state().overlays_applied) else None
        if lure is None:
            self.cdp_observe("stock")
            return stock_start(self)
        self.cdp_lure_check(host, "ssh")
        self.cdp_observe("lure_auth")
        user, shown = dc.printable(user, 32), dc.normalize_host(host) or lure.names[0]
        final = f"{user}@{shown}: Permission denied (publickey,password).\n"

        def finish():
            self.errorWrite(final)
            self.exit(255)
        if not self.cdp_interactive():
            return finish()
        self.cdp_prompt_flow("auth", f"{user}@{shown}'s password: ", finish)
    return start


def _scp_start(stock_start):
    def start(self) -> None:
        _opts, pos = dc.split_options(self.args, "PiocFlSJ", ())
        remote = [m for m in (REMOTE_RE.match(p) for p in pos) if m]
        if remote:
            self.cdp_decoy_check([p for p in pos if not REMOTE_RE.match(p)], "scp")
        if not remote or "E" not in self.cdp_state().overlays_applied:
            self.cdp_observe("stock")
            return stock_start(self)
        m = remote[-1]
        user, host = dc.printable(m.group(1) or self.user.get("username", "root"), 32), m.group(2).strip("[]")
        self.cdp_lure_check(host, "scp")
        self.cdp_observe("lure_auth")
        shown = dc.normalize_host(host) or dc.printable(host, 253)
        final = f"{user}@{shown}: Permission denied (publickey,password).\r\nlost connection\n"

        def finish():
            self.errorWrite(final)
            self.exit(1)
        if not self.cdp_interactive():
            return finish()
        self.cdp_prompt_flow("auth", f"{user}@{shown}'s password: ", finish)
    return start


def _observer_start(stock_start, decision: dc.Decision):
    def start(self) -> None:
        pos = [str(a) for a in self.args if not str(a).startswith("-")]
        if decision.observe_lure and decision.tool == "ping" and pos:
            self.cdp_lure_check(pos[-1], "ping")
        if decision.observe_decoy and decision.tool in ("cp", "mv") and len(pos) >= 2:
            self.cdp_decoy_check(pos[:-1], decision.tool)
        return stock_start(self)
    return start


def make_delayed(cls, binder: "Binder", sid: Optional[str]):
    """M-DELAY: a subclass of ``cls`` whose start runs after a bounded, jittered delay (D-234). Input arriving during
    the delay is handled as stock Cowrie handles input to a running command, so the command behaves as on a slow host
    and no typed line is lost (D-242, OT-09 run 1):

    - a command that does not read typed input (``cls.lineReceived`` is ``HoneyPotCommand.lineReceived``) passes each
      line straight to that method, which queues it on the shell: logged at once, run after the command exits;
    - a command that reads typed input gets the held lines after it starts; lines it leaves unread because it has
      already exited go to the next reader on the cmdstack, as ``HoneyPotBaseProtocol.lineReceived`` routes them;
    - EOF is held for the command; CTRL-C during the delay cancels it (the command never runs)."""

    def start(self) -> None:
        self._cdp_started, self._cdp_eof, self._cdp_lines = False, False, []
        state = binder.state_for(sid)
        step = state.take_delay()
        if step.delay_ms > 0:
            binder.emit(self.protocol, sid, dc.EV_DELAY_APPLIED, None, delay_ms=step.delay_ms,
                        budget_left_ms=step.budget_left_ms, budget_exhausted=step.exhausted)
            self.callLater(step.delay_ms / 1000.0, self._cdp_run)
            return
        binder.emit(self.protocol, sid, dc.EV_DELAY_APPLIED, ("exhausted",), delay_ms=0, budget_left_ms=0,
                    budget_exhausted=True)
        self._cdp_run()

    def _cdp_run(self) -> None:
        if self._cdp_started or self.exited:
            return
        self._cdp_started = True
        cls.start(self)
        held, self._cdp_lines = self._cdp_lines, []
        for line in held:
            proto = self.protocol
            if not proto or not proto.cmdstack:
                break                                            # the session is gone
            proto.cmdstack[-1].lineReceived(line)                # this command if still reading, else the next reader
        if self._cdp_eof and not self.exited and self.protocol and self.protocol.cmdstack \
                and self.protocol.cmdstack[-1] is self:
            cls.eofReceived(self)

    def lineReceived(self, line: str) -> None:
        if not getattr(self, "_cdp_started", True):
            if cls.lineReceived is HoneyPotCommand.lineReceived:
                HoneyPotCommand.lineReceived(self, line)         # not a reader: queue on the shell now, as stock
            else:
                self._cdp_lines.append(line)
            return
        cls.lineReceived(self, line)

    def eofReceived(self) -> None:
        if not getattr(self, "_cdp_started", True):
            self._cdp_eof = True
            return
        cls.eofReceived(self)

    def handle_CTRL_C(self) -> None:
        if not getattr(self, "_cdp_started", True):
            self._cdp_started = True
            HoneyPotCommand.handle_CTRL_C(self)
            return
        cls.handle_CTRL_C(self)

    return type(f"{cls.__name__}_cdp_delayed", (cls,), {
        "start": start, "_cdp_run": _cdp_run, "lineReceived": lineReceived, "eofReceived": eofReceived,
        "handle_CTRL_C": handle_CTRL_C})


# ---- the binder ------------------------------------------------------------------------------------------------

class Binder:
    """Maps each command resolution of a session to the class that answers it (see the module docstring)."""

    def __init__(self, registry: "core.Registry", content: Optional[dc.Content], *,
                 extension_version: str = core.EXTENSION_VERSION,
                 transport_finder: Optional[Callable[[str], object]] = None):
        self.registry = registry
        self.content = content
        self.ev = extension_version
        self.transport_finder = transport_finder
        self._protos: "weakref.WeakValueDictionary[str, object]" = weakref.WeakValueDictionary()
        self.errors = 0
        self._net_classes = {}
        for tool in dc.EGRESS_TOOLS:
            for mode in ("offline", "simulate"):
                self._net_classes[(tool, mode)] = type(f"Command_cdp_{tool}_{mode}", (NetCommand,), {
                    "_cdp_tool": tool, "_cdp_net_mode": mode, "__module__": __name__})

    # -- state, telemetry, consistency ---------------------------------------------------------------------------
    def state_for(self, sid: Optional[str]) -> dc.DeceptionState:
        state = self.registry.state_of(sid)
        return state if state is not None else dc.DeceptionState(seed=0)    # transient (no session entry)

    def _events_for(self, proto, sid):
        events = getattr(proto, "events", None) if proto is not None else None
        if events is None and sid is not None:
            transport = self.registry.transport_of(sid)
            if transport is None and self.transport_finder is not None:
                transport = self.transport_finder(sid)
            events = getattr(transport, "events", None)
        return events

    def emit(self, proto, sid: Optional[str], eventid: str, dedupe=None, **fields) -> None:
        """One ``cdp.deception.*`` event through the session's EventLog; capped and never raising."""
        try:
            state = self.state_for(sid)
            if not state.gate.allow(eventid, dedupe):
                return
            entry = self.registry.entry(sid)
            f = dc.event_fields(eventid, profile=self.registry.profile_of(sid),
                                decision_id=entry.decision_id if entry else None, extension_version=self.ev, **fields)
            events = self._events_for(proto, sid)
            if events is None:
                state.queue_event(eventid, f)
                return
            events.dispatch(eventid, EVENT_FORMAT, **f)
        except Exception:  # noqa: BLE001 - telemetry never breaks a command
            self.errors += 1

    def observe_consistency(self, proto, sid: Optional[str], cmd: str, response_class: str) -> None:
        state = self.registry.state_of(sid)
        if state is None or state.last_line_digest is None:
            return
        hit = state.tracker.observe(state.last_line_digest, dc.command_name(cmd) or "other",
                                    self.registry.profile_of(sid), response_class)
        if hit is not None:
            self.emit(proto, sid, dc.EV_INCONSISTENCY, None, command_class=hit[0], previous_profile=hit[1])

    # -- overlays (D, E) and the per-session preparation ----------------------------------------------------------
    def _decoy_reader(self, sid: str, spec: dc.FileSpec):
        def read() -> bytes:
            try:
                proto = self._protos.get(sid)
                stack = getattr(proto, "cmdstack", None) or []
                op = dc.decoy_operation(_command_word(stack[-1])) if stack else "read"
                self.emit(proto, sid, dc.EV_DECOY_ACCESS, (spec.file_id, op), decoy_id=spec.file_id, path=spec.path,
                          operation=op)
            except Exception:  # noqa: BLE001 - the read itself always succeeds
                self.errors += 1
            return spec.data
        return read

    def _append_reader(self, fs, sid: str, spec: dc.FileSpec):
        fsref = weakref.ref(fs)

        def read() -> bytes:
            f = fsref()
            if f is None:
                return b""
            own = f.generated_files.pop(spec.path, None)
            try:
                data = f.file_contents(spec.path)
            finally:
                if own is not None:
                    f.generated_files[spec.path] = own
            state = self.registry.state_of(sid)
            if state is not None:
                if "E" in state.overlays_applied:
                    return data + spec.data
                state.watched_reads.add(spec.path)
            return data
        return read

    def _prepare(self, proto, sid: str, state: dc.DeceptionState) -> None:
        fs = getattr(proto, "fs", None)
        if fs is None:
            return
        if not state.prepared:
            state.prepared = True
            for spec in (self.content.breadcrumbs if self.content is not None else ()):
                if spec.append and spec.path not in fs.generated_files and fs.isfile(spec.path):
                    fs.generated_files[spec.path] = self._append_reader(fs, sid, spec)
        for which in sorted(state.overlay_pending):
            self.apply_overlay(proto, sid, state, which)
        if state.pending_events and getattr(proto, "events", None) is not None:
            pending, state.pending_events = list(state.pending_events), []
            for eventid, fields in pending:
                proto.events.dispatch(eventid, EVENT_FORMAT, **fields)

    def apply_overlay(self, proto, sid: str, state: dc.DeceptionState, which: str) -> None:
        """Add the D or E files to the session's virtual filesystem once. Never overwrites (monotone, D-219)."""
        fs = getattr(proto, "fs", None)
        if fs is None or self.content is None:
            return
        specs = self.content.decoys if which == "D" else self.content.breadcrumbs
        now = time.time()
        for spec in specs:
            try:
                if spec.append:
                    node = fs.getfile(spec.path)
                    if node is not None and node[cfs.A_TYPE] == cfs.T_FILE:
                        node[cfs.A_SIZE] = int(node[cfs.A_SIZE] or 0) + len(spec.data)
                        if spec.path in state.watched_reads:
                            self.emit(proto, sid, dc.EV_INCONSISTENCY, None, command_class=posixpath.basename(spec.path),
                                      previous_profile=self.registry.previous_profile_of(sid) or dc.STOCK_PROFILE)
                    continue
                if fs.lexists(spec.path):
                    continue
                ctime = now - spec.age_days * 86400 - 1800
                ensure_dirs(fs, posixpath.dirname(spec.path), spec.uid, spec.gid, ctime - 3600)
                if write_virtual_file(fs, spec.path, spec.data, spec.uid, spec.gid, spec.mode, ctime) and which == "D":
                    fs.generated_files[spec.path] = self._decoy_reader(sid, spec)
            except Exception:  # noqa: BLE001 - one file failing never stops the others
                self.errors += 1
        state.overlays_applied.add(which)
        state.overlay_pending.discard(which)

    def on_applied(self, sid: str, result: "core.ApplyResult", payload: dict) -> None:
        """Called by the control endpoint after a successful apply: overlays now if possible, plus profile_applied."""
        state = self.registry.state_of(sid)
        if state is None:
            return
        proto = self._protos.get(sid)
        if proto is not None and getattr(proto, "fs", None) is not None:
            for which in sorted(state.overlay_pending):
                self.apply_overlay(proto, sid, state, which)
        self.emit(proto, sid, dc.EV_PROFILE_APPLIED, None, previous_profile=result.previous_profile,
                  action_id=payload.get("action_id"))

    # -- resolution ----------------------------------------------------------------------------------------------
    def _simulated_target(self, proto, cmd: str, cwd: str, state: dc.DeceptionState) -> Optional[str]:
        if "/" not in cmd or not state.simulated:
            return None
        fs = proto.fs
        path = fs.resolve_path(cmd, cwd)
        if path not in state.simulated:
            return None
        avatar = getattr(proto, "user", None)
        uid, gid = int(getattr(avatar, "uid", 0) or 0), int(getattr(avatar, "gid", 0) or 0)
        return path if fs.is_executable(path, uid, gid) else None

    def _sub(self, base, name: str, attrs: dict):
        attrs = dict(attrs, __module__=__name__)
        return type(name, base if isinstance(base, tuple) else (base,), attrs)

    def bind(self, proto, sid: Optional[str], cmd: str, paths, cwd: str, resolved):
        state = self.state_for(sid)
        profile = self.registry.profile_of(sid)
        if sid is not None and self.registry.state_of(sid) is not None:
            self._protos[sid] = proto
            self._prepare(proto, sid, state)
        module = getattr(resolved, "__module__", None) if resolved is not None else None
        sim_path = self._simulated_target(proto, cmd, cwd, state)
        d = dc.decide(profile, cmd, module, simulated_exec=sim_path is not None,
                      has_breadcrumbs="E" in state.overlays_applied, has_decoys="D" in state.overlays_applied,
                      extra_g_commands=self.content.template_exact if self.content is not None else ())
        attrs = {"_cdp_binder": self, "_cdp_sid": sid, "_cdp_stock": resolved, "_cdp_cmd": cmd, "_cdp_decision": d}
        if d.kind in ("deny", "net", "exec_sim", "stock"):
            self.observe_consistency(proto, sid, cmd, d.response_class)
        if d.kind == "deny":
            self.emit(proto, sid, dc.EV_NET_BLOCKED, (d.tool, state.last_line_digest), tool=d.tool, mode="deny",
                      host=None)
            return None
        if d.kind == "net":
            cls = self._sub(self._net_classes[(d.tool, d.mode)], f"Command_cdp_{d.tool}", attrs)
        elif d.kind == "exec_sim":
            cls = self._sub(ExecSimCommand, "Command_cdp_exec", dict(attrs, _cdp_path=sim_path))
        elif d.kind == "pkg":
            cls = self._sub(PkgSimCommand, f"Command_cdp_{d.tool}", attrs)
        elif d.kind == "template":
            cls = self._sub(TemplateCommand, f"Command_cdp_{d.tool}", attrs)
        elif d.kind == "friction":
            if d.tool == "tee" and resolved is not None:
                cls = self._sub((CdpMixin, resolved), "Command_cdp_tee", dict(attrs, start=_tee_start(resolved.start)))
            else:
                cls = self._sub(FrictionCommand, f"Command_cdp_{d.tool}", attrs)
        elif d.kind == "sh_exec" and resolved is not None:
            cls = self._sub((CdpMixin, resolved), "Command_cdp_sh", dict(attrs, start=_sh_exec_start(resolved.start)))
        elif d.kind == "observe" and resolved is not None:
            if d.tool == "ssh":
                start = _ssh_start(resolved.start)
            elif d.tool == "scp":
                start = _scp_start(resolved.start)
            else:
                start = _observer_start(resolved.start, d)
            cls = self._sub((CdpMixin, resolved), f"Command_cdp_{d.tool}", dict(attrs, start=start))
        else:
            if d.kind == "stock" and resolved is not None and d.response_class == "exec_stock":
                self.emit(proto, sid, dc.EV_INCONSISTENCY, ("exec_simulated_file", profile),
                          command_class="exec_simulated_file", previous_profile="PROFILE_B")
            cls = resolved
        if cls is not None and d.delay:
            cls = make_delayed(cls, self, sid)
        return cls

    def redirect_refusal(self, pp, target) -> Optional[str]:
        """Profile F: refuse a shell redirection into a persistence path (D-235); None lets Cowrie proceed."""
        proto = pp.protocol
        try:
            sid = getattr(proto.getProtoTransport(), "transportId", None)
        except Exception:  # noqa: BLE001
            return None
        if self.registry.profile_of(sid) != "PROFILE_F":
            return None
        path = proto.fs.resolve_path(str(target), pp.cwd)
        op = dc.friction_path_class(path)
        if op is None:
            return None
        self.emit(proto, sid, dc.EV_FRICTION, (op, "redirect"), operation_class=op, tool="redirect")
        return dc.friction_target_message("redirect", path, getattr(pp, "error_prefix", "-bash: "))
