"""Portable path resolution — works on Windows (local) and Linux (deployed).

Knowledge base dir defaults to <repo>/knowledge, overridable with NTP_KB.
"""
import os

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KB_DIR = os.environ.get("NTP_KB", os.path.join(_ROOT, "knowledge"))


def kb(name=""):
    return os.path.join(KB_DIR, name) if name else KB_DIR
