"""Technique detection for people (``cdp-detect-v1``, D-425): never an input to the RL agent."""
from .engine import CatalogueError, default, detect, fuse, load, summary

__all__ = ["CatalogueError", "default", "detect", "fuse", "load", "summary"]
