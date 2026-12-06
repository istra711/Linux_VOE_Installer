"""Command line entry point for the VisualopenEMS Linux installer."""

from __future__ import annotations

import argparse
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from . import __version__
from .detect import DetectionError
from .i18n import (
    SUPPORTED_LANGUAGES,
    get_language,
    set_language,
    t,
)
from .installer import Installer, InstallerError
from .manifest import ManifestError, ManifestStore
from .model import InstallConfig, InstallPaths
from .runner import CommandError, CommandRunner
from .safety import SafetyError
from .ui import Console, UserAbort


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _prescan_language(argv: list[str]) -> None:
    candidate: str | None = None
    for index, item in enumerate(argv):
        if item == "--lang" and index + 1 < len(argv):
            candidate = argv[index + 1]
        elif item.startswith("--lang="):
            candidate = item.split("=", 1)[1]
    set_language(candidate)


def _lang_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--lang",
        choices=sorted(SUPPORTED_LANGUAGES),
        default=get_language(),
        help=t(
            "UI language (default: English)",
            "Sprache der Oberfläche (Standard: Englisch)",
        ),
    )


def _base_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--base-dir",
        help=t(
            "Installation directory (default: ~/.local/share/visualopenems)",
            "Installationsordner (Standard: ~/.local/share/visualopenems)",
        ),
    )
    parser.add_argument(
        "--openems-prefix",
        help=t(
            "openEMS build prefix (default: ~/.local/opt/openEMS-0.37)",
            "Zielordner für den openEMS-Build (Standard: ~/.local/opt/openEMS-0.37)",
        ),
    )
    parser.add_argument(
        "--openems-cache",
        help=t(
            "Build cache for openEMS-Project",
            "Build-Cache für openEMS-Project",
        ),
    )
    parser.add_argument(
        "--python",
        help=t(
            "Python interpreter for the venv (default: running python3)",
            "Python-Interpreter für das venv (Standard: laufender python3)",
        ),
    )
    parser.add_argument(
        "--min-free-gb",
        type=float,
        default=0.0,
        help=t(
            "Minimum free space; 0 = automatic (12 GB with openEMS)",
            "Mindestens freier Speicher; 0 = automatisch (12 GB mit openEMS)",
        ),
    )
    parser.add_argument(
        "--allow-untested-os",
        action="store_true",
        help=t(
            "Allow apt distributions other than Ubuntu/Debian",
            "Auch nicht als Ubuntu/Debian erkannte apt-Systeme zulassen",
        ),
    )
    parser.add_argument(
        "--allow-untested-python",
        action="store_true",
        help=t(
            "Allow Python outside the tested 3.10-3.14 range",
            "Python außerhalb des getesteten 3.10-3.14-Bereichs zulassen",
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=t("Only check and show the plan", "Nur prüfen und Plan zeigen"),
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help=t("Confirm non-interactively", "Nicht interaktiv bestätigen"),
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help=t(
            "Show commands and output in detail",
            "Befehle und Ausgaben ausführlich zeigen",
        ),
    )
    return parser


def _add_install_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--source-repo",
        default="https://github.com/istra711/VisualOpenEMS.git",
        help=t("VisualopenEMS repository (https)", "VisualopenEMS-Repository (https)"),
    )
    parser.add_argument(
        "--source-ref",
        default="v0.14.0",
        help=t(
            "VisualopenEMS tag/branch (default: v0.14.0)",
            "VisualopenEMS-Tag/Branch (Standard: v0.14.0)",
        ),
    )
    parser.add_argument(
        "--openems-repo",
        default="https://github.com/thliebig/openEMS-Project.git",
        help=t("openEMS repository (https)", "openEMS-Repository (https)"),
    )
    parser.add_argument(
        "--openems-ref",
        default="v0.37.0",
        help=t(
            "openEMS tag/branch (default: v0.37.0)",
            "openEMS-Tag/Branch (Standard: v0.37.0)",
        ),
    )
    parser.add_argument(
        "--no-openems",
        action="store_true",
        help=t("GUI only, without the openEMS build", "Nur die GUI, ohne openEMS-Build"),
    )
    parser.add_argument(
        "--no-apt",
        action="store_true",
        help=t("Do not install system packages", "Keine Systempakete installieren"),
    )
    freecad = parser.add_mutually_exclusive_group()
    freecad.add_argument(
        "--with-freecad",
        dest="freecad",
        action="store_true",
        help=t("Install FreeCAD via apt", "FreeCAD per apt installieren"),
    )
    freecad.add_argument(
        "--without-freecad",
        dest="freecad",
        action="store_false",
        help=t("Do not install FreeCAD", "FreeCAD nicht installieren"),
    )
    parser.set_defaults(freecad=None)
    ffmpeg = parser.add_mutually_exclusive_group()
    ffmpeg.add_argument(
        "--with-ffmpeg",
        dest="ffmpeg",
        action="store_true",
        help=t("Install FFmpeg via apt", "FFmpeg per apt installieren"),
    )
    ffmpeg.add_argument(
        "--without-ffmpeg",
        dest="ffmpeg",
        action="store_false",
        help=t("Do not install FFmpeg", "FFmpeg nicht installieren"),
    )
    parser.set_defaults(ffmpeg=None)


def build_parser() -> argparse.ArgumentParser:
    base = _base_parser()
    parser = argparse.ArgumentParser(
        prog="install.py",
        description=t(
            "Safe installer for VisualopenEMS/openEMS on Ubuntu/Debian. "
            "No apt upgrade, no system pip and no deletion of foreign paths.",
            "Sicherer Installer für VisualopenEMS/openEMS unter Ubuntu/Debian. "
            "Ohne apt-Upgrade, ohne System-pip und ohne Löschen fremder Pfade.",
        ),
        epilog=t(
            "Examples:\n"
            "  python3 install.py                  # interactive installation\n"
            "  python3 install.py --gui            # graphical interface\n"
            "  python3 install.py --dry-run        # plan without changes\n"
            "  python3 install.py reinstall -y     # replace a managed installation\n"
            "  python3 install.py uninstall        # remove managed files only\n"
            "  python3 install.py status           # show state\n"
            "  python3 install.py --lang de        # German interface",
            "Beispiele:\n"
            "  python3 install.py                  # interaktive Installation\n"
            "  python3 install.py --gui            # grafische Oberfläche\n"
            "  python3 install.py --dry-run        # Plan ohne Änderungen\n"
            "  python3 install.py reinstall -y     # verwaltete Installation ersetzen\n"
            "  python3 install.py uninstall        # nur verwaltete Dateien entfernen\n"
            "  python3 install.py status           # Zustand anzeigen\n"
            "  python3 install.py --lang de        # deutsche Oberfläche",
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--gui",
        action="store_true",
        help=t(
            "Start the graphical interface (Tkinter; python3-tk is offered if missing)",
            "Grafische Oberfläche starten (Tkinter; python3-tk wird bei Bedarf angeboten)",
        ),
    )
    _lang_argument(parser)
    subparsers = parser.add_subparsers(dest="action", metavar="{install,reinstall,uninstall,status}")

    install = subparsers.add_parser(
        "install",
        parents=[base],
        help=t("Install VisualopenEMS/openEMS", "VisualopenEMS/openEMS installieren"),
        description=t("Install VisualopenEMS/openEMS.", "VisualopenEMS/openEMS installieren."),
    )
    _lang_argument(install)
    _add_install_options(install)

    reinstall = subparsers.add_parser(
        "reinstall",
        parents=[base],
        help=t("Replace a managed installation", "Verwaltete Installation ersetzen"),
        description=t(
            "Remove a managed installation and install it again.",
            "Verwaltete Installation entfernen und neu installieren.",
        ),
    )
    _lang_argument(reinstall)
    _add_install_options(reinstall)

    uninstall = subparsers.add_parser(
        "uninstall",
        parents=[base],
        help=t("Remove managed files only", "Nur verwaltete Dateien entfernen"),
        description=t(
            "Remove only the files managed by the installer.",
            "Nur die vom Installer verwalteten Dateien entfernen.",
        ),
    )
    _lang_argument(uninstall)
    uninstall.add_argument(
        "--purge",
        action="store_true",
        help=t(
            "Delete with an additional safety confirmation",
            "Löschen mit zusätzlicher Sicherheitsabfrage",
        ),
    )
    uninstall.add_argument(
        "--remove-work",
        action="store_true",
        help=t(
            "Also delete the work directory and templates",
            "Arbeitsordner/Templates ebenfalls löschen",
        ),
    )
    uninstall.add_argument(
        "--purge-cache",
        action="store_true",
        help=t(
            "Also delete the openEMS build cache",
            "openEMS-Build-Cache ebenfalls löschen",
        ),
    )

    status = subparsers.add_parser(
        "status",
        parents=[base],
        help=t("Show installation state", "Installationszustand anzeigen"),
        description=t(
            "Show installation state and paths.",
            "Installationszustand und Pfade anzeigen.",
        ),
    )
    _lang_argument(status)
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
    _prescan_language(raw)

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
    set_language(getattr(args, "lang", get_language()))

    if gui_requested:
        from .gui import run_gui

        gui_config = _config_from_args(args)
        return run_gui(
            args.action,
            initial_config=gui_config,
            language=get_language(),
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
        t("VisualopenEMS Linux Installer", "VisualopenEMS Linux-Installer"),
        f"{t('Version', 'Version')} {__version__} - {config.action}",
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
        console.warning(t("Cancelled: {reason}", "Abgebrochen: {reason}", reason=exc))
        return 1
    except KeyboardInterrupt:
        console.warning(
            t(
                "Cancelled (Ctrl+C). Files created so far remain in the state file.",
                "Abgebrochen (Ctrl+C). Bereits erstellte Dateien bleiben in der "
                "Statusdatei vermerkt.",
            )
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
            console.info(f"{t('Log', 'Log')}: {log_path}")
        return 1
    finally:
        runner.close()


if __name__ == "__main__":
    raise SystemExit(main())
