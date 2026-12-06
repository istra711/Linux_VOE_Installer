from __future__ import annotations

import json
from pathlib import Path

import pytest

from vio_installer.manifest import (
    ManifestError,
    ManifestStore,
    marker_ok,
    read_marker,
    write_marker,
)
from vio_installer.model import Manifest


def test_manifest_roundtrip(tmp_path):
    store = ManifestStore(tmp_path / "state")
    manifest = Manifest(
        installer_version="0.1.0",
        status="installed",
        base_dir=str(tmp_path / "base"),
        app_dir=str(tmp_path / "base" / "app"),
        venv_dir=str(tmp_path / "base" / "venv"),
        launcher=str(tmp_path / "bin" / "visualopenems"),
        visualopenems_ref="v0.14.0",
    )
    manifest.add_owned(tmp_path / "base" / "app")
    manifest.add_owned(tmp_path / "base" / "app")
    store.save(manifest)

    loaded = store.load()
    assert loaded is not None
    assert loaded.installer_version == "0.1.0"
    assert loaded.status == "installed"
    assert loaded.owned_paths == [str(tmp_path / "base" / "app")]
    assert loaded.created_at
    assert loaded.updated_at


def test_corrupt_manifest_is_refused(tmp_path):
    store = ManifestStore(tmp_path / "state")
    store.state_dir.mkdir(parents=True)
    store.path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ManifestError):
        store.load()


def test_wrong_schema_is_refused(tmp_path):
    store = ManifestStore(tmp_path / "state")
    store.state_dir.mkdir(parents=True)
    store.path.write_text(json.dumps({"schema": 99}), encoding="utf-8")
    with pytest.raises(ManifestError):
        store.load()


def test_unknown_fields_are_ignored(tmp_path):
    store = ManifestStore(tmp_path / "state")
    store.state_dir.mkdir(parents=True)
    store.path.write_text(
        json.dumps({"schema": 1, "installer_version": "x", "future_field": 1}),
        encoding="utf-8",
    )
    loaded = store.load()
    assert loaded is not None
    assert loaded.installer_version == "x"


def test_marker_roundtrip(tmp_path):
    target = tmp_path / "app"
    marker = write_marker(target, kind="app", state_file=tmp_path / "state.json", version="0.1.0")
    assert marker.is_file()
    data = read_marker(target)
    assert data is not None
    assert data["kind"] == "app"
    assert marker_ok(target, kind="app")
    assert not marker_ok(target, kind="openems")


def test_marker_rejects_foreign_file(tmp_path):
    target = tmp_path / "dir"
    target.mkdir()
    (target / ".visualopenems-installer.json").write_text(
        '{"managed_by": "someone-else"}', encoding="utf-8"
    )
    assert read_marker(target) is None
    assert not marker_ok(target)
