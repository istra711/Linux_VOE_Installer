from __future__ import annotations

from pathlib import Path

import pytest

from vio_installer import apt
from vio_installer import installer as installer_module
from vio_installer.installer import Installer
from vio_installer.manifest import ManifestStore
from vio_installer.model import InstallConfig, InstallPaths, OsInfo, PythonInfo
from vio_installer.runner import CommandError, CommandResult
from vio_installer.ui import Console


class FakeRunner:
    def __init__(self):
        self.calls = []
        self.log_path = Path("fake.log")
        self.privilege_command = "sudo"
        self.supports_credential_cache = True

    def query(self, args, **kwargs):
        command = [str(item) for item in args]
        if command[:2] == ["dpkg-query", "-W"]:
            package = command[-1]
            installed = package in {"git", "python3"}
            code = 0 if installed else 1
            return CommandResult(tuple(command), code, "install ok installed" if installed else "", "", 0)
        if command[:2] == ["apt-cache", "show"]:
            return CommandResult(tuple(command), 0, "Package: x\n", "", 0)
        return CommandResult(tuple(command), 0, "", "", 0)

    def run(self, args, **kwargs):
        command = [str(item) for item in args]
        self.calls.append((command, kwargs))
        if "cython3" in command:
            raise CommandError(command, 100, "optional package failed")
        return CommandResult(tuple(command), 0, "", "", 0)


def test_optional_build_package_failure_does_not_abort(tmp_path, monkeypatch):
    paths = InstallPaths.defaults(home=tmp_path)
    console = Console(assume_yes=True, dry_run=False, color=False)
    runner = FakeRunner()
    inst = Installer(
        InstallConfig(action="install", assume_yes=True),
        console,
        paths,
        ManifestStore(paths.state_dir),
        runner,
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
    monkeypatch.setattr(
        installer_module.shutil,
        "which",
        lambda name: "/usr/bin/sudo" if name == "sudo" else None,
    )
    monkeypatch.setattr(installer_module, "apt_lists_are_stale", lambda: False)

    inst._ensure_apt(["git", "python3"])

    assert any("sudo" for _command, kwargs in runner.calls if kwargs.get("sudo"))
    assert any("-v" in command for command, _kwargs in runner.calls)
    # The optional install failed, but no exception escaped.
    assert any("cython3" in command for command, _kwargs in runner.calls)
