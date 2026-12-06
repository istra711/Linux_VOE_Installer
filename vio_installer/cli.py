"""Command line entry point for the VisualopenEMS Linux installer."""

from __future__ import annotations

import argparse
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from . import __version__
from .detect import DetectionError
from .installer import Installer, InstallerError
from .manifest import ManifestError, ManifestStore
from .model import InstallConfig, InstallPaths
from .runner import CommandError, CommandRunner
from .safety import SafetyError
from .ui import Console, UserAbort


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _base_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--base-dir",
        help="Installationsordner (Standard: ~/.local/share/visualopenems)",
    )
    parser.add_argument(
        "--openems-prefix",
        help="Zielordner für den openEMS-Build (Standard: ~/.local/opt/openEMS-0.37)",
    )
    parser.add_argument(
        "--openems-cache",
        help="Build-Cache für openEMS-Project",
    )
    parser.add_argument(
        "--python",
        help="Python-Interpreter für das venv (Standard: laufender python3)",
    )
    parser.add_argument(
        "--min-free-gb",
        type=float,
        default=0.0,
        help="Mindestens freier Speicher; 0 = automatisch (12 GB mit openEMS)",
    )
    parser.add_argument(
        "--allow-untested-os",
        action="store_true",
        help="Auch nicht als Ubuntu/Debian erkannte apt-Systeme zulassen",
    )
    parser.add_argument(
        "--allow-untested-python",
        action="store_true",
        help="Python außerhalb des getesteten 3.10-3.14-Bereichs zulassen",
    )
    parser.add_argument("--dry-run", action="store_true", help="Nur prüfen und Plan zeigen")
    parser.add_argument("-y", "--yes", action="store_true", help="Nicht interaktiv bestätigen")
    parser.add_argument("-v", "--verbose", action="store_true", help="Befehle und Ausgaben ausführlich zeigen")
    return parser


def _add_install_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--source-repo",
        default="https://github.com/istra711/VisualOpenEMS.git",
        help="VisualopenEMS-Repository (https)",
    )
    parser.add_argument(
        "--source-ref",
        default="v0.14.0",
        help="VisualopenEMS-Tag/Branch (Standard: v0.14.0)",
    )
    parser.add_argument(
        "--openems-repo",
        default="https://github.com/thliebig/openEMS-Project.git",
        help="openEMS-Repository (https)",
    )
    parser.add_argument(
        "--openems-ref",
        default="v0.37.0",
        help="openEMS-Tag/Branch (Standard: v0.37.0)",
    )
    parser.add_argument("--no-openems", action="store_true", help="Nur die GUI, ohne openEMS-Build")
    parser.add_argument("--no-apt", action="store_true", help="Keine Systempakete installieren")
    freecad = parser.add_mutually_exclusive_group()
    freecad.add_argument("--with-freecad", dest="freecad", action="store_true", help="FreeCAD per apt installieren")
    freecad.add_argument("--without-freecad", dest="freecad", action="store_false", help="FreeCAD nicht installieren")
    parser.set_defaults(freecad=None)
    ffmpeg = parser.add_mutually_exclusive_group()
    ffmpeg.add_argument("--with-ffmpeg", dest="ffmpeg", action="store_true", help="FFmpeg per apt installieren")
    ffmpeg.add_argument("--without-ffmpeg", dest="ffmpeg", action="store_false", help="FFmpeg nicht installieren")
    parser.set_defaults(ffmpeg=None)


def build_parser() -> argparse.ArgumentParser:
    base = _base_parser()
    parser = argparse.ArgumentParser(
        prog="install.py",
        description=(
            "Sicherer Installer für VisualopenEMS/openEMS unter Ubuntu/Debian. "
            "Ohne apt-Upgrade, ohne System-pip und ohne Löschen fremder Pfade."
        ),
        epilog=(
            "Beispiele:\n"
            "  python3 install.py                  # interaktive Installation\n"
            "  python3 install.py --gui            # grafische Oberfläche\n"
            "  python3 install.py --dry-run        # Plan ohne Änderungen\n"
            "  python3 install.py reinstall -y     # verwaltete Installation ersetzen\n"
            "  python3 install.py uninstall        # nur verwaltete Dateien entfernen\n"
            "  python3 install.py status           # Zustand anzeigen"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--gui",
        action="store_true",
        help="grafische Oberfläche starten (Tkinter; python3-tk wird bei Bedarf angeboten)",
    )
    subparsers = parser.add_subparsers(dest="action", metavar="{install,reinstall,uninstall,status}")

    install = subparsers.add_parser(
        "install",
        parents=[base],
        help="VisualopenEMS/openEMS installieren",
        description="VisualopenEMS/openEMS installieren.",
    )
    _add_install_options(install)

    reinstall = subparsers.add_parser(
        "reinstall",
        parents=[base],
        help="verwaltete Installation ersetzen",
        description="Verwaltete Installation entfernen und neu installieren.",
    )
    _add_install_options(reinstall)

    uninstall = subparsers.add_parser(
        "uninstall",
        parents=[base],
        help="nur verwaltete Dateien entfernen",
        description="Nur die vom Installer verwalteten Dateien entfernen.",
    )
    uninstall.add_argument("--purge", action="store_true", help="Löschen mit zusätzlicher Sicherheitsabfrage")
    uninstall.add_argument("--remove-work", action="store_true", help="Arbeitsordner/Templates ebenfalls löschen")
    uninstall.add_argument("--purge-cache", action="store_true", help="openEMS-Build-Cache ebenfalls löschen")

    subparsers.add_parser(
        "status",
        parents=[base],
        help="Installationszustand anzeigen",
        description="Installationszustand und Pfade anzeigen.",
    )
    return parser


def _config_from_args(args: argparse.Namespace) -> InstallConfig:
    return InstallConfig(
        action=args.action,
        dry_run=bool(getattr(args, "dry_run", False)),
        assume_yes=bool(getattr(args, "yes", False)),
        verbose=bool(getattr(args, "verbose", False)),
        no_apt=bool(getattr(args, "no_apt", False)),
        no_openems=bool(getattr(args, "no_openems", False)),
        freecad=getattr(args, "freecad", None),
        ffmpeg=getattr(args, "ffmpeg", None),
        remove_work=bool(getattr(args, "remove_work", False)),
        purge_cache=bool(getattr(args, "purge_cache", False)),
        purge=bool(getattr(args, "purge", False)),
        source_repo=getattr(
            args, "source_repo", "https://github.com/istra711/VisualOpenEMS.git"
        ),
        source_ref=getattr(args, "source_ref", "v0.14.0"),
        openems_repo=getattr(
            args, "openems_repo", "https://github.com/thliebig/openEMS-Project.git"
        ),
        openems_ref=getattr(args, "openems_ref", "v0.37.0"),
        python=getattr(args, "python", None),
        base_dir=getattr(args, "base_dir", None),
        openems_prefix=getattr(args, "openems_prefix", None),
        openems_cache=getattr(args, "openems_cache", None),
        min_free_gb=float(getattr(args, "min_free_gb", 0.0)),
        allow_untested_os=bool(getattr(args, "allow_untested_os", False)),
        allow_untested_python=bool(getattr(args, "allow_untested_python", False)),
    )


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    gui_requested = "--gui" in raw
    if gui_requested:
        raw = [item for item in raw if item != "--gui"]

    actions = {"install", "reinstall", "uninstall", "status"}
    if not raw:
        raw = ["install"]
    elif (
        raw[0].startswith("-")
        and raw[0] not in {"-h", "--help", "--version"}
        and not any(item in actions for item in raw)
    ):
        raw = ["install", *raw]

    parser = build_parser()
    try:
        args = parser.parse_args(raw)
    except SystemExit as exc:
        return int(exc.code or 0)
    if args.action is None:
        args.action = "install"

    if gui_requested:
        from .gui import run_gui

        gui_config = _config_from_args(args)
        return run_gui(
            args.action,
            initial_config=gui_config,
            allow_apt=not bool(getattr(args, "no_apt", False)),
        )

    config = _config_from_args(args)
    paths = InstallPaths.defaults(
        home=Path.home(),
        base_dir=config.base_dir,
        openems_prefix=config.openems_prefix,
        openems_cache=config.openems_cache,
    )
    store = ManifestStore(paths.state_dir)
    # Reinstall/upgrade of an existing custom installation should not require
    # repeating --base-dir/--openems-prefix.  Explicit CLI paths still win.
    try:
        existing = store.load()
    except ManifestError:
        existing = None
    if (
        existing is not None
        and config.action in {"install", "reinstall"}
        and not config.base_dir
        and not config.openems_prefix
        and not config.openems_cache
    ):
        paths = InstallPaths.from_manifest(existing, home=Path.home())

    console = Console(
        assume_yes=config.assume_yes,
        dry_run=config.dry_run,
        verbose=config.verbose,
    )
    console.header(
        "VisualopenEMS Linux-Installer",
        f"Version {__version__} - {config.action}",
    )

    log_root = paths.log_dir
    if config.dry_run or config.action == "status":
        log_root = Path(tempfile.gettempdir()) / "visualopenems-installer-logs"
    log_path = log_root / f"{config.action}-{_timestamp()}.log"

    runner = CommandRunner(
        console,
        log_path=log_path,
        dry_run=config.dry_run,
        verbose=config.verbose,
    )
    try:
        installer = Installer(config, console, paths, store, runner)
        return installer.run()
    except UserAbort as exc:
        console.warning(f"Abgebrochen: {exc}")
        return 1
    except KeyboardInterrupt:
        console.warning(
            "Abgebrochen (Ctrl+C). Bereits erstellte Dateien bleiben in der "
            "Statusdatei vermerkt."
        )
        return 130
    except (
        InstallerError,
        SafetyError,
        CommandError,
        DetectionError,
        ManifestError,
        OSError,
    ) as exc:
        console.error(str(exc))
        if log_path.is_file():
            console.info(f"Log: {log_path}")
        return 1
    finally:
        runner.close()


if __name__ == "__main__":
    raise SystemExit(main())
