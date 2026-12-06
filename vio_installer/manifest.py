"""Persistent ownership manifest and per-directory markers."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .i18n import t
from .model import (
    MANAGED_BY,
    MARKER_FILENAME,
    SCHEMA_VERSION,
    Manifest,
)


class ManifestError(RuntimeError):
    """The state file exists but cannot be trusted."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class ManifestStore:
    def __init__(self, state_dir: Path | str):
        self.state_dir = Path(state_dir)
        self.path = self.state_dir / "state.json"

    def load(self) -> Manifest | None:
        if not self.path.is_file():
            return None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ManifestError(
                t(
                    "Cannot read installer state {path}: {error}. Refusing to "
                    "guess which paths belong to the installation.",
                    "Statusdatei {path} kann nicht gelesen werden: {error}. "
                    "Es wird nicht geraten, welche Pfade zur Installation gehören.",
                    path=self.path,
                    error=exc,
                )
            ) from exc
        if not isinstance(data, dict):
            raise ManifestError(
                t("Invalid installer state in {path}", "Ungültige Statusdatei in {path}", path=self.path)
            )
        schema = data.get("schema")
        if schema != SCHEMA_VERSION:
            raise ManifestError(
                t(
                    "Unsupported state schema {schema!r} in {path}; expected {expected}.",
                    "Nicht unterstütztes Schema {schema!r} in {path}; erwartet {expected}.",
                    schema=schema,
                    path=self.path,
                    expected=SCHEMA_VERSION,
                )
            )
        manifest = Manifest.from_dict(data)
        if not manifest.installer_version:
            manifest.installer_version = "unknown"
        return manifest

    def save(self, manifest: Manifest) -> Path:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        now = _now()
        manifest.updated_at = now
        if not manifest.created_at:
            manifest.created_at = now
        payload = json.dumps(manifest.__dict__, indent=2, sort_keys=True) + "\n"
        fd, tmp_name = tempfile.mkstemp(
            prefix=".state-", suffix=".json", dir=str(self.state_dir)
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, self.path)
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return self.path

    def remove(self) -> None:
        self.path.unlink(missing_ok=True)


def write_marker(
    target: Path | str,
    *,
    kind: str,
    state_file: Path | str,
    version: str,
) -> Path:
    """Write a marker that proves a directory belongs to this installer."""
    directory = Path(target)
    directory.mkdir(parents=True, exist_ok=True)
    marker = directory / MARKER_FILENAME
    payload = {
        "managed_by": MANAGED_BY,
        "schema": SCHEMA_VERSION,
        "kind": kind,
        "state_file": str(Path(state_file)),
        "installer_version": version,
        "created_at": _now(),
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".marker-", dir=directory)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(payload, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, marker)
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
    return marker


def read_marker(target: Path | str) -> dict | None:
    path = Path(target) / MARKER_FILENAME
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if data.get("managed_by") != MANAGED_BY:
        return None
    return data


def marker_ok(target: Path | str, *, kind: str | None = None) -> bool:
    data = read_marker(target)
    if data is None:
        return False
    if kind is not None and data.get("kind") != kind:
        return False
    return True
