"""Path validation and deliberately conservative removal helpers."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .i18n import t
from .model import InstallPaths


class SafetyError(RuntimeError):
    """A destructive or privileged action was refused."""


POSIX_FORBIDDEN = {
    "/",
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/home",
    "/lib",
    "/lib32",
    "/lib64",
    "/opt",
    "/proc",
    "/root",
    "/run",
    "/sbin",
    "/srv",
    "/sys",
    "/tmp",
    "/usr",
    "/usr/bin",
    "/usr/local",
    "/usr/local/bin",
    "/usr/share",
    "/var",
}

def _resolved(path: Path | str) -> Path:
    return Path(path).expanduser().resolve(strict=False)


def _has_control_chars(text: str) -> bool:
    return any(ord(ch) < 32 or ch == "\x7f" for ch in text)


def is_within(path: Path | str, parent: Path | str) -> bool:
    """True when *path* is equal to or below *parent* (resolved)."""
    try:
        left = str(_resolved(path))
        right = str(_resolved(parent))
        return os.path.commonpath([left, right]) == right
    except (ValueError, OSError):
        return False


def validate_managed_root(path: Path | str, home: Path | str, label: str) -> list[str]:
    """Validate a directory that the installer may create and remove."""
    errors: list[str] = []
    text = str(path)
    if not text or _has_control_chars(text):
        return [f"{label}: empty path or control characters"]
    try:
        candidate = Path(path).expanduser()
    except (OSError, ValueError) as exc:
        return [f"{label}: invalid path ({exc})"]
    if not candidate.is_absolute():
        errors.append(f"{label}: must be an absolute path: {candidate}")
        return errors
    resolved = _resolved(candidate)
    home_resolved = _resolved(home)
    if resolved == home_resolved:
        errors.append(f"{label}: refusing to use the home directory itself")
    if not is_within(resolved, home_resolved):
        errors.append(f"{label}: must be inside the user home ({home_resolved})")
    if str(resolved) in POSIX_FORBIDDEN:
        errors.append(f"{label}: refusing protected system path {resolved}")
    broad_user_dirs = {
        home_resolved / ".local",
        home_resolved / ".local" / "share",
        home_resolved / ".local" / "state",
        home_resolved / ".local" / "bin",
        home_resolved / ".config",
        home_resolved / ".cache",
        home_resolved / "Documents",
        home_resolved / "Desktop",
        home_resolved / "Downloads",
    }
    if resolved in broad_user_dirs:
        errors.append(f"{label}: refusing broad user directory {resolved}")
    if candidate.exists() and candidate.is_symlink():
        errors.append(f"{label}: is a symbolic link; choose a real directory")
    if candidate.exists() and not candidate.is_dir():
        errors.append(f"{label}: exists and is not a directory: {candidate}")
    if len(resolved.parts) < len(home_resolved.parts) + 1:
        errors.append(f"{label}: path is too close to the home directory")
    return errors


def validate_install_paths(paths: InstallPaths) -> list[str]:
    """Check the complete layout before any directory is created."""
    errors: list[str] = []
    home = paths.home
    errors += validate_managed_root(
        paths.base_dir, home, t("installation directory", "Installationsordner")
    )
    errors += validate_managed_root(paths.openems_prefix, home, "openEMS prefix")
    errors += validate_managed_root(
        paths.state_dir, home, t("state directory", "Statusordner")
    )

    for label, path, parent in (
        (t("app directory", "App-Ordner"), paths.app_dir, paths.base_dir),
        ("venv", paths.venv_dir, paths.base_dir),
        (t("work directory", "Arbeitsordner"), paths.work_dir, paths.base_dir),
        (t("template directory", "Template-Ordner"), paths.template_dir, paths.base_dir),
        (t("log directory", "Log-Ordner"), paths.log_dir, paths.state_dir),
    ):
        if not is_within(path, parent):
            errors.append(f"{label}: {path} is not below {parent}")

    if paths.launcher.name != "visualopenems":
        errors.append("Launcher must be named 'visualopenems'")
    if not is_within(paths.launcher.parent, home):
        errors.append(f"Launcher: {paths.launcher} must be inside the home directory")
    if paths.launcher.exists() and paths.launcher.is_dir():
        errors.append(f"Launcher: {paths.launcher} is a directory")

    for label, directory in (
        ("XDG data", paths.data_home),
        ("XDG state", paths.state_home),
        ("XDG cache", paths.cache_home),
    ):
        if not is_within(directory, home) or directory.resolve(strict=False) == home.resolve(strict=False):
            errors.append(f"{label}: refusing to use {directory} outside the home directory")

    if not is_within(paths.desktop_file, paths.data_home):
        errors.append(f"Desktop file: {paths.desktop_file} is outside {paths.data_home}")
    if not is_within(paths.icon_file, paths.data_home):
        errors.append(f"Icon: {paths.icon_file} is outside {paths.data_home}")
    errors += validate_managed_root(
        paths.build_cache, home, t("build cache", "Build-Cache")
    )

    if any(_has_control_chars(str(p)) for p in paths.owned_path_candidates()):
        errors.append("One of the installation paths contains control characters")

    distinct = [
        paths.base_dir,
        paths.app_dir,
        paths.venv_dir,
        paths.work_dir,
        paths.template_dir,
        paths.openems_prefix,
        paths.state_dir,
        paths.launcher,
        paths.desktop_file,
        paths.icon_file,
    ]
    resolved = [str(_resolved(item)) for item in distinct]
    if len(set(resolved)) != len(resolved):
        errors.append("Installation paths overlap; choose distinct directories")

    return errors


def validate_for_removal(
    path: Path | str,
    *,
    owned_paths: list[str],
    home: Path | str,
) -> list[str]:
    """Verify that *path* was created by us and is safe to delete."""
    errors: list[str] = []
    try:
        resolved = _resolved(path)
    except (OSError, ValueError) as exc:
        return [f"invalid path {path}: {exc}"]

    owned = {str(_resolved(item)) for item in owned_paths}
    if str(resolved) not in owned:
        return [f"refusing to remove unowned path: {resolved}"]

    if str(resolved) in POSIX_FORBIDDEN:
        errors.append(f"refusing protected system path: {resolved}")
    if resolved == _resolved(home):
        errors.append("refusing to remove the home directory")
    if not is_within(resolved, home):
        errors.append(f"path is outside the home directory: {resolved}")
    try:
        if os.path.ismount(resolved):
            errors.append(f"refusing to remove a mount point: {resolved}")
        elif resolved.is_dir() and _has_nested_mount(resolved):
            errors.append(f"refusing to remove a directory containing a mount point: {resolved}")
    except OSError:
        pass
    return errors


def _has_nested_mount(path: Path) -> bool:
    """Detect a mount below *path* before a recursive delete crosses it."""
    try:
        for root, dirs, _files in os.walk(path, followlinks=False):
            for name in dirs:
                candidate = Path(root) / name
                try:
                    if candidate.is_symlink():
                        continue
                    if os.path.ismount(candidate):
                        return True
                except OSError:
                    continue
    except OSError:
        return False
    return False


def path_kind(path: Path | str) -> str:
    candidate = Path(path)
    if not candidate.exists() and not candidate.is_symlink():
        return "missing"
    if candidate.is_symlink():
        return "symlink"
    if candidate.is_file():
        return "file"
    if candidate.is_dir():
        return "dir"
    return "other"


def is_empty_dir(path: Path | str) -> bool:
    candidate = Path(path)
    try:
        return candidate.is_dir() and not any(candidate.iterdir())
    except OSError:
        return False


def path_size(path: Path | str) -> int:
    """Recursive size in bytes, without following symlinks."""
    candidate = Path(path)
    try:
        if candidate.is_symlink():
            return candidate.lstat().st_size
        if candidate.is_file():
            return candidate.stat().st_size
        total = 0
        for root, dirs, files in os.walk(candidate, followlinks=False):
            for name in files:
                try:
                    total += (Path(root) / name).lstat().st_size
                except OSError:
                    continue
        return total
    except OSError:
        return 0


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


def backup_path(path: Path | str, stamp: str | None = None) -> Path:
    """A sibling backup name that does not exist yet."""
    candidate = Path(path)
    stamp = stamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = candidate.with_name(f"{candidate.name}.backup-{stamp}")
    counter = 1
    while backup.exists() or backup.is_symlink():
        backup = candidate.with_name(f"{candidate.name}.backup-{stamp}-{counter}")
        counter += 1
    return backup


def move_aside(path: Path | str) -> Path:
    """Rename a foreign path instead of deleting it; returns the new path."""
    source = Path(path)
    target = backup_path(source)
    if target.parent != source.parent:
        raise SafetyError(f"backup target is not next to the source: {target}")
    source.rename(target)
    return target


def remove_path(path: Path | str, *, owned_paths: list[str], home: Path | str) -> None:
    """Remove one owned path after all safety checks passed."""
    candidate = Path(path)
    errors = validate_for_removal(candidate, owned_paths=owned_paths, home=home)
    if errors:
        raise SafetyError("; ".join(errors))
    if not candidate.exists() and not candidate.is_symlink():
        return
    if candidate.is_symlink():
        candidate.unlink()
    elif candidate.is_dir():
        shutil.rmtree(candidate)
    else:
        candidate.unlink()


@dataclass(frozen=True)
class RemovalCandidate:
    path: Path
    kind: str
    size: int
    label: str

    @property
    def size_text(self) -> str:
        return human_size(self.size)


def removal_candidates(paths: list[Path], labels: dict[str, str] | None = None) -> list[RemovalCandidate]:
    labels = labels or {}
    result: list[RemovalCandidate] = []
    for path in paths:
        key = str(path)
        if path.exists() or path.is_symlink():
            result.append(
                RemovalCandidate(
                    path=path,
                    kind=path_kind(path),
                    size=path_size(path),
                    label=labels.get(key, path.name),
                )
            )
    return result
