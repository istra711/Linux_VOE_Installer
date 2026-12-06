from __future__ import annotations

from pathlib import Path

from vio_installer.installer import Installer
from vio_installer.manifest import ManifestStore, marker_ok, write_marker
from vio_installer.model import InstallConfig, InstallPaths, Manifest, OsInfo
from vio_installer.runner import CommandResult
from vio_installer.ui import Console


class FakeRunner:
    def __init__(self):
        self.log_path = Path("fake.log")

    def query(self, args, **kwargs):
        return CommandResult(tuple(str(a) for a in args), 0, "", "", 0)


def test_reinstall_removes_app_but_keeps_work_and_base_marker(tmp_path):
    paths = InstallPaths.defaults(home=tmp_path)
    store = ManifestStore(paths.state_dir)
    manifest = Manifest(
        installer_version="0.1.0",
        status="installed",
        base_dir=str(paths.base_dir),
        app_dir=str(paths.app_dir),
        venv_dir=str(paths.venv_dir),
        work_dir=str(paths.work_dir),
        template_dir=str(paths.template_dir),
        launcher=str(paths.launcher),
        desktop_file=str(paths.desktop_file),
        icon_file=str(paths.icon_file),
        visualopenems_ref="v0.14.0",
    )
    for path in (paths.app_dir, paths.venv_dir):
        path.mkdir(parents=True)
        write_marker(path, kind="app" if path == paths.app_dir else "venv", state_file=store.path, version="0.1.0")
    write_marker(paths.base_dir, kind="base", state_file=store.path, version="0.1.0")
    paths.work_dir.mkdir(parents=True)
    (paths.work_dir / "project.json").write_text("{}", encoding="utf-8")
    for path in (paths.app_dir, paths.venv_dir, paths.launcher, paths.desktop_file, paths.icon_file):
        manifest.add_owned(path)
    store.save(manifest)

    console = Console(assume_yes=True, dry_run=False, color=False)
    inst = Installer(
        InstallConfig(action="reinstall", assume_yes=True),
        console,
        paths,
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
    inst.manifest = manifest

    inst._handle_existing_install()

    assert not paths.app_dir.exists()
    assert not paths.venv_dir.exists()
    assert (paths.work_dir / "project.json").is_file()
    assert paths.base_dir.is_dir()
    assert marker_ok(paths.base_dir, kind="base")
    assert inst.manifest is None
