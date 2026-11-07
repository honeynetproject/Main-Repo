"""Phase 8: verified DistilBERT inference contract and loader.
Phase 9: ClassifierRouter (model + deterministic rule fallback) and the common result contract.

This package is importable without torch. AI Core code should use the router:
``from ai_core.classifier import ClassifierRouter, ClassificationMetadata``.
The loader (``ai_core.classifier.loader``, needs torch) is imported lazily by the router.
"""
from .contract import (  # noqa: F401
    LABELS, MAX_LENGTH, THRESHOLD, THRESHOLD_RULE, PREPROCESSING_VERSION, HIDDEN_SIZE,
)
from .errors import (  # noqa: F401
    ClassifierError, ModelArtifactError, InvalidInputError, InvalidOutputError, TokenizationError, InferenceError,
)
from .result import ClassificationMetadata, ClassificationResult  # noqa: F401,E402
from .router import ClassifierHealth, ClassifierRouter, RouterSettings  # noqa: F401,E402
