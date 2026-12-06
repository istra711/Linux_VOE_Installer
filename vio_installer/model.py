"""Data model shared by detection, planning, installation and uninstall."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
MARKER_FILENAME = ".visualopenems-installer.json"
MANAGED_BY = "visualopenems-installer"


def _xdg_dir(variable: str, fallback: Path) -> Path:
    value = os.environ.get(variable, "").strip()
    return Path(value).expanduser() if value else fallback


@dataclass(frozen=True)
class OsInfo:
    """Result of /etc/os-release plus apt availability."""

    id: str
    id_like: tuple[str, ...]
    version_id: str
    version_codename: str
    pretty_name: str
    family: str  # "ubuntu", "debian", "ubuntu-like", "debian-like", "other"
    supported: bool
    apt_available: bool
    warnings: tuple[str, ...] = ()

    @property
    def label(self) -> str:
        name = self.pretty_name or self.id or "Linux"
        return f"{name} ({self.version_id})" if self.version_id else name


@dataclass(frozen=True)
class PythonInfo:
    """Interpreter that will be used to create the application venv."""

    path: Path
    version: tuple[int, int, int]
    version_text: str
    supported: bool
    has_venv: bool
    has_ensurepip: bool
    warnings: tuple[str, ...] = ()

    @property
    def version_short(self) -> str:
        return f"{self.version[0]}.{self.version[1]}"

    @property
    def versioned_packages_supported(self) -> bool:
        return self.version[:2] >= (3, 10)


@dataclass(frozen=True)
class InstallPaths:
    """Every path that belongs to one managed installation."""

    home: Path
    data_home: Path
    state_home: Path
    cache_home: Path
    base_dir: Path
    app_dir: Path
    venv_dir: Path
    work_dir: Path
    template_dir: Path
    state_dir: Path
    log_dir: Path
    launcher: Path
    desktop_file: Path
    icon_file: Path
    openems_prefix: Path
    build_cache: Path

    @classmethod
    def defaults(
        cls,
        home: Path | str | None = None,
        base_dir: Path | str | None = None,
        openems_prefix: Path | str | None = None,
        openems_cache: Path | str | None = None,
    ) -> "InstallPaths":
        home_path = Path(home).expanduser() if home else Path.home()
        data_home = _xdg_dir("XDG_DATA_HOME", home_path / ".local" / "share")
        state_home = _xdg_dir("XDG_STATE_HOME", home_path / ".local" / "state")
        cache_home = _xdg_dir("XDG_CACHE_HOME", home_path / ".cache")

        base = (
            Path(base_dir).expanduser()
            if base_dir
            else data_home / "visualopenems"
        )
        prefix = (
            Path(openems_prefix).expanduser()
            if openems_prefix
            else home_path / ".local" / "opt" / "openEMS-0.37"
        )
        cache = (
            Path(openems_cache).expanduser()
            if openems_cache
            else cache_home / "visualopenems-installer" / "openEMS-Project"
        )
        state = state_home / "visualopenems-installer"
        return cls(
            home=home_path,
            data_home=data_home,
            state_home=state_home,
            cache_home=cache_home,
            base_dir=base,
            app_dir=base / "app",
            venv_dir=base / "venv",
            work_dir=base / "work",
            template_dir=base / "templates",
            state_dir=state,
            log_dir=state / "logs",
            launcher=home_path / ".local" / "bin" / "visualopenems",
            desktop_file=data_home / "applications" / "visualopenems.desktop",
            icon_file=(
                data_home
                / "icons"
                / "hicolor"
                / "256x256"
                / "apps"
                / "visualopenems.png"
            ),
            openems_prefix=prefix,
            build_cache=cache,
        )

    @classmethod
    def from_manifest(
        cls,
        manifest: "Manifest",
        home: Path | str | None = None,
    ) -> "InstallPaths":
        """Rebuild the layout from state so uninstall works with custom paths."""
        defaults = cls.defaults(home=home)
        base = Path(manifest.base_dir) if manifest.base_dir else defaults.base_dir
        openems = (
            Path(manifest.openems_prefix)
            if manifest.openems_prefix
            else defaults.openems_prefix
        )
        cache = (
            Path(manifest.cache_paths[0])
            if manifest.cache_paths
            else defaults.build_cache
        )
        return cls(
            home=defaults.home,
            data_home=defaults.data_home,
            state_home=defaults.state_home,
            cache_home=defaults.cache_home,
            base_dir=base,
            app_dir=Path(manifest.app_dir) if manifest.app_dir else base / "app",
            venv_dir=Path(manifest.venv_dir) if manifest.venv_dir else base / "venv",
            work_dir=Path(manifest.work_dir) if manifest.work_dir else base / "work",
            template_dir=(
                Path(manifest.template_dir)
                if manifest.template_dir
                else base / "templates"
            ),
            state_dir=defaults.state_dir,
            log_dir=defaults.log_dir,
            launcher=(
                Path(manifest.launcher) if manifest.launcher else defaults.launcher
            ),
            desktop_file=(
                Path(manifest.desktop_file)
                if manifest.desktop_file
                else defaults.desktop_file
            ),
            icon_file=(
                Path(manifest.icon_file) if manifest.icon_file else defaults.icon_file
            ),
            openems_prefix=openems,
            build_cache=cache,
        )

    def owned_path_candidates(self) -> list[Path]:
        """Paths that the installer may create and later remove."""
        return [
            self.app_dir,
            self.venv_dir,
            self.launcher,
            self.desktop_file,
            self.icon_file,
            self.openems_prefix,
        ]


@dataclass
class InstallConfig:
    """Everything the CLI can change about the installation."""

    action: str = "install"
    dry_run: bool = False
    assume_yes: bool = False
    verbose: bool = False
    no_apt: bool = False
    no_openems: bool = False
    freecad: bool | None = None
    ffmpeg: bool | None = None
    remove_work: bool = False
    purge_cache: bool = False
    purge: bool = False
    source_repo: str = "https://github.com/istra711/VisualOpenEMS.git"
    source_ref: str = "v0.14.0"
    openems_repo: str = "https://github.com/thliebig/openEMS-Project.git"
    openems_ref: str = "v0.37.0"
    python: str | None = None
    base_dir: str | None = None
    openems_prefix: str | None = None
    openems_cache: str | None = None
    min_free_gb: float = 0.0
    allow_untested_os: bool = False
    allow_untested_python: bool = False
    allow_system_prefix: bool = False
    keep_state: bool = True


@dataclass
class Manifest:
    """State file used to identify and safely remove our own installation."""

    schema: int = SCHEMA_VERSION
    installer_version: str = ""
    status: str = "in-progress"  # in-progress | installed | failed | interrupted
    created_at: str = ""
    updated_at: str = ""
    base_dir: str = ""
    app_dir: str = ""
    venv_dir: str = ""
    work_dir: str = ""
    template_dir: str = ""
    openems_prefix: str | None = None
    launcher: str = ""
    desktop_file: str = ""
    icon_file: str = ""
    visualopenems_ref: str = ""
    openems_ref: str | None = None
    python: str = ""
    owned_paths: list[str] = field(default_factory=list)
    data_paths: list[str] = field(default_factory=list)
    cache_paths: list[str] = field(default_factory=list)
    apt_packages: list[str] = field(default_factory=list)
    versions: dict[str, str] = field(default_factory=dict)
    last_error: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Manifest":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        return cls(**{k: v for k, v in data.items() if k in known})

    def add_owned(self, path: Path | str) -> None:
        text = str(path)
        if text and text not in self.owned_paths:
            self.owned_paths.append(text)

    def add_data(self, path: Path | str) -> None:
        text = str(path)
        if text and text not in self.data_paths:
            self.data_paths.append(text)

    def add_cache(self, path: Path | str) -> None:
        text = str(path)
        if text and text not in self.cache_paths:
            self.cache_paths.append(text)
