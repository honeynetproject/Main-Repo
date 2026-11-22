"""Phase 13 v2: source scans of extension v3 and controller v2 (D-218, D-241). [IMPL]

- The extension's production modules import no network, process or HTTP-client module, and call no connect/resolve
  API (spec section 6: "no socket/urllib/http.client import in v3 modules, plus a forbidden-call scan"). The only
  listener is the control endpoint (``endpoints.serverFromString(...).listen`` in cdpcontrol_http.py).
- The pure behaviour core imports the standard library only, so the Phase 13C simulator can import it.
- The extension defines exactly one containment-like function, the guard-only ``_handle_guard_disconnect`` (D-175).
- The trial suites are the only modules allowed to name ``socket`` (they patch it to prove it is never called).
- The controller's new modules are standard library only and never import ai_core.
"""
import ast
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
EXT = ROOT / "cowrie" / "extension"
PRODUCTION = sorted(p for p in EXT.glob("*.py") if not p.name.endswith("_trial.py"))
TRIALS = sorted(EXT.glob("*_trial.py"))
FORBIDDEN_IMPORTS = {"socket", "urllib", "http", "ssl", "ftplib", "smtplib", "telnetlib", "asyncio", "subprocess",
                     "requests", "treq", "multiprocessing", "pty", "selectors", "xmlrpc", "imaplib", "poplib"}
FORBIDDEN_CALLS = {"connectTCP", "connectSSL", "connectUDP", "connectUNIX", "listenUDP", "create_connection",
                   "getaddrinfo", "gethostbyname", "urlopen", "Agent", "HostnameEndpoint", "clientFromString",
                   "lookupAddress", "popen", "system", "spawnProcess", "execv", "execve", "fork"}


def imports(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield a.name
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.module


def called_names(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            yield f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)


def test_the_expected_modules_exist():
    assert {p.name for p in PRODUCTION} == {"cdpcontrol.py", "cdpcontrol_core.py", "cdpcontrol_hook.py",
                                            "cdpcontrol_http.py", "cdpdeception_core.py", "cdpdeception_cowrie.py"}
    assert {p.name for p in TRIALS} == {"cdpcontrol_trial.py", "cdpcontrol_hook_trial.py", "cdpdeception_trial.py"}


@pytest.mark.parametrize("path", PRODUCTION, ids=lambda p: p.name)
def test_production_modules_import_no_network_or_process_module(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bad = sorted({m for m in imports(tree) if m.split(".")[0] in FORBIDDEN_IMPORTS})
    assert bad == [], (path.name, bad)
    assert not re.search(r"\bsocket\b", path.read_text(encoding="utf-8")), path.name


@pytest.mark.parametrize("path", PRODUCTION, ids=lambda p: p.name)
def test_production_modules_call_no_connect_resolve_or_exec_api(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    bad = sorted({n for n in called_names(tree) if n in FORBIDDEN_CALLS})
    assert bad == [], (path.name, bad)


def test_the_behaviour_core_and_control_core_are_standard_library_only():
    for name in ("cdpdeception_core.py", "cdpcontrol_core.py", "cdpcontrol_hook.py"):
        tree = ast.parse((EXT / name).read_text(encoding="utf-8"))
        third = sorted({m for m in imports(tree) if m.split(".")[0] not in sys.stdlib_module_names
                        and m.split(".")[0] not in ("cdpdeception_core", "cdpcontrol_core")})
        assert third == [], (name, third)


def test_only_the_guard_route_may_have_a_containment_like_name():
    forbidden = re.compile(r"block|terminat|disconnect|kill|contain|firewall", re.I)
    found = {}
    for path in PRODUCTION:
        defs = re.findall(r"^\s*def\s+([a-zA-Z_]\w*)", path.read_text(), re.M)
        hits = [d for d in defs if forbidden.search(d)]
        if hits:
            found[path.name] = hits
    assert found == {"cdpcontrol_http.py": ["_handle_guard_disconnect"]}


def test_only_trial_modules_name_socket_and_only_to_trap_it():
    for path in TRIALS:
        text = path.read_text(encoding="utf-8")
        if "socket" in text:
            assert path.name == "cdpdeception_trial.py"
            assert "raise OSError" in text and "test.patch(socket" in text


def test_controller_v2_modules_are_standard_library_only():
    tree = ast.parse((ROOT / "controller" / "policy.py").read_text(encoding="utf-8"))
    assert all(m.split(".")[0] in sys.stdlib_module_names for m in imports(tree))


def test_the_controller_imports_only_two_leaf_modules_of_ai_core_adaptive():
    """Phase 15 v2 (D-283): controller/actions_v2.py is replaced by the canonical ai_core.adaptive.actions; the
    controller may import that module and ai_core.adaptive.state (v2 state IDs), and both import the standard
    library only, so the controller loads nothing else of the agent's package."""
    used = set()
    for path in (ROOT / "controller").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("ai_core.adaptive"):
                used |= {node.module} if node.module != "ai_core.adaptive" else {f"ai_core.adaptive.{a.name}"
                                                                                for a in node.names}
            elif isinstance(node, ast.Import):
                used |= {a.name for a in node.names if a.name.startswith("ai_core.adaptive")}
    assert used == {"ai_core.adaptive.actions", "ai_core.adaptive.state"}
    assert not (ROOT / "controller" / "actions_v2.py").exists()
    for name in ("actions.py", "state.py"):
        tree = ast.parse((ROOT / "ai_core" / "adaptive" / name).read_text(encoding="utf-8"))
        assert {m.split(".")[0] for m in imports(tree)} - {"__future__"} <= set(sys.stdlib_module_names), name
