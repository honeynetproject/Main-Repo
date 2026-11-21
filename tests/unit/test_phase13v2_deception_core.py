"""Phase 13 v2: the pure behaviour core of extension v3 (cowrie/extension/cdpdeception_core.py). [IMPL]

Per module: outputs, bounds, determinism with a seed, the monotone and consistency rules, telemetry fields and caps,
and the decision matrix that guarantees no profile reaches a stock egress class (D-218). The Cowrie binding of these
functions is exercised against the real Cowrie 3.1.5 classes by cowrie/extension/cdpdeception_trial.py."""
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "cowrie" / "extension"))
import cdpdeception_core as D  # noqa: E402

EGRESS = sorted(D.EGRESS_MODULES)
NOW = "2026-11-21 12:00:00"


# ---- catalogue -----------------------------------------------------------------------------------------------------

def test_catalogue_matches_the_contract():
    assert D.PROFILES == ("SAFE_BASELINE", "PROFILE_A", "PROFILE_B", "PROFILE_C", "PROFILE_D", "PROFILE_E",
                          "PROFILE_F", "PROFILE_G")
    assert dict(D.ACTION_TO_PROFILE) == {i + 1: p for i, p in enumerate(D.PROFILES)}
    assert set(D.PROFILE_MODULES) == set(D.PROFILES)
    assert {m for mods in D.PROFILE_MODULES.values() for m in mods} == set(D.MODULES)
    assert D.PROFILE_MODULES["PROFILE_B"] == ("M-NET-SIMULATE", "M-EXEC-SIMULATE", "M-PKG-SIMULATE")
    assert dict(D.NET_MODE) == {"SAFE_BASELINE": "deny", "PROFILE_A": "offline", "PROFILE_B": "simulate",
                                "PROFILE_C": "offline", "PROFILE_D": "offline", "PROFILE_E": "offline",
                                "PROFILE_F": "offline", "PROFILE_G": "offline"}
    assert len(D.EVENT_IDS) == 11 and all(e.startswith("cdp.deception.") for e in D.EVENT_IDS)


# ---- decision matrix (D-218) -------------------------------------------------------------------------------------

@pytest.mark.parametrize("profile", D.PROFILES)
@pytest.mark.parametrize("module", EGRESS)
def test_no_profile_ever_resolves_to_a_stock_egress_class(profile, module):
    d = D.decide(profile, "anything", module)
    assert d.kind in ("deny", "net")
    assert d.kind == ("deny" if profile == "SAFE_BASELINE" else "net")
    if d.kind == "net":
        tool = module.rsplit(".", 1)[1]
        assert d.mode == ("simulate" if profile == "PROFILE_B" and tool != "nc" else "offline")


def test_unknown_profiles_fall_back_to_profile_a():
    assert D.decide("BOGUS", "wget", "cowrie.commands.wget").mode == "offline"


def test_family_commands_only_by_bare_name_or_standard_paths():
    assert D.command_name("ps") == "ps" and D.command_name("/usr/bin/ps") == "ps" and D.command_name("/bin/ps") == "ps"
    for cmd in ("./ps", "/tmp/ps", "/usr/local/x/y/ps", "PS;rm", "", None, "/root/ps"):
        assert D.command_name(cmd) is None, cmd
    assert D.decide("PROFILE_G", "./ps", "cowrie.commands.base").kind == "stock"


def test_profile_specific_decisions():
    assert D.decide("PROFILE_G", "uptime", "cowrie.commands.uptime").kind == "template"
    assert D.decide("PROFILE_A", "uptime", "cowrie.commands.uptime").kind == "stock"
    assert D.decide("PROFILE_E", "arp", None).mode == "E"
    assert D.decide("PROFILE_F", "crontab", "cowrie.commands.crontab").kind == "friction"
    assert D.decide("PROFILE_B", "apt-get", "cowrie.commands.apt").kind == "pkg"
    assert D.decide("PROFILE_B", "sh", "cowrie.commands.bash").kind == "sh_exec"
    assert D.decide("PROFILE_B", "./x", None, simulated_exec=True).kind == "exec_sim"
    d = D.decide("PROFILE_A", "./x", None, simulated_exec=True)
    assert (d.kind, d.response_class) == ("stock", "exec_stock")
    assert D.decide("PROFILE_A", "ssh", "cowrie.commands.ssh", has_breadcrumbs=True).observe_lure
    assert D.decide("PROFILE_A", "cp", "cowrie.commands.fs", has_decoys=True).observe_decoy
    assert D.decide("PROFILE_G", "kubectl", None, extra_g_commands={"kubectl": {}}).kind == "template"
    assert D.decide("PROFILE_A", "kubectl", None, extra_g_commands={"kubectl": {}}).kind == "stock"


def test_only_profile_c_delays_and_never_the_wrapper_commands():
    for profile in D.PROFILES:
        assert D.decide(profile, "ls", "cowrie.commands.ls").delay == (profile == "PROFILE_C")
    for wrapper in sorted(D.DELAY_EXEMPT_MODULES):
        assert not D.decide("PROFILE_C", "sudo", wrapper).delay
    assert D.decide("PROFILE_C", "wget", "cowrie.commands.wget").delay


# ---- network modules ---------------------------------------------------------------------------------------------

def test_offline_answers_per_tool():
    r = D.net_offline("wget", ["http://updates.example.com/x.sh"], NOW)
    assert r.exit_code == 4 and "Temporary failure in name resolution" in r.stderr and r.host == "updates.example.com"
    q = D.net_offline("wget", ["-q", "http://updates.example.com/x.sh"], NOW)
    assert (q.exit_code, q.stderr, q.host) == (4, "", "updates.example.com")       # wget -q is silent
    s = D.net_offline("curl", ["-s", "http://dl.example.org/i"], NOW)
    assert (s.exit_code, s.stderr) == (6, "")                                        # curl -s is silent
    assert D.net_offline("curl", ["-sS", "http://dl.example.org/i"], NOW).stderr.startswith("curl: (6)")
    r = D.net_offline("wget", ["-O", "/tmp/x", "203.0.113.5:8080/a"], NOW)
    assert r.exit_code == 4 and "Connecting to 203.0.113.5:8080... failed: Network is unreachable." in r.stderr
    assert D.net_offline("wget", [], NOW).exit_code == 1
    r = D.net_offline("curl", ["-fsSL", "https://dl.example.org/i"], NOW)
    assert (r.exit_code, r.stderr) == (6, "curl: (6) Could not resolve host: dl.example.org\n")
    r = D.net_offline("curl", ["http://198.51.100.9/"], NOW)
    assert r.exit_code == 7 and "port 80" in r.stderr
    assert D.net_offline("curl", [], NOW).exit_code == 2
    r = D.net_offline("nc", ["-v", "192.0.2.1", "4444"], NOW)
    assert r.exit_code == 1 and "Network is unreachable" in r.stderr and r.host == "192.0.2.1"
    assert D.net_offline("nc", ["-lvnp", "4444"], NOW) == D.NetResult("", "", 0, None)
    assert "bad address 'nowhere.example'" in D.net_offline("tftp", ["-g", "-r", "x", "nowhere.example"], NOW).stderr
    assert "(192.0.2.4)" in D.net_offline("ftpget", ["192.0.2.4", "a", "b"], NOW).stderr
    with pytest.raises(D.DeceptionError):
        D.net_offline("telnet", [], NOW)


def test_hosts_and_urls_are_normalised_and_capped():
    assert D.normalize_host("EXAMPLE.com.") == "example.com" and D.normalize_host("[2001:db8::1]") == "2001:db8::1"
    for bad in ("", "a b", "x;rm -rf", "a" * 300, None, "..", "-x.com"):
        assert D.normalize_host(bad) is None, bad
    u = D.parse_url("http://user:pw@Host.Example:8080/p/a.sh?x=1")
    assert (u.scheme, u.host, u.port, u.basename) == ("http", "host.example", 8080, "a.sh")
    assert D.parse_url("x" * 2000).url.startswith("http://") and len(D.parse_url("x" * 2000).url) <= D.URL_MAX
    assert D.parse_url("ftp://192.0.2.1/f").port == 21
    assert "\x1b" not in D.parse_url("http://h/\x1b[2J").url
    assert D.fake_resolve("h.example") == D.fake_resolve("h.example")
    assert D.fake_resolve("h.example").startswith("203.0.113.")


def test_simulated_download_plans_and_outputs():
    plan = D.net_simulate_plan("wget", ["http://203.0.113.80/bins/x86"])
    assert (plan.target, plan.kind, plan.to_stdout) == ("x86", "elf", False)
    out, err = D.net_simulate_output(plan, 1024, "x86", NOW, "203.0.113.80")
    assert out == "" and "200 OK" in err and "‘x86’ saved [1024/1024]" in err
    plan = D.net_simulate_plan("wget", ["-qO-", "http://h.example/a.sh"])
    assert plan.to_stdout and plan.quiet and plan.kind == "sh"
    assert D.net_simulate_plan("wget", ["-P", "/tmp", "http://h.example/b.py"]).target == "/tmp/b.py"
    plan = D.net_simulate_plan("curl", ["-o", "out.sh", "http://h.example/a"])
    assert (plan.target, plan.kind) == ("out.sh", "sh")
    assert "% Total" in D.net_simulate_output(plan, 58, "out.sh", NOW, "203.0.113.1")[1]
    assert D.net_simulate_plan("curl", ["-O", "http://h.example/x.tar.gz"]).kind == "tgz"
    plan = D.net_simulate_plan("tftp", ["-g", "-r", "bins/arm7", "192.0.2.5"])
    assert (plan.target, plan.url.url) == ("arm7", "tftp://192.0.2.5/bins/arm7")
    assert D.net_simulate_plan("ftpget", ["192.0.2.5", "local", "remote"]).target == "local"
    for tool, args in (("wget", []), ("curl", ["http://bad host/"]), ("nc", ["h", "1"]), ("tftp", ["-p", "-l", "x", "h"])):
        assert D.net_simulate_plan(tool, args) is None, (tool, args)


def test_placeholder_kinds():
    assert [D.placeholder_kind(n) for n in ("a.sh", "a.py", "a.pl", "a.php", "a.tar.gz", "a.zip", "a.txt", "x86")] == \
        ["sh", "py", "pl", "php", "tgz", "zip", "text", "elf"]
    assert set(D.PLACEHOLDER_KINDS) == {"sh", "py", "pl", "php", "text", "elf", "tgz", "zip"}


# ---- package installs ------------------------------------------------------------------------------------------

def test_package_names_are_allowlisted_and_never_echoed_raw():
    assert D.pkg_names(["install", "-y", "nmap", "python3-pip"]) == ["nmap", "python3-pip"]
    assert D.pkg_names(["install", "$(id)", "a;b", "ok"]) == ["ok"]
    assert D.pkg_names(["install", "-r", "requirements.txt", "flask"]) == ["flask"]
    assert D.pkg_names(["update"]) is None
    assert len(D.pkg_names(["install"] + [f"p{i}" for i in range(20)])) == D.PKG_MAX
    for manager in D.PKG_MANAGERS:
        text = D.pkg_transcript(manager, ["nmap"])
        assert "nmap" in text and text == D.pkg_transcript(manager, ["nmap"])   # deterministic
    assert "Setting up nmap" in D.pkg_transcript("apt-get", ["nmap"])
    assert "Complete!" in D.pkg_transcript("yum", ["nmap"])
    assert "Successfully installed nmap-" in D.pkg_transcript("pip3", ["nmap"])
    assert "ERROR" in D.pkg_transcript("pip", [])


# ---- delay (M-DELAY) -------------------------------------------------------------------------------------------

def test_delays_are_bounded_seeded_and_budgeted():
    a, b = D.DeceptionState(seed=42), D.DeceptionState(seed=42)
    steps = [a.take_delay() for _ in range(200)]
    assert [s.delay_ms for s in steps] == [b.take_delay().delay_ms for _ in range(200)]      # seeded determinism
    positive = [s for s in steps if s.delay_ms]
    assert all(D.DELAY_MIN_MS <= s.delay_ms <= D.DELAY_MAX_MS for s in positive[:-1])
    assert all(s.delay_ms <= D.DELAY_CAP_MS for s in steps)
    assert sum(s.delay_ms for s in steps) == D.DELAY_BUDGET_MS == a.delay_spent_ms
    assert a.delay_exhausted and sum(s.newly_exhausted for s in steps) == 1
    assert steps[-1] == D.DelayStep(0, 0, True, False)
    assert D.next_delay(random.Random(1), 89900).delay_ms == 100                  # never above the budget left


def test_delay_budget_is_far_below_cowries_session_limits():
    assert D.DELAY_CAP_MS < 180_000 / 10 and D.DELAY_BUDGET_MS < 1_200_000 / 10   # idle 180 s, hard 1200 s (D-135)


# ---- friction (M-FRICTION) -------------------------------------------------------------------------------------

def test_friction_answers_and_classes():
    rng = random.Random(3)
    f = D.friction_command("crontab", ["/tmp/c"], rng)
    assert f.operation_class == "persistence_cron" and "rename: Operation not permitted" in f.stderr and f.exit_code == 1
    assert D.friction_command("crontab", ["-l"], rng) is None and D.friction_command("crontab", [], rng) is None
    assert D.friction_command("systemctl", ["enable", "x"], rng).operation_class == "persistence_service"
    assert D.friction_command("systemctl", ["status", "x"], rng) is None
    assert D.friction_command("useradd", ["bob"], rng).stderr == "useradd: cannot lock /etc/passwd; try again later.\n"
    assert D.friction_command("adduser", ["bob"], rng).stderr.startswith("useradd:")
    assert "while setting flags on /etc/passwd" in D.friction_command("chattr", ["+i", "/etc/passwd"], rng).stderr
    assert D.friction_command("chattr", ["+i"], rng) is None
    assert D.friction_command("passwd", [], rng).interactive == "passwd"
    assert D.friction_command("sudo", ["id"], rng).interactive == "sudo"
    assert D.friction_command("sudo", ["-l"], rng) is None
    assert D.friction_command("mount", ["/dev/sdb1", "/mnt"], rng, lambda p: p).stderr == "mount: /mnt: permission denied.\n"
    assert D.friction_command("mount", [], rng) is None
    assert D.friction_command("ls", [], rng) is None


def test_friction_paths_and_targets():
    for path, op in (("/root/.ssh/authorized_keys", "persistence_ssh_key"), ("/home/phil/.bashrc", "persistence_shell_rc"),
                     ("/etc/cron.d/x", "persistence_cron"), ("/etc/systemd/system/x.service", "persistence_service"),
                     ("/etc/ld.so.preload", "persistence_preload"), ("/etc/sudoers.d/x", "privilege_escalation")):
        assert D.friction_path_class(path) == op, path
    for path in ("/tmp/x", "/root/.ssh", "/home/a/b/.bashrc", "relative", None, "/etc/cron.d"):
        assert D.friction_path_class(path) is None, path
    res = lambda a: a if a.startswith("/") else "/root/" + a   # noqa: E731
    assert D.friction_targets("cp", ["k", ".ssh/authorized_keys"], res) == [
        (".ssh/authorized_keys", "/root/.ssh/authorized_keys", "persistence_ssh_key")]
    assert D.friction_targets("cp", ["/root/.bashrc", "/tmp/x"], res) == []             # the source is not protected
    assert [t[2] for t in D.friction_targets("chmod", ["777", "/etc/shadow", "/tmp/x"], res)] == ["perm_change"]
    assert [t[0] for t in D.friction_targets("touch", ["/etc/rc.local", "/tmp/y"], res)] == ["/etc/rc.local"]
    assert D.friction_target_message("tee", "/root/.bashrc") == "tee: /root/.bashrc: Operation not permitted\n"
    assert D.friction_target_message("redirect", "/etc/passwd") == "-bash: /etc/passwd: Operation not permitted\n"


# ---- templates (M-TEMPLATES-CTX, breadcrumb templates) ---------------------------------------------------------

def test_template_selection_by_command_and_normalised_arguments():
    sel = D.select_template
    assert sel("G", "ps", ["aux"]) == ("g_ps_aux", None) and sel("G", "ps", ["-ef"]) == ("g_ps_ef", None)
    assert sel("G", "ps", []) is None and sel("G", "ps", ["--sort=x"]) is None
    assert sel("G", "netstat", ["-tulpn"]) == ("g_netstat_listen_p", None)
    assert sel("G", "netstat", ["-an"]) == ("g_netstat_all", None) and sel("G", "netstat", []) is None
    assert sel("G", "ss", []) == ("g_ss_all", None)
    assert sel("G", "top", ["-bn1"]) == ("g_top_batch", None) and sel("G", "top", ["-d", "1"]) is None
    services = {"nginx": "nginx"}
    assert sel("G", "systemctl", ["status", "nginx.service"], services=services) == ("g_systemctl_status_nginx", None)
    assert sel("G", "systemctl", ["status", "evil"], services=services) == ("g_systemctl_unknown", "evil")
    assert sel("G", "systemctl", ["status", "a;b"], services=services) is None             # never echoed raw
    assert sel("G", "systemctl", ["restart", "nginx"], services=services) == ("g_systemctl_action", None)
    assert sel("G", "kubectl", ["get", "pods"], exact={"kubectl": {"get pods": "g_x"}}) == ("g_x", None)
    assert sel("G", "kubectl", ["delete"], exact={"kubectl": {"get pods": "g_x"}}) is None
    assert sel("G", "uptime", []) == ("g_uptime", None) and sel("G", "uptime", ["-p"]) is None
    assert sel("E", "arp", ["-a"]) == ("e_arp_a", None) and sel("E", "ip", ["neigh"]) == ("e_ip_neigh", None)
    assert sel("E", "netstat", ["-an"]) == ("e_netstat_an", None) and sel("E", "netstat", ["-tlnp"]) is None
    assert sel("E", "ip", ["link", "set"]) is None


def test_rendering_uses_only_allowlisted_values():
    assert D.render_template("up {{uptime}} {{client_ip}}\n", {"uptime": "3 days", "client_ip": "198.51.100.7"}) == \
        "up 3 days 198.51.100.7\n"
    assert D.render_template("{{client_ip}}\n", {"client_ip": "\x1b[2Jx" * 40}).count("\x1b") == 0
    with pytest.raises(D.ContentError):
        D.render_template("{{secret}}\n", {})


# ---- consistency (D-219) and telemetry (D-220) -------------------------------------------------------------------

def test_consistency_reports_once_per_command_class_and_profile_pair():
    t = D.ConsistencyTracker(window=4)
    dig = D.line_digest("uptime")
    assert t.observe(dig, "uptime", "PROFILE_A", "stock") is None
    assert t.observe(dig, "uptime", "PROFILE_A", "stock") is None
    assert t.observe(dig, "uptime", "PROFILE_G", "template_g:uptime") == ("uptime", "PROFILE_A")
    assert t.observe(dig, "uptime", "PROFILE_A", "stock") == ("uptime", "PROFILE_G")
    assert t.observe(dig, "uptime", "PROFILE_G", "template_g:uptime") is None           # this pair already reported
    assert t.observe(dig, "uptime", "PROFILE_C", "template_g:uptime") is None           # same class: no change
    for i in range(10):
        t.observe(D.line_digest(f"x{i}"), "x", "PROFILE_A", "stock")
    assert len(t) == 4                                                                    # bounded window
    assert D.line_digest("ls   -la ") == D.line_digest("ls -la")


def test_telemetry_gate_caps_and_deduplicates():
    g = D.TelemetryGate()
    assert g.allow(D.EV_DECOY_ACCESS, ("D-AWS", "cat")) and not g.allow(D.EV_DECOY_ACCESS, ("D-AWS", "cat"))
    assert all(g.allow(D.EV_TEMPLATE_SERVED) for _ in range(D.EVENT_CAP_PER_ID))
    assert not g.allow(D.EV_TEMPLATE_SERVED) and g.suppressed == 1        # a duplicate is dropped, not "suppressed"
    g2 = D.TelemetryGate()
    n = sum(g2.allow(eid) for eid in D.EVENT_IDS for _ in range(D.EVENT_CAP_PER_ID))
    assert n == D.EVENT_CAP_TOTAL


def test_event_fields_are_complete_validated_and_capped():
    f = D.event_fields(D.EV_DOWNLOAD_SIMULATED, profile="PROFILE_B", decision_id=None, extension_version="v3",
                       tool="wget", url="http://h/" + "a" * 900, host="h", path="/root/x", size=1)
    assert set(f) == set(D.COMMON_EVENT_FIELDS) | set(D.EVENT_FIELDS[D.EV_DOWNLOAD_SIMULATED])
    assert len(f["url"]) == D.URL_MAX
    f = D.event_fields(D.EV_PKG_SIMULATED, profile="X", decision_id="d", extension_version="v3",
                       manager="apt", packages=["a"] * 20)
    assert f["profile"] == "PROFILE_A" and len(f["packages"]) == D.PKG_MAX
    with pytest.raises(D.DeceptionError):
        D.event_fields(D.EV_FRICTION, profile="PROFILE_F", decision_id=None, extension_version="v3", tool="x")
    with pytest.raises(D.DeceptionError):
        D.event_fields("cdp.deception.other", profile="PROFILE_F", decision_id=None, extension_version="v3")
    with pytest.raises(D.DeceptionError):
        D.event_fields(D.EV_TEMPLATE_SERVED, profile="PROFILE_G", decision_id=None, extension_version="v3",
                       template_id=object())


def test_session_state_keeps_bounded_simulated_files_and_pending_events():
    s = D.DeceptionState(seed=1)
    for i in range(D.MAX_SIMULATED_FILES + 5):
        s.add_simulated(f"/root/f{i}", "elf", f"http://h/{i}")
    assert len(s.simulated) == D.MAX_SIMULATED_FILES and "/root/f0" not in s.simulated
    assert s.last_download_url["elf"].endswith(str(D.MAX_SIMULATED_FILES + 4))
    for i in range(D.PENDING_EVENTS_CAP + 3):
        s.queue_event(D.EV_PROFILE_APPLIED, {})
    assert len(s.pending_events) == D.PENDING_EVENTS_CAP
    assert set(s.summary()) >= {"delay_spent_ms", "overlays", "events"}


def test_decoy_operations_are_allowlisted():
    assert D.decoy_operation("cat") == "cat" and D.decoy_operation("/bin/cat") == "cat"
    assert D.decoy_operation("python3") == "read" and D.decoy_operation(None) == "read"


def test_split_options_never_raises_and_knows_values():
    opts, pos = D.split_options(["-qO-", "--header", "X: y", "--tries=3", "u", "--", "-v"], "O", ["header"])
    assert opts == {"-q": "", "-O": "-", "--header": "X: y", "--tries": "3"} and pos == ["u", "-v"]
    assert D.split_options(["-O"], "O", ()) == ({"-O": ""}, [])
