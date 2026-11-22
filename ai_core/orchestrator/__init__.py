"""The live adaptive loop of AI Core (Phase 15 v2, D-215, D-275): classification at the D-072 cadence for labels
-> the adaptive agent's transition tracker (decision points, state, P(s) from the controller, outcome reward, Q
update in act-learn) -> the controller service through a bounded worker queue (R-10).

The only ``ai_core`` package allowed to import both the classifier and ``ai_core.adaptive`` (D-173, D-228, D-251).
It never imports ``controller`` or ``ai_core.rl_training``: the controller is reached over its private REST API.
``policy.py`` is the historical RB-2 table loader, kept for the baseline file and off the live path (D-229).
"""
