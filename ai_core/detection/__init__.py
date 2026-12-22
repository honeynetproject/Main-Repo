"""Technique detection for people (``cdp-detect-v1``, D-425): never an input to the RL agent."""
from .engine import CatalogueError, default, detect, fuse, labels_at, load, summary, technique_names

__all__ = ["CatalogueError", "default", "detect", "fuse", "labels_at", "load", "summary", "technique_names"]
