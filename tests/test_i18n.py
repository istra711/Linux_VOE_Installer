from __future__ import annotations

from vio_installer.i18n import (
    DEFAULT_LANGUAGE,
    get_language,
    normalize_language,
    set_language,
    t,
)


def test_english_is_default():
    assert DEFAULT_LANGUAGE == "en"
    set_language("en")
    assert get_language() == "en"
    assert t("Hello", "Hallo") == "Hello"


def test_german_translation_and_format():
    set_language("de")
    assert t("Hello {name}", "Hallo {name}", name="Welt") == "Hallo Welt"
    set_language("en")


def test_normalize_language_variants():
    assert normalize_language("de_DE") == "de"
    assert normalize_language("en_US.UTF-8") == "en"
    assert normalize_language("fr") == "en"
    assert normalize_language(None) == "en"
