from __future__ import annotations

from pathlib import Path

from vio_installer import installer as installer_module
from vio_installer.installer import Installer
from vio_installer.manifest import ManifestStore, write_marker
from vio_installer.model import (
    InstallConfig,
    InstallPaths,
    Manifest,
    OsInfo,
    PythonInfo,
)
from vio_installer.ui import Console


class FakeRunner:
    def __init__(self, console):
        self.console = console
        self.log_path = Path("fake-runner.log")

    def query(self, args, **kwargs):
        return __import__("vio_installer.runner", fromlist=["CommandResult"]).CommandResult(
            tuple(str(a) for a in args), 0, "", "", 0
        )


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


def test_uninstall_removes_only_manifest_paths(tmp_path, monkeypatch):
    monkeypatch.setattr(installer_module.sys, "platform", "linux")
    monkeypatch.setattr(installer_module, "is_root", lambda: False)
    paths = InstallPaths.defaults(home=tmp_path)
    store = ManifestStore(paths.state_dir)
    console = Console(assume_yes=True, dry_run=False, color=False)
    runner = FakeRunner(console)
    inst = Installer(
        InstallConfig(action="uninstall", assume_yes=True),
        console,
        paths,
        store,
        runner,
        os_info=_os_info(),
        python_info=_python_info(),
    )

    paths.app_dir.mkdir(parents=True)
    paths.venv_dir.mkdir(parents=True)
    paths.openems_prefix.mkdir(parents=True)
    paths.launcher.parent.mkdir(parents=True)
    paths.desktop_file.parent.mkdir(parents=True)
    paths.icon_file.parent.mkdir(parents=True)
    write_marker(paths.base_dir, kind="base", state_file=store.path, version="0.1.0")
    write_marker(paths.app_dir, kind="app", state_file=store.path, version="0.1.0")
    write_marker(paths.venv_dir, kind="venv", state_file=store.path, version="0.1.0")
    write_marker(paths.openems_prefix, kind="openems", state_file=store.path, version="0.1.0")
    paths.launcher.write_text("#!/bin/sh\n# managed by visualopenems-installer\n", encoding="utf-8")
    paths.desktop_file.write_text("X-VisualOpenEMS-Installer=true\n", encoding="utf-8")
    paths.icon_file.write_bytes(b"png")

    # User data must survive.
    paths.work_dir.mkdir(parents=True)
    (paths.work_dir / "project.json").write_text("{}", encoding="utf-8")

    manifest = Manifest(
        installer_version="0.1.0",
        status="installed",
        base_dir=str(paths.base_dir),
        app_dir=str(paths.app_dir),
        venv_dir=str(paths.venv_dir),
        work_dir=str(paths.work_dir),
        template_dir=str(paths.template_dir),
        openems_prefix=str(paths.openems_prefix),
        launcher=str(paths.launcher),
        desktop_file=str(paths.desktop_file),
        icon_file=str(paths.icon_file),
        visualopenems_ref="v0.14.0",
        openems_ref="v0.37.0",
    )
    for path in (
        paths.app_dir,
        paths.venv_dir,
        paths.openems_prefix,
        paths.launcher,
        paths.desktop_file,
        paths.icon_file,
    ):
        manifest.add_owned(path)
    manifest.add_data(paths.work_dir)
    manifest.add_data(paths.template_dir)
    store.save(manifest)

    assert inst.run() == 0
    assert not paths.app_dir.exists()
    assert not paths.venv_dir.exists()
    assert not paths.openems_prefix.exists()
    assert not paths.launcher.exists()
    assert not paths.desktop_file.exists()
    assert not paths.icon_file.exists()
    assert not store.path.exists()
    assert (paths.work_dir / "project.json").is_file()
