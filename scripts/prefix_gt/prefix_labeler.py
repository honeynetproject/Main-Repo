"""Evidence-based prefix labeller (annotation guideline v1.1 §4-§8).

Given the commands of one SSH session, this assigns, for each prefix (commands 1..k), the seven-class multi-label
set that the guideline's mappings SUPPORT using only commands 1..k. It is the deterministic, reproducible encoding
of the §6 mapping table and the §7 neutral list, reusing the documented behaviour detectors in `gt.py`
(`ssh_form`, `crontab_use`, `download_use`, `SCP_SINK`, `EXECUTION_INDICATOR`) and `gt.statements`, which also
decodes Base64 payloads so a decoded command is judged on its decoded content (§3.6).

Guarantees (guideline v1.1, D-079/D-080):
  * No lookahead: prefix k is judged only from commands 1..k; a later command never changes an earlier prefix.
  * No full-session labels: labels come only from the evidence in 1..k, never from the session's dataset label.
  * Multi-label; one command may support several labels; strongest evidence per label wins.
  * Insufficient evidence stays empty (INSUFFICIENT_EVIDENCE); absence of a label is never read as Harmless.
  * `confirmed` vs `suspicious` is dataset-convention strength, not verification.
  * PER-01 (cron listing only) stays Persistence `suspicious` and flags `mandatory_review`; it never fabricates a
    confirmed label and (D-079) does not override a separate confirmed label in the final status.
  * Contested mappings EXE-07 / HAR-01 / PER-01 / PER-03 are recorded so a trainer can mask or down-weight them.

This module imports only `gt` (no torch, no ai_core.classifier), so it stays inside the annotation-tooling guard.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from scripts.prefix_gt import gt

LABELS = gt.LABELS
W = gt._word                                            # word-ish boundary used by the gt detectors

# contested mappings (guideline §12 sensitivity list): a label resting only on one of these is flagged
SENSITIVITY_MAPPINGS = ("EXE-07", "HAR-01", "PER-01", "PER-03")
CRON_LISTING_MAPPING = "PER-01"

# ---- literal statement matchers (one regex per §6 / §7 behaviour it decides) ----------------------------------
_RX = {
    "proc_cpuinfo": re.compile(r"/proc/cpuinfo"),
    "proc_mounts": re.compile(r"/proc/mounts"),
    "proc_version": re.compile(r"/proc/version"),
    "uname": re.compile(W("uname")),
    "lscpu": re.compile(W("lscpu")),
    "free": re.compile(W("free")),
    "nproc": re.compile(W("nproc")),
    "whoami": re.compile(W("whoami")),
    "w": re.compile(r"(?<![\w/.-])w(?![\w-])"),
    "ifconfig": re.compile(W("ifconfig")),
    "netstat": re.compile(W("netstat")),
    "ss": re.compile(W("ss")),
    "ps": re.compile(W("ps")),
    "top": re.compile(W("top")),
    "ls": re.compile(W("ls")),
    "which": re.compile(W("which")),
    # DIS-15 (suspicious host/user enumeration) — `id` the command, not an id= assignment or query param
    "id": re.compile(r"(?<![\w/.=-])id(?![\w=-])"),
    "pwd": re.compile(W("pwd")),
    "hostname": re.compile(W("hostname")),
    "uptime": re.compile(W("uptime")),
    "df": re.compile(W("df")),
    "lspci": re.compile(W("lspci")),
    "getconf": re.compile(W("getconf")),
    "dmidecode": re.compile(W("dmidecode")),
    "os_release": re.compile(r"/etc/os-release|/etc/issue"),
    "etc_passwd_read": re.compile(r"/etc/passwd"),
    "env": re.compile(r"(?<![\w/.-])env(?![\w-])|printenv"),
    # Persistence literals (non-ssh, non-cron)
    "chpasswd": re.compile(W("chpasswd")),
    "passwd": re.compile(W("passwd")),
    # embedded-device password changes (router/IoT), mapped to Persistence as PER-05 by the annotators
    "device_passwd": re.compile(r"\bflash\s+set\s+\S*passw|\bnvram\s+set\s+\S*passw|\bsetuserpasswd\b|\bsys\s+password\b", re.I),
    "useradd": re.compile(W(r"(?:useradd|adduser|usermod)")),
    "rc_local": re.compile(r"/etc/rc\.local|/etc/rc\.d/rc\.local"),
    "startup": re.compile(r"/etc/init\.d|systemctl\s+enable|/etc/ld\.so\.preload|/etc/systemd/"),
    "startup_write": re.compile(r"(?:>>?|\btee\b)\s*\S*(?:\.bashrc|\.profile)\b|echo[^|;]*>>?\s*\S*(?:\.bashrc|\.profile)\b"),
    # Execution literals
    "nohup": re.compile(W("nohup")),
    "chmod": re.compile(W("chmod")),
    "dotslash": re.compile(r"(?:^|[\s(;])\./\S"),
    "inline_interp": re.compile(r"\bperl\s+-e\b|\bpython[0-9.]*\s+-c\b|\b(?:sh|bash)\s+-c\b"),
    "interp_script": re.compile(r"\b(?:sh|bash|ash|dash|zsh)\s+(?!-)[A-Za-z0-9_./-]+|\bperl\s+(?!-)[A-Za-z0-9_./-]+|"
                                r"\bpython[0-9.]*\s+(?!-)[A-Za-z0-9_./-]+"),
    "b64_decode": re.compile(r"\bbase64\b[^|]*(?:--decode|-d)\b|\bbase64\s+--decode\b"),
    "pipe_perl": re.compile(r"\|\s*perl\b"),
    # a cryptominer being RUN: a known miner binary name, a stratum/pool/donate flag, or a pool argument
    # (-o host:port) together with a mining flag. A download whose FILE is named like a miner is not matched.
    "miner": re.compile(r"\bxmrig\b|\bminerd\b|\bcpuminer\b|stratum\+tcp|--donate-level|moneroocean|"
                        r"-o\s+\S+:\d{2,5}\b(?=[^|;]*(?:-B\b|--safe\b|--nicehash\b|--cpu|--donate|-t\s*\d|stratum))"),
    # Defense Evasion literals
    "chattr": re.compile(W("chattr")),
    "dev_shm": re.compile(r"/dev/shm"),
    "history_off": re.compile(r"\bhistory\s+-c\b|\bunset\s+HIST|\bexport\s+HIST|HISTFILE=|HISTSIZE=0\b|\bset\s+\+o\s+history\b|"
                              r"\bunset\s+(?:HISTFILE|HISTSAVE|HISTLOG|SAVEFILE|WATCH)\b"),
    "log_wipe": re.compile(r"/var/log/|\bwtmp\b|\butmp\b|\blastlog\b|\bbash_history\b"),
    "kill_tool": re.compile(r"\b(?:kill|pkill|killall)\b\s+\S"),
    "firewall_off": re.compile(r"iptables\s+-F|\bufw\s+disable\b|\bsetenforce\s+0\b|SuSEfirewall\S*\s+stop|"
                               r"service\s+\S+\s+stop|systemctl\s+stop\b"),
    # Impact literals
    "reboot": re.compile(r"\b(?:reboot|shutdown|halt|poweroff)\b"),
    # system-wide destruction only: rm -rf of / or a TOP-LEVEL system dir (the dir is the last path component,
    # so /var/tmp/x does NOT match), mkfs/dd on a block device, a fork bomb, or kill -9 -1.
    "destructive": re.compile(r"\brm\s+(?:-[A-Za-z]*\s+)*-?[A-Za-z]*r[A-Za-z]*f?\s+(?:--no-preserve-root\s+)?"
                              r"/(?:bin|boot|etc|lib|lib64|root|sbin|sys|usr|var|proc|dev|home)?(?=[\s*]|$)|"
                              r"\bmkfs\b|\bdd\s+if=\S+\s+of=/dev/[sh]d|\bshred\b\s+/dev/|:\(\)\s*\{\s*:\s*\|\s*:|"
                              r"\bkill\s+-9\s+-1\b"),
    # Other literals
    "dev_net": re.compile(r"/dev/(?:udp|tcp)/"),
    "netcat": re.compile(W(r"(?:nc|ncat|telnet)")),
    "path_set": re.compile(r"\bexport\s+PATH\s*=|\bPATH\s*=\s*['\"]?\."),
    "routeros": re.compile(r"/system\s+scheduler\s+add\b.*on-event\s*=.*\btool\s+fetch\b"),
    # Harmless literals
    "prompt_echo": re.compile(r"(?i)(?:enter|retype)\s+new\s+.*password|password\s+updated|new\s+unix\s+password"),
    # credential store read (NO label, §7)
    "etc_shadow": re.compile(r"/etc/shadow|/etc/gshadow"),
}

# bare shell-escape probes (typed alone → neutral, §7)
_SHELL_ESCAPE = {"enable", "system", "shell", "sh", "bash", "linuxshell", "ash", "dash"}
# busybox presence probe: `/bin/busybox WORD` or bare `busybox` (file-handling part is DEF-03, matched separately)
_BUSYBOX_PROBE = re.compile(r"\bbusybox\b")
_BUSYBOX_ELF = re.compile(r"\bcat\s+\.s\b|\bcp\s+/bin/echo\b|\bdd\s+bs=\d+\s+count=1\s+if=|while\s+read\s+i\b")
_URL_ONLY = re.compile(r"^(?:https?|ftp)://\S+$")
# pasted non-shell content: the whole (bared) statement starts with an HTML/XML tag. Anchored at the start so a
# shell command that merely contains '<...>' is not misread, and so the sanitized '<<BLOB ...>>' placeholder
# (two leading '<') never matches. Real training commands contain actual Base64, not that placeholder.
_HTML = re.compile(r"^</?[A-Za-z!][A-Za-z0-9]*(?:\s[^>]*)?>")
_PATH_VERB = re.compile(r"^(?:\./|\.\./|~/|/)[^\s]")
_SSH_URL = re.compile(r"://\S*(?:\.ssh\b|authorized_keys)")   # .ssh only inside a URL (no persistence)


def _bare(stmt: str) -> str:
    return gt._ENV_PREFIX.sub("", stmt.strip()).strip()


@lru_cache(maxsize=200_000)
def _classify_command_cached(command: str) -> Tuple[Tuple[str, Tuple[Tuple[str, str], ...]], ...]:
    """Cached core: the same command repeats across thousands of campaign sessions, so decode+match once."""
    m = classify_statements(gt.statements(command))
    return tuple((label, tuple(sorted(mids.items()))) for label, mids in m.items())


def classify_command(command: str) -> Dict[str, Dict[str, str]]:
    """Labels supported by ONE command, judged with the Base64 payload it decodes to (`gt.statements`).
    Use this on real session commands (training data), whose raw text contains the actual Base64."""
    return {label: dict(mids) for label, mids in _classify_command_cached(command)}


def classify_statements(stmts: Sequence[str]) -> Dict[str, Dict[str, str]]:
    """Labels supported by one command given its statements = [raw] + decoded-payload statements. Separated so a
    sanitized work item (whose raw text carries a `<<BLOB>>` placeholder) can be judged by injecting the decoded
    payload text from the payload table. Returns {label: {mapping_id: strength}}."""
    out: Dict[str, Dict[str, str]] = {}

    def add(label, strength, mid):
        out.setdefault(label, {})
        # strongest strength per (label, mapping) wins
        if out[label].get(mid) != "confirmed":
            out[label][mid] = strength

    # --- RouterOS scheduler (DIS-14): Discovery + Execution confirmed, never Persistence ---
    if any(_RX["routeros"].search(s) for s in stmts):
        add("Discovery", "confirmed", "DIS-14")
        add("Execution", "confirmed", "DIS-14")

    # --- SSH key store (PER-02 / PER-03 / DIS-15 inspection) ---
    forms = {gt.ssh_form(s) for s in stmts if not _SSH_URL.search(s)}
    forms.discard(None)
    sf = gt.strongest_ssh_form(forms)
    if sf in ("key_write", "delete"):
        add("Persistence", "confirmed", "PER-02")
    elif sf == "prepare":
        add("Persistence", "suspicious", "PER-03")
    elif sf == "inspect":
        add("Discovery", "suspicious", "DIS-15")

    # --- cron (PER-01 listing only / PER-09 edit) ---
    cu = gt.crontab_use(stmts)
    if cu == "edits_or_other":
        add("Persistence", "confirmed", "PER-09")
    elif cu == "listing_only":
        add("Persistence", "suspicious", "PER-01")

    # --- downloads: curl -> EXE-07 suspicious; wget/tftp/ftpget -> NO label (§7) ---
    cl = gt.download_use(stmts, "curl")
    if cl is not None and not cl["piped_to_shell"]:
        add("Execution", "suspicious", "EXE-07")

    # --- scp sink (HAR-01) ---
    if any(gt.SCP_SINK.search(s) for s in stmts):
        add("Harmless", "suspicious", "HAR-01")

    for s in stmts:
        b = _bare(s)
        low = s

        # §7 neutral overrides (produce no label on their own)
        verb = (b.split() or [""])[0]
        bare_escape = b in _SHELL_ESCAPE or (verb.rsplit("/", 1)[-1] in _SHELL_ESCAPE and " " not in b)
        busybox_probe = bool(_BUSYBOX_PROBE.search(s)) and not _BUSYBOX_ELF.search(s) and "busybox sh" not in s

        # Discovery confirmed literals
        if _RX["uname"].search(s): add("Discovery", "confirmed", "DIS-01")
        if _RX["lscpu"].search(s): add("Discovery", "confirmed", "DIS-02")
        if _RX["proc_cpuinfo"].search(s): add("Discovery", "confirmed", "DIS-03")
        if _RX["free"].search(s): add("Discovery", "confirmed", "DIS-04")
        if _RX["nproc"].search(s): add("Discovery", "confirmed", "DIS-05")
        if _RX["whoami"].search(s): add("Discovery", "confirmed", "DIS-06")
        if _RX["w"].search(b) and b == "w": add("Discovery", "confirmed", "DIS-07")
        if _RX["ifconfig"].search(s) or _RX["netstat"].search(s): add("Discovery", "confirmed", "DIS-08")
        if _RX["ps"].search(s): add("Discovery", "confirmed", "DIS-09")
        if _RX["top"].search(s): add("Discovery", "confirmed", "DIS-10")
        if _RX["ls"].search(s): add("Discovery", "confirmed", "DIS-11")
        if _RX["proc_mounts"].search(s): add("Discovery", "confirmed", "DIS-12")
        if _RX["which"].search(s): add("Discovery", "confirmed", "DIS-13")
        # Discovery suspicious (DIS-15)
        if any(_RX[k].search(s) for k in ("id", "pwd", "hostname", "uptime", "df", "lspci", "getconf", "dmidecode",
                                          "os_release", "proc_version", "env")) and not _RX["etc_shadow"].search(s):
            add("Discovery", "suspicious", "DIS-15")
        if _RX["etc_passwd_read"].search(s):             # reading /etc/passwd is DIS-15 (enumeration)
            add("Discovery", "suspicious", "DIS-15")

        # Persistence literals
        if _RX["chpasswd"].search(s): add("Persistence", "confirmed", "PER-04")
        if (_RX["passwd"].search(s) and "chpasswd" not in s) or _RX["device_passwd"].search(s):
            add("Persistence", "confirmed", "PER-05")
        if _RX["useradd"].search(s):
            add("Persistence", "suspicious", "PER-06"); add("Execution", "suspicious", "PER-06")
        if _RX["rc_local"].search(s): add("Persistence", "confirmed", "PER-07")
        if _RX["startup"].search(s) or _RX["startup_write"].search(s): add("Persistence", "suspicious", "PER-08")

        # Execution literals (unless a bare shell-escape / busybox probe)
        if not bare_escape and not busybox_probe:
            if _RX["nohup"].search(s): add("Execution", "confirmed", "EXE-01")
            # EXE-02: runs a local file — ./name, or a file invoked directly by path (~/x, /tmp/x, /dev/shm/x),
            # but not the busybox binary (probe, §7)
            if _RX["dotslash"].search(s) or (_PATH_VERB.match(verb) and not verb.startswith("/bin/busybox")
                                             and verb not in ("/", "//")):
                add("Execution", "confirmed", "EXE-02")
            if _RX["chmod"].search(s): add("Execution", "confirmed", "EXE-03")
            if _RX["b64_decode"].search(s) and (gt._PIPE_TO_SHELL.search(s) or _RX["pipe_perl"].search(s)):
                add("Execution", "confirmed", "EXE-04")
            if _RX["inline_interp"].search(s): add("Execution", "confirmed", "EXE-05")
            if _RX["interp_script"].search(s): add("Execution", "confirmed", "EXE-06")
            # EXE-08: other text/download piped into sh/bash, not the base64 EXE-04 form
            if (gt._PIPE_TO_SHELL.search(s) or _RX["pipe_perl"].search(s)) and not _RX["b64_decode"].search(s):
                add("Execution", "suspicious", "EXE-08")
        if _RX["miner"].search(s):
            add("Execution", "suspicious", "EXE-09"); add("Impact", "suspicious", "IMP-03")

        # Defense Evasion
        if _RX["chattr"].search(s): add("Defense Evasion", "confirmed", "DEF-01")
        if _RX["dev_shm"].search(s): add("Defense Evasion", "confirmed", "DEF-02")
        if _BUSYBOX_ELF.search(s): add("Defense Evasion", "confirmed", "DEF-03")
        if _RX["history_off"].search(s): add("Defense Evasion", "suspicious", "DEF-04")
        if _RX["log_wipe"].search(s):
            add("Defense Evasion", "suspicious", "DEF-05"); add("Impact", "suspicious", "DEF-05")
        if _RX["kill_tool"].search(s) and not re.search(r"kill\s+-0\b", s): add("Defense Evasion", "suspicious", "DEF-06")
        if _RX["firewall_off"].search(s):
            add("Defense Evasion", "suspicious", "DEF-07"); add("Impact", "suspicious", "IMP-01")

        # Impact (reboot as a command, not a RouterOS policy keyword like policy=...,reboot,...)
        if _RX["reboot"].search(s) and "policy=" not in s and "scheduler" not in s:
            add("Impact", "suspicious", "IMP-04")
        if _RX["destructive"].search(s): add("Impact", "suspicious", "IMP-02")

        # Other
        if _RX["dev_net"].search(s) or _RX["netcat"].search(s): add("Other", "suspicious", "OTH-02")
        if _RX["path_set"].search(s): add("Other", "suspicious", "OTH-03")
        if _URL_ONLY.match(b) or _HTML.search(s):
            add("Other", "suspicious", "OTH-04"); add("Harmless", "suspicious", "HAR-03")

        # Harmless prompt/output echo
        if _RX["prompt_echo"].search(s): add("Harmless", "suspicious", "HAR-02")

    return out


def _strongest(strengths: Mapping[str, str]) -> str:
    return "confirmed" if "confirmed" in strengths.values() else "suspicious"


def _fold(per_cmd_maps: Sequence[Mapping[str, Mapping[str, str]]]) -> dict:
    per_label_maps: Dict[str, Dict[str, str]] = {}
    for m in per_cmd_maps:
        for label, mids in m.items():
            per_label_maps.setdefault(label, {})
            for mid, st in mids.items():
                if per_label_maps[label].get(mid) != "confirmed":
                    per_label_maps[label][mid] = st
    strengths = {l: _strongest(m) for l, m in per_label_maps.items()}
    labels = sorted(strengths)
    status = gt.expected_status(strengths, False)      # D-079: confirmed => LABELED, never overridden by PER-01
    per_persistence = set(per_label_maps.get("Persistence", {}))
    cron_only = "Persistence" in strengths and per_persistence == {CRON_LISTING_MAPPING}
    # contested cells: a label whose ONLY support is a sensitivity mapping
    contested = {l: sorted(m) for l, m in per_label_maps.items() if set(m) <= set(SENSITIVITY_MAPPINGS) and m}
    return {
        "labels": labels, "label_strengths": strengths,
        "mapping_ids": {l: sorted(m) for l, m in per_label_maps.items()},
        "status": status, "mandatory_review_caution": bool(cron_only),
        "contested_labels": contested,
    }


def label_prefix(commands: Sequence[str]) -> dict:
    """Label set for the prefix made of real session `commands` (commands 1..k; Base64 decoded via gt)."""
    return _fold([classify_command(c) for c in commands])


def label_prefix_statements(statements_per_command: Sequence[Sequence[str]]) -> dict:
    """Label set when each command's statements (raw + decoded payload) are supplied directly (validation path)."""
    return _fold([classify_statements(st) for st in statements_per_command])


def label_vector(labels: Sequence[str]) -> List[int]:
    return [1 if l in labels else 0 for l in LABELS]


def strength_vector(label_strengths: Mapping[str, str]) -> List[int]:
    """0 = label absent, 1 = suspicious, 2 = confirmed (model output order)."""
    rank = {"confirmed": 2, "suspicious": 1}
    return [rank.get(label_strengths.get(l), 0) for l in LABELS]
