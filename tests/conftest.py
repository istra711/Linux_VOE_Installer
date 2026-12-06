from __future__ import annotations

import pytest

from vio_installer.i18n import set_language


@pytest.fixture(autouse=True)
def _english_default():
    set_language("en")
    yield
    set_language("en")
