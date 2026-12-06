"""Minimal English/German translation layer.

English is the default for every entry point.  German can be selected with
``--lang de``, ``VOE_LANG=de`` or the language selector in the GUI.
"""

from __future__ import annotations

import os

DEFAULT_LANGUAGE = "en"
SUPPORTED_LANGUAGES = {"en": "English", "de": "Deutsch"}
_current = DEFAULT_LANGUAGE


def normalize_language(value: str | None) -> str:
    text = str(value or "").strip().lower().replace("-", "_")
    if not text:
        return DEFAULT_LANGUAGE
    short = text.split("_", 1)[0]
    return short if short in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE


def set_language(value: str | None = None) -> str:
    """Set the process-wide language; returns the normalized code."""
    global _current
    _current = normalize_language(value if value is not None else os.environ.get("VOE_LANG"))
    return _current


def get_language() -> str:
    return _current


def language_label(code: str | None = None) -> str:
    return SUPPORTED_LANGUAGES.get(normalize_language(code or _current), "English")


def t(english: str, german: str | None = None, **kwargs) -> str:
    """Return the selected language's text, formatted with *kwargs*."""
    text = german if _current == "de" and german is not None else english
    return text.format(**kwargs) if kwargs else text


set_language(os.environ.get("VOE_LANG"))
