"""Builds ai_core/detection/catalogue_v1.json (cdp-detect-v1, D-425) from the rule list below.

The catalogue is JSON because real attack patterns contain words that ai_core Python files must not contain
(tests/integration/test_replay_e2e.py). Edit the rules here, then run:

    python3 scripts/hybrid/build_detection_catalogue.py ai_core/detection/catalogue_v1.json

and update tests/unit/test_detection.py (one positive example per rule).
"""
import json, re, sys
S = r"(?:^|[;&|]\s*|\bsudo\s+)"           # start of a command (also after ; & | or sudo)
W = r"(?:/tmp|/var/tmp|/dev/shm)"          # world-writable staging directories
R = []
def r(i, tech, name, tactic, label, sev, pattern, desc, unless=None):
    d = {"id": i, "technique": tech, "name": name, "tactic": tactic, "label": label, "severity": sev,
         "pattern": pattern, "description": desc}
    if unless: d["unless"] = unless
    re.compile(pattern); unless and re.compile(unless)
    R.append(d)
# ---- Discovery
r("DET-DIS-001","T1082","System Information Discovery","Discovery","Discovery","low",
  S+r"(?:uname|lscpu|lsb_release|hostnamectl|nproc|free|uptime|df)\b|/proc/(?:cpuinfo|version|meminfo|mounts)\b|/etc/(?:os-release|issue|lsb-release)\b",
  "Reads kernel, CPU, memory, disk or OS details.")
r("DET-DIS-002","T1033","System Owner/User Discovery","Discovery","Discovery","low",
  S+r"(?:whoami|id|w|who|last|users)(?:\s|$)", "Asks who is logged in or which user it runs as.")
r("DET-DIS-003","T1087.001","Account Discovery: Local Account","Discovery","Discovery","low",
  r"\b(?:cat|grep|head|tail|less|more|awk|cut)\b[^;|&]*/etc/(?:passwd|group)\b", "Lists local accounts.")
r("DET-DIS-004","T1057","Process Discovery","Discovery","Discovery","low",
  S+r"(?:ps|top|htop|pgrep|pstree)\b", "Lists running processes.")
r("DET-DIS-005","T1016","System Network Configuration Discovery","Discovery","Discovery","low",
  S+r"(?:ifconfig|ip\s+(?:a|addr|r|route|link)|route|netstat|ss\s+-|arp|iwconfig)\b|/etc/resolv\.conf\b",
  "Reads network interfaces, routes or connections.")
r("DET-DIS-006","T1083","File and Directory Discovery","Discovery","Discovery","low",
  S+r"(?:ls|find|locate|tree|du)\b", "Lists or searches files and directories.")
r("DET-DIS-007","T1518","Software Discovery","Discovery","Discovery","low",
  S+r"(?:which|whereis|type)\s|\bcommand\s+-v\b|\bdpkg\s+-l\b|\brpm\s+-qa\b", "Checks which tools are installed.")
r("DET-DIS-008","T1046","Network Service Discovery","Discovery","Discovery","high",
  r"\b(?:nmap|masscan|zmap|zgrab2?|pnscan)\b", "Runs a port or service scanner from the honeypot.")
r("DET-DIS-009","T1053.003","Scheduled Task/Job: Cron (listing)","Discovery","Persistence","low",
  r"\bcrontab\s+-l\b", "Lists the cron table. Labelled Persistence 'suspicious' by convention (D-078, guideline PER-01).")
r("DET-DIS-010","T1018","Remote System Discovery: SSH configuration and known hosts","Discovery","Discovery","low",
  r"\.ssh/(?:config|known_hosts2?)\b|/etc/ssh/ssh_config\b", "Reads which other hosts this account connects to (reading, not changing, the key store).")
# ---- Execution
r("DET-EXE-001","T1105","Ingress Tool Transfer","Command and Control","Execution","medium",
  r"\b(?:wget|curl|tftp|ftpget|fetch|lwp-download)\b", "Downloads a file onto the host (Cowrie never fetches it).",
  unless=r"^\s*(?:which|whereis|type|command\s+-v)\s+[\w.\s-]*$")   # D-429: "which wget" only asks whether the tool exists
r("DET-EXE-002","T1059.004","Unix Shell: download piped to a shell","Execution","Execution","high",
  r"\b(?:curl|wget)\b[^;&]*\|\s*(?:sudo\s+)?(?:ba|da|z|k)?sh\b", "Pipes a download straight into a shell.")
r("DET-EXE-003","T1059.004","Unix Shell: run a dropped file","Execution","Execution","high",
  S+r"(?:nohup\s+|sh\s+|bash\s+)?(?:\./|"+W+r"/)\S+", "Runs a file from the current or a world-writable directory.")
r("DET-EXE-004","T1222.002","File Permissions Modification: make executable","Defense Evasion","Execution","medium",
  r"\bchmod\b[^;|&]*(?:\+[rw]*x|\s0?[1357][0-7]{2}\b|\s0?7[0-7]{2}\b)", "Makes a file executable (dataset convention: Execution).")
r("DET-EXE-005","T1059.006","Command and Scripting Interpreter: one-liner","Execution","Execution","medium",
  r"\b(?:python[23]?|perl|ruby|php|node)\s+-[ce]\b", "Runs an interpreter one-liner.")
r("DET-EXE-006","T1059.004","Unix Shell: detached process","Execution","Execution","medium",
  r"\b(?:nohup|setsid|disown)\b|\bscreen\s+-[a-zA-Z]*d[a-zA-Z]*m", "Starts a process that survives the session.")
r("DET-EXE-007","T1027","Obfuscated Files: decode and run","Defense Evasion","Execution","high",
  r"\bbase64\s+(?:-d|--decode)\b[^;&]*\|\s*(?:ba)?sh\b|\becho\b[^;&]*\|\s*base64\s+(?:-d|--decode)\b[^;&]*\|\s*(?:ba)?sh\b",
  "Decodes an encoded payload and runs it.")
# ---- Persistence
r("DET-PER-001","T1053.003","Scheduled Task/Job: Cron (change)","Persistence","Persistence","high",
  r"\bcrontab\b(?!\s+-l\b)|/etc/cron(?:tab|\.d|\.daily|\.hourly)?\b|/var/spool/cron\b", "Installs, edits or removes cron jobs.")
r("DET-PER-002","T1098.004","Account Manipulation: SSH Authorized Keys","Persistence","Persistence","high",
  r"(?:>>?|\btee\b(?:\s+-a)?)\s*\S*authorized_keys2?\b|\bssh-keygen\b|\b(?:rm|mkdir|chmod|chattr)\b[^;|&]*\S*\.ssh\b",
  "Plants, replaces or deletes SSH keys (reading the key store does not count).")
r("DET-PER-003","T1136.001","Create Account: Local Account","Persistence","Persistence","high",
  r"\b(?:useradd|adduser|usermod)\b|>>?\s*/etc/(?:passwd|shadow|sudoers)\b", "Creates or changes a local account.")
r("DET-PER-004","T1098","Account Manipulation: password change","Persistence","Persistence","high",
  S+r"(?:passwd|chpasswd)\b|\|\s*(?:passwd|chpasswd)\b", "Changes an account password.")
r("DET-PER-005","T1543.002","Create or Modify System Process: Systemd Service","Persistence","Persistence","high",
  r"\bsystemctl\s+enable\b|/etc/systemd/system/\S+\.service\b|\bupdate-rc\.d\b|\bchkconfig\s+\S+\s+on\b|/etc/init\.d/",
  "Registers a service that starts at boot.")
r("DET-PER-006","T1546.004","Event Triggered Execution: Unix Shell Configuration","Persistence","Persistence","high",
  r">>?\s*\S*(?:\.bashrc|\.bash_profile|\.profile|/etc/profile|rc\.local)\b", "Appends to a shell start-up file.")
r("DET-PER-007","T1574.006","Hijack Execution Flow: Dynamic Linker","Persistence","Persistence","high",
  r"/etc/ld\.so\.preload\b|\bLD_PRELOAD=", "Preloads a library into every process.")
# ---- Defense Evasion
r("DET-DEF-001","T1070.003","Indicator Removal: Clear Command History","Defense Evasion","Defense Evasion","high",
  r"\bhistory\s+-c\b|\bunset\s+HIST\w*|HISTFILE=/dev/null|HISTSIZE=0\b|\brm\b[^;|&]*\.(?:bash_|zsh_|sh_)?history\b|>\s*\S*\.bash_history\b",
  "Clears or disables the shell history.")
r("DET-DEF-002","T1070.002","Indicator Removal: Clear Linux Logs","Defense Evasion","Defense Evasion","high",
  r"\brm\b[^;|&]*\s/var/log\b|(?:>|\btruncate\b[^;|&]*)\s*/var/log/\S+|\bjournalctl\s+--vacuum", "Deletes or empties system logs.")
r("DET-DEF-003","T1222.002","File Permissions Modification: attributes","Defense Evasion","Defense Evasion","medium",
  r"\bchattr\b", "Changes file attributes (for example the immutable flag).")
r("DET-DEF-004","T1562.004","Impair Defenses: Disable System Firewall","Defense Evasion","Defense Evasion","high",
  r"\biptables\s+-[FXP]\b|\bufw\s+disable\b|\bsystemctl\s+(?:stop|disable)\s+(?:firewalld|ufw|iptables)\b|\bnft\s+flush\b",
  "Flushes or disables the firewall.")
r("DET-DEF-005","T1562.001","Impair Defenses: Disable or Modify Tools","Defense Evasion","Defense Evasion","high",
  r"\bsetenforce\s+0\b|/etc/selinux/config\b|\bsystemctl\s+(?:stop|disable)\s+(?:apparmor|auditd)\b|\b(?:aliyun|aegis|cloudmonitor|bcm-agent)\b",
  "Disables SELinux, AppArmor, auditing or a cloud security agent.")
r("DET-DEF-006","T1562.001","Impair Defenses: kill processes","Defense Evasion","Defense Evasion","medium",
  r"\b(?:pkill|killall)\b|\bkill\s+-9\b(?!\s+-1\b)", "Kills processes by name (often security tools or rival miners).")
r("DET-DEF-007","T1564.001","Hide Artifacts: Hidden Files and Directories","Defense Evasion","Defense Evasion","medium",
  W+r"/\.[^\s/;|&]+", "Uses a hidden name in a world-writable directory.")
r("DET-DEF-008","T1036.005","Masquerading: Match Legitimate Name","Defense Evasion","Defense Evasion","medium",
  W+r"/\S*(?:kworker|kthreadd|sshd|systemd|crond|rsyslogd)\b", "Names a dropped file like a system process.")
r("DET-DEF-009","T1140","Deobfuscate/Decode Files or Information","Defense Evasion","Defense Evasion","low",
  r"\bbase64\s+(?:-d|--decode)\b|\bxxd\s+-r\b|\becho\s+-e\s+['\"]?\\x[0-9a-fA-F]{2}", "Decodes an encoded string.")
r("DET-DEF-010","T1027","Obfuscated Files or Information: long encoded blob","Defense Evasion","Defense Evasion","low",
  r"[A-Za-z0-9+/]{160,}={0,2}", "Carries a long encoded blob.", unless=r"\bssh-(?:rsa|ed25519|dss)\b|\becdsa-sha2-")
r("DET-DEF-011","T1564","Hide Artifacts: memory-backed staging in /dev/shm","Defense Evasion","Defense Evasion","medium",
  r"/dev/shm(?![\w.-])", "Works in /dev/shm, a memory-backed directory whose files leave nothing on disk (D-429; R-DEF-002 of the fallback rules).")
# ---- Impact
r("DET-IMP-001","T1485","Data Destruction","Impact","Impact","critical",
  r"\brm\s+(?:-[a-zA-Z]*\s+)*-[a-zA-Z]*[rR][a-zA-Z]*\s+(?:-[a-zA-Z]*\s+)*(?:/|/\*|/(?:bin|boot|etc|home|lib|lib64|root|sbin|usr|var)/?\*?)(?=[\s;|&]|$)|\bmkfs(?:\.\w+)?\b|\bdd\s+if=\S+\s+of=/dev/(?:[sh]d|nvme|xvd)|\bshred\b",
  "Destroys system-wide data or a disk.")
r("DET-IMP-002","T1496","Resource Hijacking (crypto-mining)","Impact","Impact","high",
  r"\b(?:xmrig|xmr-stak|minerd|cpuminer|ccminer|nbminer|lolminer|t-rex|kdevtmpfsi|kinsing)\b|stratum\+(?:tcp|ssl)://|--donate-level\b|\b(?:nicehash|minexmr|supportxmr|nanopool|2miners|moneroocean)\b",
  "Starts or configures a crypto-miner.")
r("DET-IMP-003","T1489","Service Stop / system shutdown","Impact","Impact","high",
  r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}|\bkill\s+-9\s+-1\b|"+S+r"(?:shutdown|reboot|halt|poweroff)\b|\binit\s+[06]\b",
  "Stops the system, every process or runs a fork bomb.")
# ---- Other (tactics outside the project's seven labels)
r("DET-OTH-001","T1059.004","Unix Shell: reverse shell","Command and Control","Other","critical",
  r"/dev/(?:tcp|udp)/|\b(?:nc|ncat|netcat)\b[^;|&]*\s-[a-zA-Z]*[ec]\b|\bmkfifo\b|\bsocat\b[^;|&]*\bexec\b|\bbash\s+-i\b[^;|&]*>&|\bimport\s+(?:socket|pty)\b",
  "Opens a shell back to the attacker.")
r("DET-OTH-002","T1552.001","Unsecured Credentials: Credentials In Files","Credential Access","Other","high",
  r"/etc/shadow\b|\bid_(?:rsa|dsa|ecdsa|ed25519)\b|\.aws/credentials\b|\.git-credentials\b|wp-config\.php\b|\.docker/config\.json\b|\.kube/config\b",
  "Reads password hashes, private keys or stored credentials.")
r("DET-OTH-003","T1110","Brute Force (tools)","Credential Access","Other","high",
  r"\b(?:hydra|medusa|ncrack|patator|sshpass|crowbar)\b", "Runs a password-guessing tool.")
r("DET-OTH-004","T1021.004","Remote Services: SSH (lateral movement)","Lateral Movement","Other","high",
  S+r"(?:ssh|scp|sftp)\b[^;|&]*\S+@\S+", "Connects from the honeypot to another host over SSH.")
r("DET-OTH-005","T1572","Protocol Tunneling / Proxy","Command and Control","Other","high",
  S+r"ssh\b[^;|&]*\s-[a-zA-Z]*[DRL]\b|\b(?:gost|frpc|frps|ngrok|chisel|3proxy|microsocks|proxychains)\b", "Sets up a tunnel or proxy.")
r("DET-OTH-006","T1048","Exfiltration Over Alternative Protocol","Exfiltration","Other","high",
  r"\b(?:curl|wget)\b[^;|&]*(?:\s--data(?:-binary)?\b|\s-d\s|\s-F\s|\s--upload-file\b|\s-T\s|\s--post-file\b)", "Sends data out with curl or wget.")
r("DET-OTH-007","T1560.001","Archive Collected Data: Archive via Utility","Collection","Other","low",
  S+r"(?:tar\s+-?[a-zA-Z]*c[a-zA-Z]*|zip\s+-r|7z\s+a)\b", "Packs files into an archive.")
r("DET-OTH-008","T1611","Escape to Host","Privilege Escalation","Other","critical",
  r"\bdocker\s+run\b[^;|&]*(?:--privileged|-v\s+/:/)|\bnsenter\b[^;|&]*--target\s+1\b|/var/run/docker\.sock\b", "Tries to escape a container to the host.")
r("DET-OTH-009","T1548","Abuse Elevation Control Mechanism","Privilege Escalation","Other","medium",
  r"\bsudo\s+-l\b|\bfind\b[^;|&]*-perm\s+(?:-|/)?(?:u=s|[0-7]*[46]000)\b|"+S+r"su\s+(?:-|root)(?:\s|$)|\bsudo\s+(?:-i|-s|su)\b",
  "Looks for or uses ways to gain root.")
doc = {"catalogue": "cdp-detect-v1", "decision": "D-425, D-429",
       "about": "Descriptive attacker-technique detection for people (dashboard and reports). Patterns are Python regular expressions applied to each raw command (first 4096 characters). Never read by the RL agent.",
       "labels": ["Defense Evasion", "Discovery", "Execution", "Impact", "Other", "Persistence"],
       "rules": R}
json.dump(doc, open(sys.argv[1], "w"), indent=1); open(sys.argv[1], "a").write("\n")
print(len(R), "rules")
