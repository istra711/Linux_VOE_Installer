from __future__ import annotations

from pathlib import Path

from vio_installer import apt
from vio_installer.model import InstallConfig, PythonInfo
from vio_installer.runner import CommandResult


class FakeConsole:
    def __init__(self):
        self.lines = []

    def info(self, text):
        self.lines.append(text)

    def warning(self, text):
        self.lines.append("WARN " + text)


class FakeRunner:
    def __init__(self, *, installed=(), available=()):
        self.installed = set(installed)
        self.available = set(available)
        self.runs = []
        self.queries = []

    def query(self, args, **kwargs):
        command = [str(item) for item in args]
        self.queries.append(command)
        if command[:2] == ["dpkg-query", "-W"]:
            package = command[-1]
            if package in self.installed:
                return CommandResult(tuple(command), 0, "install ok installed", "", 0)
            return CommandResult(tuple(command), 1, "", "not installed", 0)
        if command[:2] == ["apt-cache", "show"]:
            package = command[-1]
            if package in self.available:
                return CommandResult(tuple(command), 0, "Package: x\n", "", 0)
            return CommandResult(tuple(command), 100, "", "not found", 0)
        return CommandResult(tuple(command), 0, "", "", 0)

    def run(self, args, **kwargs):
        self.runs.append(([str(item) for item in args], kwargs))
        return CommandResult(tuple(str(item) for item in args), 0, "", "", 0)


def _python() -> PythonInfo:
    return PythonInfo(
        path=Path("/usr/bin/python3"),
        version=(3, 12, 3),
        version_text="3.12.3",
        supported=True,
        has_venv=True,
        has_ensurepip=True,
    )


def test_plan_contains_gui_and_openems_dependencies():
    packages = apt.build_package_plan(InstallConfig(), _python())
    assert "git" in packages
    assert "python3-venv" in packages
    assert "libxcb-cursor0" in packages
    assert "build-essential" in packages
    assert "libvtk9-dev" in packages
    assert "libvtk9-qt-dev" in packages
    assert "ffmpeg" in packages
    assert "freecad" not in packages


def test_plan_can_skip_openems_and_optional_tools():
    packages = apt.build_package_plan(
        InstallConfig(no_openems=True, ffmpeg=False, freecad=False), _python()
    )
    assert "libvtk9-dev" not in packages
    assert "build-essential" not in packages
    assert "ffmpeg" not in packages
    assert "freecad" not in packages


def test_plan_adds_freecad_when_requested():
    packages = apt.build_package_plan(InstallConfig(freecad=True), _python())
    assert "freecad" in packages


def test_missing_packages():
    runner = FakeRunner(installed={"git", "python3"})
    assert apt.missing_packages(runner, ["git", "python3", "cmake"]) == ["cmake"]


def test_alternative_installed_satisfies_spec():
    runner = FakeRunner(installed={"libglib2.0-0t64"})
    spec = "libglib2.0-0t64|libglib2.0-0"
    assert apt.package_installed(runner, spec)
    assert apt.missing_packages(runner, [spec]) == []


def test_alternative_chooses_available_package():
    runner = FakeRunner(available={"libglib2.0-0t64"})
    spec = "libglib2.0-0t64|libglib2.0-0"
    available, unavailable = apt.resolve_optional_packages(
        runner, [spec], optional=set()
    )
    assert available == ["libglib2.0-0t64"]
    assert unavailable == []


def test_alternative_installed_is_not_installed_again():
    runner = FakeRunner(installed={"libglib2.0-0t64"})
    spec = "libglib2.0-0t64|libglib2.0-0"
    available, unavailable = apt.resolve_optional_packages(
        runner, [spec], optional=set()
    )
    assert available == []
    assert unavailable == []


def test_optional_packages_are_dropped_when_unavailable():
    runner = FakeRunner(available={"cmake"})
    available, unavailable = apt.resolve_optional_packages(
        runner,
        ["cmake", "qt6-5compat-dev"],
        optional={"qt6-5compat-dev"},
    )
    assert available == ["cmake"]
    assert unavailable == []


def test_required_package_is_reported_when_unavailable():
    runner = FakeRunner(available={})
    available, unavailable = apt.resolve_optional_packages(
        runner,
        ["cmake", "qt6-5compat-dev"],
        optional={"qt6-5compat-dev"},
    )
    assert available == []
    assert unavailable == ["cmake"]


def test_apt_install_never_upgrades_or_removes():
    runner = FakeRunner()
    console = FakeConsole()
    apt.apt_install(runner, console, ["cmake", "git"])
    assert len(runner.runs) == 1
    command, kwargs = runner.runs[0]
    assert "install" in command
    assert "--no-remove" in command
    assert "--no-upgrade" in command
    assert "remove" not in command
    assert "upgrade" not in command
    assert kwargs.get("sudo") is True


def test_apt_update_does_not_upgrade_packages():
    runner = FakeRunner()
    console = FakeConsole()
    apt.apt_update(runner, console)
    command, kwargs = runner.runs[0]
    assert command == ["apt-get", "update", "-q"]
    assert "upgrade" not in command
    assert kwargs.get("sudo") is True
