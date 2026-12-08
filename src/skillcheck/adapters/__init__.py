"""Harness adapters for Claude Code, Antigravity, and Cursor."""

from skillcheck.adapters.antigravity import AntigravityAdapter
from skillcheck.adapters.base import HarnessAdapter, classify_trigger, get_adapter
from skillcheck.adapters.claude import ClaudeAdapter
from skillcheck.adapters.cursor import CursorAdapter

__all__ = [
    "HarnessAdapter",
    "ClaudeAdapter",
    "AntigravityAdapter",
    "CursorAdapter",
    "classify_trigger",
    "get_adapter",
]
