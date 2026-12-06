from __future__ import annotations

import json
from pathlib import Path

from vio_installer import installer as installer_module
from vio_installer.installer import Installer
from vio_installer.manifest import ManifestStore
from vio_installer.model import InstallConfig, InstallPaths, OsInfo, PythonInfo
from vio_installer.runner import CommandResult
from vio_installer.ui import Console


class FakeRunner:
    def __init__(self, console):
        self.console = console
        self.log_path = Path("fake-runner.log")
        self.runs = []

    def query(self, args, **kwargs):
        return CommandResult(tuple(str(a) for a in args), 0, "", "", 0)

    def run(self, args, **kwargs):
        self.runs.append(([str(a) for a in args], kwargs))
        return CommandResult(tuple(str(a) for a in args), 0, "", "", 0)


def _installer(tmp_path):
    paths = InstallPaths.defaults(home=tmp_path)
    console = Console(assume_yes=True, dry_run=False, color=False)
    return Installer(
        InstallConfig(action="install", assume_yes=True),
        console,
        paths,
        ManifestStore(paths.state_dir),
        FakeRunner(console),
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
        python_info=PythonInfo(
            path=Path("/usr/bin/python3"),
            version=(3, 12, 3),
            version_text="3.12.3",
            supported=True,
            has_venv=True,
            has_ensurepip=True,
        ),
    )


def test_configure_application_preserves_user_settings(tmp_path, monkeypatch):
    inst = _installer(tmp_path)
    inst._ensure_manifest(["git"])
    inst.paths.app_dir.mkdir(parents=True)
    inst.preserved_settings = {
        "field_viewer_fps": 7,
        "freecad_cmd": "C:\\old\\FreeCADCmd.exe",
        "custom_future_key": True,
    }
    monkeypatch.setattr(installer_module, "detect_freecad", lambda: (None, None))

    inst._configure_application()

    data = json.loads((inst.paths.app_dir / "app_settings.json").read_text(encoding="utf-8"))
    assert data["field_viewer_fps"] == 7
    assert data["custom_future_key"] is True
    assert "freecad_cmd" not in data
    assert data["openems_root"] == str(inst.paths.openems_prefix)
    assert data["simulation_python"] == str(inst.paths.venv_dir / "bin" / "python")
    assert data["work_dir"] == str(inst.paths.work_dir)
    assert data["template_dir"] == str(inst.paths.template_dir)


def test_launcher_and_desktop_are_managed(tmp_path, monkeypatch):
    inst = _installer(tmp_path)
    inst._ensure_manifest(["git"])
    icons = inst.paths.app_dir / "assets"
    icons.mkdir(parents=True)
    (icons / "app_icon.png").write_bytes(b"png")
    monkeypatch.setattr(installer_module, "detect_freecad", lambda: (None, None))
    monkeypatch.setattr(installer_module.shutil, "which", lambda name: None)

    inst._configure_application()
    inst._create_launcher()

    launcher = inst.paths.launcher.read_text(encoding="utf-8")
    assert "managed by visualopenems-installer" in launcher
    assert str(inst.paths.app_dir) in launcher
    assert 'exec "$VENV/bin/python" "$APP_DIR/main.py"' in launcher
    assert str(inst.paths.openems_prefix) in launcher

    desktop = inst.paths.desktop_file.read_text(encoding="utf-8")
    assert "Name=VisualopenEMS" in desktop
    assert "X-VisualOpenEMS-Installer=true" in desktop
    assert f'Exec="{inst.paths.launcher}" %f' in desktop

    assert str(inst.paths.launcher) in inst.manifest.owned_paths
    assert inst.paths.icon_file.is_file()
