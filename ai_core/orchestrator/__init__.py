"""Live decision pipeline of AI Core (audit F-01, D-173): checkpoint policy -> ClassifierRouter -> Observation
Builder -> frozen live policy (masked to the verified actions) -> controller service.

The only ``ai_core`` package allowed to import the classifier, ``ai_core.observations`` and ``ai_core.rl``
besides their own packages (deliberate guard revision, D-173). It never imports ``controller`` or
``ai_core.rl_training``: the controller is reached over its private REST API, and the policy is a frozen,
hash-checked document (``policy.py``).
"""
