from __future__ import annotations

from pathlib import Path

from vio_installer import installer as installer_module
from vio_installer.installer import Installer
from vio_installer.manifest import ManifestStore
from vio_installer.model import (
    InstallConfig,
    InstallPaths,
    Manifest,
    OsInfo,
    PythonInfo,
)
from vio_installer.runner import CommandResult
from vio_installer.ui import Console


class FakeRunner:
    def __init__(self, console):
        self.console = console
        self.log_path = Path("fake-runner.log")
        self.runs = []

    def query(self, args, **kwargs):
        return CommandResult(tuple(str(a) for a in args), 0, "install ok installed", "", 0)

    def run(self, args, **kwargs):
        self.runs.append(([str(a) for a in args], kwargs))
        return CommandResult(tuple(str(a) for a in args), 0, "", "", 0)


def _os_info() -> OsInfo:
    return OsInfo(
        id="ubuntu",
        id_like=("debian",),
        version_id="24.04",
        version_codename="noble",
        pretty_name="Ubuntu 24.04 LTS",
        family="ubuntu",
        supported=True,
        apt_available=True,
    )


def _python_info() -> PythonInfo:
    return PythonInfo(
        path=Path("/usr/bin/python3"),
        version=(3, 12, 3),
        version_text="3.12.3",
        supported=True,
        has_venv=True,
        has_ensurepip=True,
    )


def _installer(tmp_path, monkeypatch, config):
    monkeypatch.setattr(installer_module.sys, "platform", "linux")
    monkeypatch.setattr(installer_module, "is_root", lambda: False)
    monkeypatch.setattr(installer_module, "disk_free_gb", lambda _path: 100.0)
    monkeypatch.setattr(installer_module, "has_display", lambda: True)
    monkeypatch.setattr(installer_module, "apt_lock_busy", lambda: False)
    console = Console(assume_yes=config.assume_yes, dry_run=config.dry_run, color=False)
    paths = InstallPaths.defaults(home=tmp_path)
    store = ManifestStore(paths.state_dir)
    runner = FakeRunner(console)
    return Installer(
        config,
        console,
        paths,
        store,
        runner,
        os_info=_os_info(),
        python_info=_python_info(),
    )


def test_install_dry_run_creates_nothing(tmp_path, monkeypatch):
    config = InstallConfig(action="install", dry_run=True, assume_yes=True)
    inst = _installer(tmp_path, monkeypatch, config)
    assert inst.run() == 0
    assert inst.paths.base_dir.exists() is False
    assert inst.runner.runs == []  # no mutating command was executed


def test_uninstall_dry_run_keeps_owned_file(tmp_path, monkeypatch):
    config = InstallConfig(action="uninstall", dry_run=True, assume_yes=True)
    inst = _installer(tmp_path, monkeypatch, config)
    owned = inst.paths.app_dir / "keep.txt"
    owned.parent.mkdir(parents=True)
    owned.write_text("keep", encoding="utf-8")
    manifest = Manifest(
        installer_version="0.1.0",
        status="installed",
        base_dir=str(inst.paths.base_dir),
        app_dir=str(inst.paths.app_dir),
        venv_dir=str(inst.paths.venv_dir),
        work_dir=str(inst.paths.work_dir),
        template_dir=str(inst.paths.template_dir),
        launcher=str(inst.paths.launcher),
        desktop_file=str(inst.paths.desktop_file),
        icon_file=str(inst.paths.icon_file),
        visualopenems_ref="v0.14.0",
    )
    manifest.add_owned(inst.paths.app_dir)
    inst.store.save(manifest)

    assert inst.run() == 0
    assert owned.exists()
