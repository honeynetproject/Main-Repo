class ClassifierError(Exception):
    """Base class; Phase 9 can catch this to route to a fallback."""


class ModelArtifactError(ClassifierError):
    """A required artifact is missing, unreadable, corrupt or incompatible."""


class InvalidInputError(ClassifierError):
    """The session text is empty or not a string."""


class InvalidOutputError(ClassifierError):
    """The model produced non-finite or wrongly shaped output."""


class TokenizationError(ClassifierError):
    """The tokenizer raised. The message names only the exception class (never the input text)."""


class InferenceError(ClassifierError):
    """The model forward pass raised. The message names only the exception class (never the input text)."""
