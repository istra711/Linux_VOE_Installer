from __future__ import annotations

from pathlib import Path

from vio_installer import installer as installer_module
from vio_installer.installer import Installer
from vio_installer.manifest import ManifestStore, write_marker
from vio_installer.model import InstallConfig, InstallPaths, Manifest, OsInfo
from vio_installer.runner import CommandResult
from vio_installer.ui import Console


class FakeRunner:
    def __init__(self):
        self.log_path = Path("fake.log")

    def query(self, args, **kwargs):
        return CommandResult(tuple(str(a) for a in args), 0, "", "", 0)


def test_uninstall_uses_manifest_paths_not_cli_defaults(tmp_path, monkeypatch):
    monkeypatch.setattr(installer_module.sys, "platform", "linux")
    monkeypatch.setattr(installer_module, "is_root", lambda: False)
    default_paths = InstallPaths.defaults(home=tmp_path)
    custom_base = tmp_path / "custom-base"
    custom_prefix = tmp_path / "custom-prefix"
    manifest = Manifest(
        installer_version="0.1.0",
        status="installed",
        base_dir=str(custom_base),
        app_dir=str(custom_base / "app"),
        venv_dir=str(custom_base / "venv"),
        work_dir=str(custom_base / "work"),
        template_dir=str(custom_base / "templates"),
        openems_prefix=str(custom_prefix),
        launcher=str(default_paths.launcher),
        desktop_file=str(default_paths.desktop_file),
        icon_file=str(default_paths.icon_file),
        visualopenems_ref="v0.14.0",
        openems_ref="v0.37.0",
    )
    for path in (
        custom_base / "app",
        custom_base / "venv",
        custom_prefix,
        default_paths.launcher,
        default_paths.desktop_file,
        default_paths.icon_file,
    ):
        manifest.add_owned(path)

    for path in (custom_base / "app", custom_base / "venv", custom_prefix):
        path.mkdir(parents=True)
        write_marker(
            path,
            kind="app" if path.name == "app" else "openems" if path == custom_prefix else "venv",
            state_file=default_paths.state_dir / "state.json",
            version="0.1.0",
        )
    write_marker(
        custom_base,
        kind="base",
        state_file=default_paths.state_dir / "state.json",
        version="0.1.0",
    )
    default_paths.launcher.parent.mkdir(parents=True)
    default_paths.launcher.write_text(
        "#!/bin/sh\n# managed by visualopenems-installer\n", encoding="utf-8"
    )
    default_paths.desktop_file.parent.mkdir(parents=True)
    default_paths.desktop_file.write_text("X-VisualOpenEMS-Installer=true\n", encoding="utf-8")
    default_paths.icon_file.parent.mkdir(parents=True)
    default_paths.icon_file.write_bytes(b"png")
    store = ManifestStore(default_paths.state_dir)
    store.save(manifest)

    inst = Installer(
        InstallConfig(action="uninstall", assume_yes=True),
        Console(assume_yes=True, dry_run=False, color=False),
        default_paths,
        store,
        FakeRunner(),
        os_info=OsInfo(
            id="ubuntu",
            id_like=("debian",),
            version_id="24.04",
            version_codename="noble",
            pretty_name="Ubuntu 24.04",
            family="ubuntu",
            supported=True,
            apt_available=True,
        ),
    )

    assert inst.run() == 0
    assert not (custom_base / "app").exists()
    assert not (custom_base / "venv").exists()
    assert not custom_prefix.exists()
    assert not default_paths.launcher.exists()
