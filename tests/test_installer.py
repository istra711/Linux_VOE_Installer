from __future__ import annotations

from pathlib import Path

import pytest

from vio_installer.installer import (
    Installer,
    InstallerError,
    _validate_ref,
    _validate_repo_url,
)


def test_valid_refs():
    assert _validate_ref("v0.14.0", "ref") == "v0.14.0"
    assert _validate_ref("master", "ref") == "master"
    assert _validate_ref("release/2026-01", "ref") == "release/2026-01"


@pytest.mark.parametrize("value", ["", "-x", "../evil", "a b", "a..b", "a;b"])
def test_invalid_refs_are_rejected(value):
    with pytest.raises(InstallerError):
        _validate_ref(value, "ref")


def test_repo_url_requires_https():
    assert _validate_repo_url("https://github.com/x/y.git", "repo").endswith(".git")
    with pytest.raises(InstallerError):
        _validate_repo_url("git@github.com:x/y.git", "repo")
    with pytest.raises(InstallerError):
        _validate_repo_url("/tmp/repo", "repo")


def test_file_has_managed_marker(tmp_path):
    launcher = tmp_path / "launcher"
    launcher.write_text("#!/bin/sh\n# managed by visualopenems-installer\n", encoding="utf-8")
    assert Installer._file_has_mark(launcher, "managed by visualopenems-installer")
    other = tmp_path / "other"
    other.write_text("#!/bin/sh\n", encoding="utf-8")
    assert not Installer._file_has_mark(other, "managed by visualopenems-installer")


def test_file_marker_missing_file(tmp_path):
    assert not Installer._file_has_mark(tmp_path / "missing", "x")
