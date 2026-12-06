"""Read-only detection of the Linux distribution and required tools."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .model import OsInfo, PythonInfo


class DetectionError(RuntimeError):
    """A required detection step could not be completed."""


def parse_os_release_text(text: str) -> dict[str, str]:
    """Parse the shell-like /etc/os-release format without evaluating it."""
    data: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if key:
            data[key] = value
    return data


def parse_version(text: str) -> tuple[int, ...]:
    """Turn "24.04" or "24.04.1" into a comparable tuple; empty -> ()."""
    parts: list[int] = []
    for chunk in str(text or "").replace("-", ".").split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def _version_at_least(version: tuple[int, ...], wanted: tuple[int, ...]) -> bool:
    if not version:
        return False
    size = max(len(version), len(wanted))
    left = tuple(version) + (0,) * (size - len(version))
    right = tuple(wanted) + (0,) * (size - len(wanted))
    return left >= right


def detect_os(release_path: Path | str = Path("/etc/os-release")) -> OsInfo:
    """Classify the distribution and whether this installer supports it."""
    path = Path(release_path)
    if not path.is_file():
        raise DetectionError(f"{path} not found; cannot identify the distribution")
    try:
        data = parse_os_release_text(path.read_text(encoding="utf-8", errors="replace"))
    except OSError as exc:
        raise DetectionError(f"cannot read {path}: {exc}") from exc

    os_id = data.get("ID", "").strip().lower()
    id_like = tuple(
        part.strip().lower()
        for part in data.get("ID_LIKE", "").replace(",", " ").split()
        if part.strip()
    )
    version_id = data.get("VERSION_ID", "").strip()
    version = parse_version(version_id)
    apt_available = bool(shutil.which("apt-get"))
    warnings: list[str] = []

    if os_id == "ubuntu":
        family = "ubuntu"
        supported = apt_available
        if version and not _version_at_least(version, (23, 4)):
            warnings.append(
                f"Ubuntu {version_id} is older than the target range (23.04+); "
                "the installation can still work but is not the primary target."
            )
        if version and _version_at_least(version, (23, 4)) and not _version_at_least(version, (24, 4)):
            warnings.append(
                f"Ubuntu {version_id} is end-of-life; its apt repositories may "
                "have moved to old-releases.ubuntu.com."
            )
        if version and _version_at_least(version, (25, 4)):
            warnings.append(
                "Ubuntu 25.04+ uses Python 3.13 or newer. VisualopenEMS is "
                "validated with Python 3.10-3.12; continue only after reviewing "
                "the Python check."
            )
    elif os_id == "debian":
        family = "debian"
        supported = apt_available
        if version and not _version_at_least(version, (12,)):
            warnings.append(
                f"Debian {version_id} is older than Debian 12; continue at your own risk."
            )
    elif "ubuntu" in id_like:
        family = "ubuntu-like"
        supported = apt_available
        warnings.append(
            f"{data.get('PRETTY_NAME', os_id or 'this derivative')} is not "
            "Ubuntu itself. The apt paths are compatible, but the exact "
            "package versions may differ."
        )
    elif "debian" in id_like:
        family = "debian-like"
        supported = apt_available
        warnings.append(
            f"{data.get('PRETTY_NAME', os_id or 'this derivative')} is not "
            "Debian itself; package versions may differ."
        )
    else:
        family = "other"
        supported = False
        if apt_available:
            warnings.append(
                f"Distribution '{os_id or 'unknown'}' is not Ubuntu/Debian. "
                "apt is present, but the package selection was not tested."
            )

    if not apt_available:
        warnings.append("apt-get was not found; this installer only supports apt systems.")
    if family in {"ubuntu", "ubuntu-like", "debian", "debian-like"} and not version:
        warnings.append("Could not parse VERSION_ID; package selection may be imprecise.")

    return OsInfo(
        id=os_id,
        id_like=id_like,
        version_id=version_id,
        version_codename=data.get("VERSION_CODENAME", ""),
        pretty_name=data.get("PRETTY_NAME", data.get("NAME", "")),
        family=family,
        supported=supported,
        apt_available=apt_available,
        warnings=tuple(warnings),
    )


def detect_python(requested: str | None = None) -> PythonInfo:
    """Inspect the interpreter that will create the application venv."""
    candidate = Path(requested).expanduser() if requested else Path(sys.executable)
    if not candidate.is_file():
        raise DetectionError(f"Python interpreter not found: {candidate}")

    probe = r"""
import json, sys
try:
    import venv
    has_venv = True
except Exception:
    has_venv = False
try:
    import ensurepip
    has_ensurepip = True
except Exception:
    has_ensurepip = False
print(json.dumps({
    "major": sys.version_info[0],
    "minor": sys.version_info[1],
    "micro": sys.version_info[2],
    "has_venv": has_venv,
    "has_ensurepip": has_ensurepip,
}))
"""
    try:
        proc = subprocess.run(
            [str(candidate), "-c", probe],
            capture_output=True,
            text=True,
            timeout=20,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise DetectionError(f"cannot execute {candidate}: {exc}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise DetectionError(f"{candidate} failed the Python probe: {detail}")
    try:
        info = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise DetectionError(f"unexpected Python probe output from {candidate}") from exc

    version = (int(info["major"]), int(info["minor"]), int(info["micro"]))
    warnings: list[str] = []
    supported = (3, 10) <= version[:2] < (3, 15)
    if version[:2] >= (3, 13):
        warnings.append(
            "Python 3.13+ is outside the validated VisualopenEMS range "
            "(3.10-3.12). The openEMS Python bindings may fail to build; "
            "if so, use Python 3.12 for the venv."
        )
    if version[:2] < (3, 10):
        warnings.append("Python 3.10 or newer is required.")

    return PythonInfo(
        path=candidate,
        version=version,
        version_text=".".join(str(part) for part in version),
        supported=supported,
        has_venv=bool(info.get("has_venv")),
        has_ensurepip=bool(info.get("has_ensurepip")),
        warnings=tuple(warnings),
    )


def detect_freecad() -> tuple[Path | None, Path | None]:
    """Find FreeCADCmd and the FreeCAD GUI without importing anything."""
    cmd = shutil.which("FreeCADCmd") or shutil.which("freecadcmd")
    gui = shutil.which("FreeCAD") or shutil.which("freecad")
    return (Path(cmd) if cmd else None, Path(gui) if gui else None)


def detect_ffmpeg() -> Path | None:
    found = shutil.which("ffmpeg")
    return Path(found) if found else None


def disk_free_gb(path: Path | str) -> float:
    """Free space on the filesystem containing *path*."""
    candidate = Path(path).expanduser()
    while not candidate.exists() and candidate != candidate.parent:
        candidate = candidate.parent
    try:
        usage = shutil.disk_usage(candidate)
    except OSError as exc:
        raise DetectionError(f"cannot read disk space for {candidate}: {exc}") from exc
    return usage.free / (1024**3)


def apt_lists_age_hours(lists_dir: Path | str = Path("/var/lib/apt/lists")) -> float:
    """Age of the apt package index, in hours (large value when missing)."""
    path = Path(lists_dir)
    try:
        newest = max(
            (entry.stat().st_mtime for entry in path.iterdir() if entry.is_file()),
            default=0.0,
        )
    except OSError:
        return 9999.0
    return (time.time() - newest) / 3600 if newest else 9999.0


def apt_lock_busy() -> bool:
    """Best-effort check for another apt/dpkg process."""
    pgrep = shutil.which("pgrep")
    if not pgrep:
        return False
    for name in ("apt", "apt-get", "dpkg", "unattended-upgr"):
        try:
            proc = subprocess.run(
                [pgrep, "-x", name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0:
            return True
    return False


def is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0


def sudo_available() -> bool:
    return bool(shutil.which("sudo"))


def has_display() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
