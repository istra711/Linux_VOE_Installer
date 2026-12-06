"""apt package planning.  This module never upgrades or removes packages."""

from __future__ import annotations

from .detect import apt_lists_age_hours
from .i18n import t
from .model import InstallConfig, PythonInfo
from .runner import CommandRunner
from .ui import Console

APT_UPDATE_MAX_AGE_HOURS = 24.0

GUI_RUNTIME_PACKAGES = [
    "libgl1",
    # Ubuntu 24.04 / Mint 22 renamed this package during the t64 transition.
    "libglib2.0-0t64|libglib2.0-0",
    "libegl1",
    "libxkbcommon-x11-0",
    "libxcb-cursor0",
    "libxcb-xinerama0",
    "libxcb-icccm4",
    "libxcb-image0",
    "libxcb-keysyms1",
    "libxcb-randr0",
    "libxcb-render-util0",
    "libxcb-shape0",
    "libx11-xcb1",
    "libdbus-1-3",
    "libfontconfig1",
]

OPENEMS_BUILD_PACKAGES = [
    "build-essential",
    "cmake",
    "libhdf5-dev",
    "libtinyxml-dev",
    "libboost-all-dev",
    "libcgal-dev",
    "zlib1g-dev",
    "libvtk9-dev",
    "libvtk9-qt-dev",
    "qtbase5-dev",
]

# Packages that improve the build but are allowed to be missing on a
# distribution that does not carry them.  pip inside the venv can still
# provide the Python-side build tools.
OPTIONAL_OPENEMS_PACKAGES = [
    "qt6-5compat-dev",
    "cython3",
    "python3-setuptools-scm",
    "python3-numpy",
    "python3-h5py",
    "python3-matplotlib",
]


def build_package_plan(config: InstallConfig, python: PythonInfo) -> list[str]:
    """All apt packages requested by this installation, in stable order."""
    packages: list[str] = [
        "ca-certificates",
        "git",
        "python3",
        "python3-venv",
        "python3-pip",
        "python3-setuptools",
    ]
    if not config.no_openems:
        packages += OPENEMS_BUILD_PACKAGES
        packages += ["python3-dev"]
        versioned = f"python3.{python.version[1]}"
        if python.path.name not in {"python3", "python"}:
            packages += [f"{versioned}-dev", f"{versioned}-venv"]
    packages += GUI_RUNTIME_PACKAGES
    if config.ffmpeg is not False:
        packages += ["ffmpeg"]
    if config.freecad is True:
        packages += ["freecad"]
    # Keep the order deterministic while removing duplicates.
    return list(dict.fromkeys(packages))


def _alternatives(spec: str) -> list[str]:
    """A package spec may be ``preferred|fallback`` (e.g. t64 transitions)."""
    return [part.strip() for part in str(spec).split("|") if part.strip()]


def _status_installed(runner: CommandRunner, package: str) -> bool:
    result = runner.query(
        ["dpkg-query", "-W", "-f=${Status}", package],
        timeout=15,
    )
    return result.returncode == 0 and "install ok installed" in result.stdout


def package_installed(runner: CommandRunner, package: str) -> bool:
    return any(_status_installed(runner, name) for name in _alternatives(package))


def missing_packages(runner: CommandRunner, packages: list[str]) -> list[str]:
    if not packages:
        return []
    return [package for package in packages if not package_installed(runner, package)]


def _single_available(runner: CommandRunner, package: str) -> bool:
    result = runner.query(["apt-cache", "show", package], timeout=20)
    return result.returncode == 0 and bool(result.stdout.strip())


def package_available(runner: CommandRunner, package: str) -> bool:
    return any(_single_available(runner, name) for name in _alternatives(package))


def resolve_optional_packages(
    runner: CommandRunner,
    packages: list[str],
    *,
    optional: set[str],
) -> tuple[list[str], list[str]]:
    """Resolve package specs to concrete packages that still need installing.

    Alternatives separated by ``|`` are tried in order.  Already installed
    specs are skipped, so an installed package that is no longer present in
    the current apt index cannot block the installation.  Optional specs that
    the distribution does not carry are silently dropped; required specs are
    returned in the second list so the caller can abort with a useful message.
    """
    available: list[str] = []
    unavailable: list[str] = []
    for spec in packages:
        if package_installed(runner, spec):
            continue
        chosen = next(
            (name for name in _alternatives(spec) if _single_available(runner, name)),
            None,
        )
        if chosen is not None:
            available.append(chosen)
        elif spec not in optional:
            unavailable.append(spec)
    return available, unavailable


def apt_update(runner: CommandRunner, console: Console) -> None:
    console.info(
        t(
            "Updating apt package lists (no upgrade of installed packages) ...",
            "Aktualisiere die apt-Paketlisten (kein Upgrade installierter Pakete) ...",
        )
    )
    runner.run(
        ["apt-get", "update", "-q"],
        sudo=True,
        stream=True,
        echo=True,
        timeout=600,
        description="apt-get update",
    )


def apt_install(runner: CommandRunner, console: Console, packages: list[str]) -> None:
    if not packages:
        return
    console.info(
        t(
            "Installing missing system packages (no removal, no upgrade) ...",
            "Installiere fehlende Systempakete (ohne Removal, ohne Upgrade) ...",
        )
    )
    command = [
        "env",
        "DEBIAN_FRONTEND=noninteractive",
        "apt-get",
        "install",
        "-y",
        "--no-remove",
        "--no-upgrade",
        "-o",
        "Dpkg::Options::=--force-confdef",
        "-o",
        "Dpkg::Options::=--force-confold",
        *packages,
    ]
    runner.run(
        command,
        sudo=True,
        stream=True,
        echo=True,
        timeout=1800,
        description="apt-get install",
    )


def apt_lists_are_stale() -> bool:
    return apt_lists_age_hours() > APT_UPDATE_MAX_AGE_HOURS


def verify_packages(runner: CommandRunner, packages: list[str]) -> list[str]:
    """Return packages that are still missing after an install."""
    return missing_packages(runner, packages)
