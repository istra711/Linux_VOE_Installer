from __future__ import annotations

from pathlib import Path

import pytest

from vio_installer import safety
from vio_installer.model import InstallPaths


def _paths(tmp_path: Path) -> InstallPaths:
    return InstallPaths.defaults(home=tmp_path)


def test_default_paths_are_below_home(tmp_path, monkeypatch):
    for name in ("XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)
    paths = _paths(tmp_path)
    assert paths.base_dir == tmp_path / ".local" / "share" / "visualopenems"
    assert paths.app_dir == paths.base_dir / "app"
    assert paths.openems_prefix.is_absolute()
    assert safety.is_within(paths.app_dir, paths.base_dir)


def test_validate_install_paths_accepts_defaults(tmp_path, monkeypatch):
    for name in ("XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        monkeypatch.delenv(name, raising=False)
    assert safety.validate_install_paths(_paths(tmp_path)) == []


def test_reject_home_as_install_root(tmp_path):
    errors = safety.validate_managed_root(tmp_path, tmp_path, "Basis")
    assert errors and "home" in " ".join(errors).lower()


def test_reject_install_root_outside_home(tmp_path):
    outside = tmp_path.parent / "outside-visualopenems"
    errors = safety.validate_managed_root(outside, tmp_path, "Basis")
    assert errors and "inside" in " ".join(errors).lower()


def test_reject_too_broad_local_dir(tmp_path):
    errors = safety.validate_managed_root(tmp_path / ".local", tmp_path, "Basis")
    assert errors


def test_removal_requires_ownership(tmp_path):
    owned = tmp_path / "owned.txt"
    foreign = tmp_path / "foreign.txt"
    owned.write_text("x", encoding="utf-8")
    foreign.write_text("x", encoding="utf-8")

    assert safety.validate_for_removal(owned, owned_paths=[str(owned)], home=tmp_path) == []
    errors = safety.validate_for_removal(foreign, owned_paths=[str(owned)], home=tmp_path)
    assert errors and "unowned" in errors[0]


def test_remove_path_only_owned(tmp_path):
    owned = tmp_path / "owned.txt"
    foreign = tmp_path / "foreign.txt"
    owned.write_text("x", encoding="utf-8")
    foreign.write_text("x", encoding="utf-8")

    safety.remove_path(owned, owned_paths=[str(owned)], home=tmp_path)
    assert not owned.exists()
    with pytest.raises(safety.SafetyError):
        safety.remove_path(foreign, owned_paths=[str(owned)], home=tmp_path)
    assert foreign.exists()


def test_backup_path_is_unique(tmp_path):
    source = tmp_path / "project"
    source.mkdir()
    first = safety.backup_path(source, stamp="test")
    first.mkdir()
    second = safety.backup_path(source, stamp="test")
    assert second != first
    moved = safety.move_aside(source)
    assert moved.exists()
    assert not source.exists()


def test_human_size():
    assert safety.human_size(0) == "0 B"
    assert safety.human_size(2048).startswith("2.0 KB")


def test_path_size_counts_files(tmp_path):
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "a").write_bytes(b"1234")
    (folder / "b").write_bytes(b"123456")
    assert safety.path_size(folder) == 10
