"""Phase 14 Safety Guard (audit F-02, D-032, D-033, D-036, D-175, D-185): containment independent of the classifier,
the RL agent, the RL controller and even AI Core.

It follows Cowrie's JSONL log itself (the Phase 7 follower into its OWN database, so it keeps working when AI Core
or the model is down), evaluates explicitly configured hard rules (``deploy/safety/guard_triggers.json``), and in
``enforce`` mode blocks the source IP through the firewall executor (fixed operations over a protected Unix socket,
``deploy/firewall-executor``) and closes the session through the Cowrie extension's guard-only route, recording and
verifying the two results separately. It never imports ``ai_core.classifier``, ``ai_core.rl``,
``ai_core.observations`` or ``controller``.
"""
