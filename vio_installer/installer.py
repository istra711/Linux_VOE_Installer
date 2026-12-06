"""Orchestration of the safe VisualopenEMS Linux installation."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

from . import __version__
from .i18n import t
from .apt import (
    OPTIONAL_OPENEMS_PACKAGES,
    apt_install,
    apt_lists_are_stale,
    apt_update,
    build_package_plan,
    missing_packages,
    package_available,
    package_installed,
    resolve_optional_packages,
    verify_packages,
)
from .detect import (
    DetectionError,
    apt_lock_busy,
    detect_freecad,
    detect_os,
    detect_python,
    disk_free_gb,
    has_display,
    is_root,
)
from .manifest import (
    ManifestError,
    ManifestStore,
    marker_ok,
    write_marker,
)
from .model import (
    InstallConfig,
    InstallPaths,
    Manifest,
    OsInfo,
    PythonInfo,
)
from .runner import CommandError, CommandRunner
from .safety import (
    SafetyError,
    is_empty_dir,
    is_within,
    move_aside,
    path_kind,
    path_size,
    human_size,
    remove_path,
    validate_for_removal,
    validate_install_paths,
    validate_managed_root,
)
from .ui import Console, UserAbort


class InstallerError(RuntimeError):
    """A safe installation cannot continue."""


_MANAGED_LAUNCHER_MARK = "managed by visualopenems-installer"
_MANAGED_DESKTOP_MARK = "X-VisualOpenEMS-Installer=true"
_REF_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")


def _validate_ref(ref: str, label: str) -> str:
    text = str(ref or "").strip()
    if not _REF_RE.match(text) or ".." in text:
        raise InstallerError(
            t(
                "{label}: invalid Git ref '{ref}'. Use a tag/branch such as "
                "v0.37.0 or master (no commits, spaces or '..').",
                "{label}: ungültiger Git-Ref '{ref}'. Erlaubt sind Tags/Branches "
                "wie v0.37.0 oder master (keine Commits, Leerzeichen oder '..').",
                label=label,
                ref=text,
            )
        )
    return text


def _validate_repo_url(url: str, label: str) -> str:
    text = str(url or "").strip()
    if not text.startswith("https://"):
        raise InstallerError(
            t(
                "{label}: only https:// repository URLs are accepted: {url}",
                "{label}: nur https://-Repository-URLs werden akzeptiert: {url}",
                label=label,
                url=text,
            )
        )
    return text


class Installer:
    def __init__(
        self,
        config: InstallConfig,
        console: Console,
        paths: InstallPaths,
        store: ManifestStore,
        runner: CommandRunner,
        *,
        os_info: OsInfo | None = None,
        python_info: PythonInfo | None = None,
    ) -> None:
        self.config = config
        self.console = console
        self.paths = paths
        self.store = store
        self.runner = runner
        self.os_info = os_info
        self.python_info = python_info
        self.manifest: Manifest | None = None
        self.preserved_settings: dict | None = None
        self.backups: list[tuple[Path, Path]] = []

    # ------------------------------------------------------------------ public
    def run(self) -> int:
        if self.config.action == "status":
            return self.status()
        if self.config.action == "uninstall":
            return self.uninstall()
        if self.config.action in {"install", "reinstall"}:
            return self.install()
        raise InstallerError(
            t("Unknown action: {action}", "Unbekannte Aktion: {action}", action=self.config.action)
        )

    # --------------------------------------------------------------- preflight
    def preflight(self, *, install: bool = True) -> None:
        if not sys.platform.startswith("linux"):
            raise InstallerError(
                t(
                    "This tool installs VisualopenEMS on Linux only. "
                    "On Windows, use the EXE instead.",
                    "Dieses Tool installiert VisualopenEMS nur unter Linux. "
                    "Unter Windows bitte die EXE verwenden.",
                )
            )
        if is_root():
            raise InstallerError(
                t(
                    "Do not run with sudo/as root. The tool uses sudo only for "
                    "apt; the installation itself belongs to the user.",
                    "Bitte nicht mit sudo/als root starten. Das Tool ruft sudo nur "
                    "für apt auf; die Installation selbst gehört dem Benutzer.",
                )
            )
        if not self.os_info:
            self.os_info = detect_os()
        if install and not self.os_info.supported and not self.config.allow_untested_os:
            raise InstallerError(
                t(
                    "{label} is not supported. Ubuntu/Debian with apt is required; "
                    "use --allow-untested-os to continue anyway.",
                    "{label} wird nicht unterstützt. Erlaubt sind Ubuntu/Debian mit apt; "
                    "mit --allow-untested-os kannst du trotzdem fortfahren.",
                    label=self.os_info.label,
                )
            )
        if install and not self.config.no_apt and not self.os_info.apt_available:
            raise InstallerError(
                t(
                    "apt-get was not found; this tool requires apt.",
                    "apt-get wurde nicht gefunden; dieses Tool benötigt apt.",
                )
            )
        if install:
            if not self.python_info:
                self.python_info = detect_python(self.config.python)
            if not self.python_info.supported and not self.config.allow_untested_python:
                raise InstallerError(
                    t(
                        "Python {version} at {path} is not supported. "
                        "VisualopenEMS requires Python 3.10-3.14; use "
                        "--allow-untested-python to try anyway.",
                        "Python {version} unter {path} wird nicht unterstützt. "
                        "VisualopenEMS benötigt Python 3.10-3.14; mit "
                        "--allow-untested-python kannst du es trotzdem versuchen.",
                        version=self.python_info.version_text,
                        path=self.python_info.path,
                    )
                )
            if not self.python_info.has_ensurepip:
                self.console.warning(
                    t(
                        "Python lacks ensurepip. The python3-venv package will be "
                        "installed and checked again.",
                        "Dem Python fehlt ensurepip. Das Paket python3-venv wird "
                        "installiert; danach wird es erneut geprüft.",
                    )
                )

        path_errors = validate_install_paths(self.paths)
        if path_errors:
            raise InstallerError(
                t("Unsafe installation path:\n", "Unsicherer Installationspfad:\n")
                + "\n".join(f"- {e}" for e in path_errors)
            )

        if install:
            minimum = self.config.min_free_gb or (12.0 if not self.config.no_openems else 4.0)
            for label, target in (
                (t("home", "Home"), self.paths.home),
                (t("base directory", "Basisordner"), self.paths.base_dir),
                ("openEMS prefix", self.paths.openems_prefix),
                (t("build cache", "Build-Cache"), self.paths.build_cache),
            ):
                needed = disk_free_gb(target)
                if needed < minimum:
                    raise InstallerError(
                        t(
                            "Only {free:.1f} GB free for {label} ({target}); "
                            "at least {minimum:.0f} GB are required "
                            "(build cache and openEMS source included).",
                            "Nur {free:.1f} GB frei für {label} ({target}); "
                            "benötigt werden mindestens {minimum:.0f} GB "
                            "(Build-Cache und openEMS-Quellcode inklusive).",
                            free=needed,
                            label=label,
                            target=target,
                            minimum=minimum,
                        )
                    )
            if not has_display():
                self.console.warning(
                    t(
                        "No graphical session detected (DISPLAY/WAYLAND_DISPLAY missing). "
                        "The installation works, but the GUI cannot start here.",
                        "Keine grafische Sitzung erkannt (DISPLAY/WAYLAND_DISPLAY fehlt). "
                        "Die Installation funktioniert, die GUI lässt sich hier aber "
                        "nicht starten.",
                    )
                )
            if apt_lock_busy():
                raise InstallerError(
                    t(
                        "Another apt/dpkg instance is running. Wait until it has "
                        "finished and start the tool again.",
                        "Eine andere apt/dpkg-Instanz läuft. Bitte warten, bis sie "
                        "beendet ist, und das Tool erneut starten.",
                    )
                )
            if self.os_info.apt_available:
                audit = self.runner.query(["dpkg", "--audit"], timeout=30)
                if audit.output.strip():
                    self.console.warning(
                        t(
                            "dpkg --audit reports a package-system problem. "
                            "Please check it first; apt installations may fail:\n",
                            "dpkg --audit meldet ein Problem mit dem Paketsystem. "
                            "Bitte zuerst prüfen; apt-Installationen können fehlschlagen:\n",
                        )
                        + "\n".join(audit.output.strip().splitlines()[:8])
                    )

        try:
            self.manifest = self.store.load()
        except ManifestError as exc:
            raise InstallerError(str(exc)) from exc
        if self.manifest is not None:
            self._check_manifest_matches_paths(self.manifest)

    # ------------------------------------------------------------- install flow
    def install(self) -> int:
        self.preflight()
        if self.manifest is not None:
            self._handle_existing_install()

        self._resolve_optional_choices()
        self._resolve_foreign_collisions()
        packages = build_package_plan(self.config, self.python_info)
        missing = missing_packages(self.runner, packages)
        self._print_plan(missing, packages)
        if self.config.dry_run:
            self.console.success(
                t(
                    "Dry run finished - no changes were made.",
                    "Trockenlauf beendet - es wurden keine Änderungen vorgenommen.",
                )
            )
            return 0
        if not self.config.assume_yes and not self.console.ask_yes_no(
            t(
                "Start the installation with this plan?",
                "Installation mit diesem Plan starten?",
            ),
            default=False,
            destructive=True,
        ):
            self._restore_backups()
            raise UserAbort(
                t(
                    "Installation cancelled by the user.",
                    "Installation vom Benutzer abgebrochen.",
                )
            )

        self._ensure_manifest(packages)
        try:
            self._ensure_apt(packages)
            self._install_application()
            if not self.config.no_openems:
                self._install_openems()
            self._configure_application()
            self._create_launcher()
            self._verify_installation()
        except (InstallerError, CommandError, SafetyError, DetectionError, OSError) as exc:
            self._mark_failed(exc)
            raise
        except UserAbort:
            self._mark_failed(UserAbort(t("Cancelled by user", "Vom Benutzer abgebrochen")))
            raise

        assert self.manifest is not None
        self.manifest.status = "installed"
        self.manifest.last_error = ""
        self.manifest.apt_packages = packages
        self.store.save(self.manifest)
        self._print_success()
        return 0

    # ------------------------------------------------------------- status flow
    def status(self) -> int:
        try:
            manifest = self.store.load()
        except ManifestError as exc:
            self.console.error(str(exc))
            return 2
        if manifest is None:
            self.console.info(
                t(
                    "No installer-managed VisualopenEMS installation found.",
                    "Keine vom Installer verwaltete VisualopenEMS-Installation gefunden.",
                )
            )
            self.console.detail(f"{t('State file', 'Statusdatei')}: {self.store.path}")
            self._report_unmanaged_paths()
            return 0

        self.console.header(
            t("VisualopenEMS installation", "VisualopenEMS-Installation"),
            f"{t('Status', 'Status')}: {manifest.status}",
        )
        self.console.kv(t("Base", "Basis"), manifest.base_dir)
        self.console.kv("App", manifest.app_dir)
        self.console.kv("venv", manifest.venv_dir)
        self.console.kv(
            "openEMS",
            manifest.openems_prefix or t("(not installed)", "(nicht installiert)"),
        )
        self.console.kv("Launcher", manifest.launcher)
        self.console.kv(t("Work directory", "Arbeitsordner"), manifest.work_dir)
        self.console.kv(t("Version", "Version"), manifest.visualopenems_ref)
        self.console.kv(t("openEMS version", "openEMS-Version"), manifest.openems_ref or "-")
        if manifest.versions:
            self.console.section(t("Detected versions", "Erkannte Versionen"))
            for key, value in sorted(manifest.versions.items()):
                self.console.kv(key, value)

        self.console.section(t("Paths", "Pfade"))
        for path_text in manifest.owned_paths:
            path = Path(path_text)
            kind = path_kind(path)
            size = human_size(path_size(path)) if kind != "missing" else "-"
            self.console.kv(path.name or str(path), f"{kind:<8} {size:<10} {path}")

        venv_python = Path(manifest.venv_dir) / "bin" / "python"
        if venv_python.is_file():
            env = self._venv_env(Path(manifest.venv_dir), Path(manifest.openems_prefix) if manifest.openems_prefix else None)
            code = "import PySide6; print('PySide6', PySide6.__version__)"
            result = self.runner.query([str(venv_python), "-c", code], env=env)
            if result.returncode == 0:
                self.console.success(result.output.strip())
            else:
                self.console.warning(
                    t(
                        "GUI import in the venv failed; see the log.",
                        "GUI-Import im venv schlägt fehl; siehe Log.",
                    )
                )
        return 0

    # ---------------------------------------------------------- uninstall flow
    def uninstall(self) -> int:
        try:
            manifest = self.store.load()
        except ManifestError as exc:
            raise InstallerError(str(exc)) from exc
        if manifest is None:
            raise InstallerError(
                t(
                    "No managed installation found. Nothing will be deleted.",
                    "Keine verwaltete Installation gefunden. Es wird nichts gelöscht.",
                )
            )
        # Use the recorded layout, not the CLI defaults: this makes uninstall
        # work even when the installation used --base-dir/--openems-prefix.
        self.paths = InstallPaths.from_manifest(manifest, home=self.paths.home)
        self.preflight(install=False)
        manifest = self.store.load()
        if manifest is None:
            raise InstallerError(
                t(
                    "The state file disappeared during the check.",
                    "Die Statusdatei ist während der Prüfung verschwunden.",
                )
            )
        self.manifest = manifest
        self._show_manifest_paths(manifest)
        if self.config.dry_run:
            self.console.success(
                t("Dry run: nothing was deleted.", "Trockenlauf: Es wurde nichts gelöscht.")
            )
            return 0

        if not self.config.assume_yes and not self.console.ask_yes_no(
            t(
                "Really remove this managed installation?",
                "Diese verwaltete Installation wirklich entfernen?",
            ),
            default=False,
            destructive=True,
        ):
            raise UserAbort(t("Uninstall cancelled.", "Deinstallation abgebrochen."))
        if self.config.purge:
            if not self.console.confirm_phrase(
                t(
                    "Confirm final deletion of the installation files.",
                    "Endgültiges Löschen der Installationsdateien bestätigen.",
                ),
                t("DELETE", "LOESCHEN"),
                enabled=not self.config.assume_yes,
            ):
                raise UserAbort(t("Uninstall cancelled.", "Deinstallation abgebrochen."))

        self._remove_owned_paths(manifest, include_openems=True)
        leftovers = [p for p in manifest.owned_paths if Path(p).exists() or Path(p).is_symlink()]
        if leftovers:
            raise InstallerError(
                t(
                    "Some managed paths could not be removed safely; the state "
                    "file is kept. Remaining:\n  ",
                    "Einige verwaltete Pfade konnten nicht sicher entfernt werden; "
                    "die Statusdatei bleibt erhalten. Übrig:\n  ",
                )
                + "\n  ".join(leftovers)
            )
        if self.config.remove_work:
            self._remove_data_paths(manifest)
        else:
            self.console.info(
                t(
                    "Work data is kept: {path} (remove with --remove-work).",
                    "Arbeitsdaten bleiben erhalten: {path} (mit --remove-work entfernbar).",
                    path=manifest.work_dir,
                )
            )
        if self.config.purge_cache:
            self._remove_cache_paths(manifest)
        else:
            cache = manifest.cache_paths[0] if manifest.cache_paths else t("unknown", "unbekannt")
            self.console.info(
                t(
                    "Build cache is kept ({path}); remove with --purge-cache.",
                    "Build-Cache bleibt erhalten ({path}); mit --purge-cache entfernbar.",
                    path=cache,
                )
            )
        self._finalize_state_after_uninstall(manifest)
        if self.config.purge:
            self._remove_logs()
        self.console.success(
            t("VisualopenEMS has been removed.", "VisualopenEMS wurde entfernt.")
        )
        self.console.info(
            t(
                "apt packages remain installed on purpose; other programs need "
                "them and they are never removed automatically.",
                "apt-Pakete bleiben absichtlich installiert; sie werden von anderen "
                "Programmen benötigt und nie automatisch entfernt.",
            )
        )
        return 0

    # ------------------------------------------------------------- preflight 2
    def _check_manifest_matches_paths(self, manifest: Manifest) -> None:
        expected = {
            "base_dir": str(self.paths.base_dir),
            "app_dir": str(self.paths.app_dir),
            "venv_dir": str(self.paths.venv_dir),
            "launcher": str(self.paths.launcher),
            "desktop_file": str(self.paths.desktop_file),
            "icon_file": str(self.paths.icon_file),
        }
        mismatches = []
        for key, current in expected.items():
            stored = getattr(manifest, key, "")
            if stored and str(Path(stored)) != str(Path(current)):
                mismatches.append(f"{key}: {stored} != {current}")
        if manifest.openems_prefix and str(Path(manifest.openems_prefix)) != str(self.paths.openems_prefix):
            mismatches.append(
                f"openems_prefix: {manifest.openems_prefix} != {self.paths.openems_prefix}"
            )
        if mismatches:
            raise InstallerError(
                t(
                    "A managed installation already exists with different paths:\n  ",
                    "Es existiert bereits eine verwaltete Installation mit anderen Pfaden:\n  ",
                )
                + "\n  ".join(mismatches)
                + "\n"
                + t(
                    "Run 'install.py uninstall' with the same paths first, or use the same paths.",
                    "Bitte zuerst 'install.py uninstall' mit denselben Pfaden ausführen "
                    "oder dieselben Pfade verwenden.",
                )
            )

    def _handle_existing_install(self) -> None:
        assert self.manifest is not None
        self.console.section(t("Existing installation", "Vorhandene Installation"))
        self.console.kv(t("Status", "Status"), self.manifest.status)
        self.console.kv(t("Base", "Basis"), self.manifest.base_dir)
        self.console.kv(t("Version", "Version"), self.manifest.visualopenems_ref)
        if self.config.dry_run:
            self.console.info(
                t(
                    "Dry run: the existing managed installation would be removed "
                    "and rebuilt. Nothing is deleted.",
                    "Trockenlauf: Die vorhandene verwaltete Installation würde "
                    "entfernt und neu aufgebaut. Es wird nichts gelöscht.",
                )
            )
            return
        self._preserve_settings(Path(self.manifest.app_dir))

        if self.config.action == "install":
            if self.config.assume_yes:
                raise InstallerError(
                    t(
                        "A managed installation exists. Use 'install.py reinstall' "
                        "or 'install.py uninstall'.",
                        "Es existiert eine verwaltete Installation. Nutze "
                        "'install.py reinstall' oder 'install.py uninstall'.",
                    )
                )
            if not self.console.ask_yes_no(
                t(
                    "Replace the existing managed installation (work/templates are kept)?",
                    "Vorhandene verwaltete Installation ersetzen (Work/Templates bleiben)?",
                ),
                default=False,
                destructive=True,
            ):
                raise UserAbort(
                    t("Installation left unchanged.", "Installation unverändert gelassen.")
                )
        elif not self.config.assume_yes:
            if not self.console.ask_yes_no(
                t(
                    "Remove the existing managed installation for the new installation?",
                    "Vorhandene verwaltete Installation für die Neuinstallation entfernen?",
                ),
                default=True,
                destructive=True,
            ):
                raise UserAbort(t("Reinstall cancelled.", "Neuinstallation abgebrochen."))

        self._remove_owned_paths(self.manifest, include_openems=True)
        leftovers = [p for p in self.manifest.owned_paths if Path(p).exists() or Path(p).is_symlink()]
        if leftovers:
            raise InstallerError(
                t(
                    "The existing installation could not be removed completely. "
                    "Nothing will be overwritten. Remaining:\n  ",
                    "Die vorhandene Installation konnte nicht vollständig entfernt "
                    "werden. Es wird nichts überschrieben. Übrig:\n  ",
                )
                + "\n  ".join(leftovers)
            )
        # Work/templates may keep the base directory alive.  Re-mark it so the
        # reinstall does not mistake it for a foreign directory.
        if self.paths.base_dir.is_dir():
            write_marker(
                self.paths.base_dir,
                kind="base",
                state_file=self.store.path,
                version=__version__,
            )
        self.manifest = None

    def _resolve_optional_choices(self) -> None:
        if self.config.freecad is None:
            self.config.freecad = self.console.ask_yes_no(
                t(
                    "Install FreeCAD (optional, large, for FCStd/STEP import)?",
                    "FreeCAD installieren (optional, groß, für FCStd/STEP-Import)?",
                ),
                default=False,
            )
        if self.config.ffmpeg is None:
            self.config.ffmpeg = self.console.ask_yes_no(
                t(
                    "Install FFmpeg (optional, for MP4 export)?",
                    "FFmpeg installieren (optional, für MP4-Export)?",
                ),
                default=True,
            )

    def _resolve_foreign_collisions(self) -> None:
        collisions: list[tuple[Path, str]] = []
        labels = {
            self.paths.base_dir: t("installation directory", "Installationsordner"),
            self.paths.app_dir: t("app directory", "App-Ordner"),
            self.paths.venv_dir: "Python venv",
            self.paths.launcher: "Launcher",
            self.paths.desktop_file: t("desktop file", "Desktop-Datei"),
            self.paths.icon_file: "Icon",
            self.paths.openems_prefix: "openEMS prefix",
        }
        for path, label in labels.items():
            if not (path.exists() or path.is_symlink()):
                continue
            if path.is_symlink():
                collisions.append((path, label))
                continue
            if path.is_dir() and is_empty_dir(path):
                continue
            if self._is_managed_path(path):
                continue
            collisions.append((path, label))
        if not collisions:
            return

        self.console.warning(
            t(
                "The following paths already exist and are not marked as managed:",
                "Folgende Pfade existieren bereits und sind nicht als verwaltet markiert:",
            )
        )
        for path, label in collisions:
            self.console.bullet(
                f"{label}: {path} ({path_kind(path)}, {human_size(path_size(path))})"
            )
        self.console.warning(
            t(
                "These paths are never deleted automatically. You can back them "
                "up (rename) or choose a different path.",
                "Diese Pfade werden niemals automatisch gelöscht. Du kannst sie "
                "sichern (umbenennen) oder einen anderen Pfad wählen.",
            )
        )
        choice = self.console.ask_choice(
            t("How should the installation continue?", "Wie soll weiter vorgegangen werden?"),
            [
                ("a", t("Cancel (default)", "Abbrechen (Standard)")),
                (
                    "b",
                    t(
                        "Rename colliding paths to .backup-<timestamp>",
                        "Kollidierende Pfade als .backup-<Zeitstempel> umbenennen",
                    ),
                ),
                (
                    "c",
                    t(
                        "Cancel and choose other paths via --base-dir/--openems-prefix",
                        "Abbrechen und andere Pfade per --base-dir/--openems-prefix wählen",
                    ),
                ),
            ],
            default="a",
        )
        if choice == "b":
            if self.config.dry_run:
                for path, _label in collisions:
                    self.console.info(
                        t("Dry run: would back up: {path}", "Trockenlauf: würde sichern: {path}", path=path)
                    )
                return
            for path, _label in sorted(collisions, key=lambda item: len(item[0].parts)):
                if not (path.exists() or path.is_symlink()):
                    continue
                backup = move_aside(path)
                self.backups.append((path, backup))
                self.console.info(
                    t("Backed up: {path} -> {backup}", "Gesichert: {path} -> {backup}", path=path, backup=backup)
                )
            return
        if choice == "c":
            raise UserAbort(
                t(
                    "Choose a free path with --base-dir and/or --openems-prefix.",
                    "Bitte mit --base-dir und/oder --openems-prefix einen freien Pfad wählen.",
                )
            )
        raise UserAbort(
            t(
                "Installation cancelled, no foreign paths were changed.",
                "Installation abgebrochen, keine fremden Pfade verändert.",
            )
        )

    def _restore_backups(self) -> None:
        """Undo our own backup renames if the plan was not started."""
        for original, backup in reversed(self.backups):
            try:
                if backup.exists() and not original.exists():
                    backup.rename(original)
            except OSError as exc:
                self.console.warning(
                    t(
                        "Backup could not be renamed back: {backup}: {error}",
                        "Backup konnte nicht zurückbenannt werden: {backup}: {error}",
                        backup=backup,
                        error=exc,
                    )
                )

    def _is_managed_path(self, path: Path) -> bool:
        if path == self.paths.launcher:
            return self._file_has_mark(path, _MANAGED_LAUNCHER_MARK)
        if path == self.paths.desktop_file:
            return self._file_has_mark(path, _MANAGED_DESKTOP_MARK)
        if path == self.paths.icon_file:
            return bool(self.manifest and str(path) in self.manifest.owned_paths)
        if path in {self.paths.app_dir, self.paths.venv_dir}:
            return marker_ok(path)
        if path == self.paths.base_dir:
            return marker_ok(path, kind="base")
        if path == self.paths.openems_prefix:
            return marker_ok(path, kind="openems")
        return False

    @staticmethod
    def _file_has_mark(path: Path, mark: str) -> bool:
        if not path.is_file():
            return False
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                return mark in handle.read(4096)
        except OSError:
            return False

    # ------------------------------------------------------------------- plan
    def _print_plan(self, missing: list[str], packages: list[str]) -> None:
        assert self.os_info is not None
        assert self.python_info is not None
        self.console.header(
            t("Installation plan", "Installationsplan"),
            t("VisualopenEMS + openEMS on Linux", "VisualopenEMS + openEMS unter Linux"),
        )
        self.console.section(t("System", "System"))
        self.console.kv("Distribution", self.os_info.label)
        self.console.kv("Python", f"{self.python_info.version_text} ({self.python_info.path})")
        self.console.kv(
            t("Package manager", "Paketmanager"),
            "apt" if self.os_info.apt_available else t("not available", "nicht verfügbar"),
        )
        self.console.kv(
            t("Free space", "Freier Platz"), f"{disk_free_gb(self.paths.home):.1f} GB"
        )

        self.console.section(t("Targets", "Ziele"))
        self.console.kv(t("Base", "Basis"), str(self.paths.base_dir))
        self.console.kv("App", str(self.paths.app_dir))
        self.console.kv("venv", str(self.paths.venv_dir))
        self.console.kv(
            "openEMS",
            t("(skipped)", "(übersprungen)")
            if self.config.no_openems
            else str(self.paths.openems_prefix),
        )
        self.console.kv("Launcher", str(self.paths.launcher))
        self.console.kv(t("Work directory", "Arbeitsordner"), str(self.paths.work_dir))
        self.console.kv(t("Source", "Quelle"), f"{self.config.source_ref} @ {self.config.source_repo}")
        if not self.config.no_openems:
            self.console.kv(
                t("openEMS source", "openEMS-Quelle"),
                f"{self.config.openems_ref} @ {self.config.openems_repo}",
            )

        self.console.section(t("Packages", "Pakete"))
        self.console.detail(
            t(
                "{total} packages planned, {missing} not installed yet.",
                "{total} Pakete vorgesehen, davon {missing} noch nicht installiert.",
                total=len(packages),
                missing=len(missing),
            )
        )
        if missing:
            for package in missing:
                self.console.bullet(package)
        if self.config.no_apt:
            self.console.warning(
                t(
                    "--no-apt: no system packages will be installed.",
                    "--no-apt: Es werden keine Systempakete installiert.",
                )
            )

        self.console.section(t("Safety rules", "Sicherheitsregeln"))
        self.console.bullet(
            t(
                "no apt-get upgrade, dist-upgrade or autoremove",
                "kein apt-get upgrade, dist-upgrade oder autoremove",
            )
        )
        self.console.bullet(
            t(
                "apt-get install with --no-remove and --no-upgrade",
                "apt-get install mit --no-remove und --no-upgrade",
            )
        )
        self.console.bullet(
            t(
                "no pip installation into the system Python",
                "keine pip-Installation in das System-Python",
            )
        )
        self.console.bullet(
            t(
                "foreign directories are only renamed after confirmation, never deleted",
                "fremde Verzeichnisse werden nur nach Rückfrage umbenannt, nie gelöscht",
            )
        )
        self.console.bullet(
            t(
                "work/templates are kept on reinstall and uninstall",
                "Work/Templates bleiben bei Reinstall und Uninstall erhalten",
            )
        )
        if self.backups:
            self.console.section(
                t("Already backed-up foreign paths", "Bereits gesicherte fremde Pfade")
            )
            for original, backup in self.backups:
                self.console.bullet(f"{original} -> {backup}")
        if self.os_info.warnings:
            self.console.section(t("Warnings", "Warnungen"))
            for warning in self.os_info.warnings:
                self.console.warning(warning)
        if self.python_info.warnings:
            for warning in self.python_info.warnings:
                self.console.warning(warning)
        if self.config.dry_run:
            self.console.info(
                t(
                    "Dry run: nothing will be installed or changed.",
                    "Trockenlauf: Es wird nichts installiert oder geändert.",
                )
            )

    # --------------------------------------------------------------- apt stage
    def _ensure_apt(self, packages: list[str]) -> None:
        required_missing = missing_packages(self.runner, packages)
        if self.config.no_apt:
            if required_missing:
                raise InstallerError(
                    t(
                        "--no-apt was set, but these packages are missing:\n  ",
                        "--no-apt wurde gesetzt, aber folgende Pakete fehlen:\n  ",
                    )
                    + "\n  ".join(required_missing)
                )
            return

        # Optional build helpers are installed only when the distribution
        # carries them; a missing optional package must never abort.
        optional_available = (
            []
            if self.config.no_openems
            else [
                name
                for name in OPTIONAL_OPENEMS_PACKAGES
                if package_available(self.runner, name)
            ]
        )
        optional_missing = [
            name for name in optional_available if not package_installed(self.runner, name)
        ]
        all_missing = list(dict.fromkeys(required_missing + optional_missing))
        if not all_missing:
            return
        privilege = getattr(self.runner, "privilege_command", "sudo")
        if not shutil.which(privilege):
            raise InstallerError(
                t(
                    "{privilege} is missing; apt packages cannot be installed.",
                    "{privilege} fehlt; apt-Pakete können nicht installiert werden.",
                    privilege=privilege,
                )
            )
        self.console.section(t("System packages", "Systempakete"))
        self.console.warning(
            t(
                "{count} packages are missing. Only apt-get install is used "
                "(no upgrade, no removal).",
                "{count} Pakete fehlen. Es wird ausschließlich apt-get install "
                "verwendet (kein Upgrade, kein Entfernen).",
                count=len(all_missing),
            )
        )
        if not self.config.assume_yes and not self.console.ask_yes_no(
            t(
                "Install the missing system packages now?",
                "Fehlende Systempakete jetzt installieren?",
            ),
            default=True,
        ):
            raise UserAbort(
                t(
                    "System package installation cancelled.",
                    "Installation der Systempakete abgebrochen.",
                )
            )

        if getattr(self.runner, "supports_credential_cache", True):
            self.runner.run(
                ["-v"],
                sudo=True,
                mutating=True,
                check=True,
                echo=False,
                description=t(
                    "checking sudo permission", "sudo-Berechtigung prüfen"
                ),
            )
        if apt_lists_are_stale():
            if self.console.ask_yes_no(
                t(
                    "apt package lists are older than 24 hours. Update them now?",
                    "apt-Paketlisten sind älter als 24 Stunden. Jetzt aktualisieren?",
                ),
                default=True,
            ):
                apt_update(self.runner, self.console)

        # Re-evaluate after a possible apt update.
        available, unavailable = resolve_optional_packages(
            self.runner, packages, optional=set()
        )
        if unavailable:
            raise InstallerError(
                t(
                    "These required packages are not available in the apt sources:\n  ",
                    "Diese benötigten Pakete sind in den apt-Quellen nicht verfügbar:\n  ",
                )
                + "\n  ".join(unavailable)
                + "\n"
                + t(
                    "Please check Universe/repositories; nothing will be installed.",
                    "Bitte Universe/Repositorys prüfen; es wird nichts installiert.",
                )
            )
        still_missing = missing_packages(self.runner, available)
        if still_missing:
            apt_install(self.runner, self.console, still_missing)

        optional_candidates = (
            []
            if self.config.no_openems
            else [
                name
                for name in OPTIONAL_OPENEMS_PACKAGES
                if package_available(self.runner, name)
            ]
        )
        optional_missing, _ = resolve_optional_packages(
            self.runner,
            optional_candidates,
            optional=set(optional_candidates),
        )
        if optional_missing:
            try:
                apt_install(self.runner, self.console, optional_missing)
            except CommandError as exc:
                self.console.warning(
                    t(
                        "Optional build packages could not be installed; the "
                        "installation continues: {error}",
                        "Optionale Build-Pakete konnten nicht installiert werden; "
                        "die Installation läuft weiter: {error}",
                        error=exc,
                    )
                )

        remaining = verify_packages(self.runner, packages)
        if remaining:
            raise InstallerError(
                t(
                    "Still missing after installation:\n  ",
                    "Nach der Installation fehlen weiterhin:\n  ",
                )
                + "\n  ".join(remaining)
            )
        self.console.success(
            t("System packages are complete.", "Systempakete sind vollständig.")
        )

    # ------------------------------------------------------------- app install
    def _install_application(self) -> None:
        assert self.manifest is not None
        assert self.python_info is not None
        _validate_repo_url(self.config.source_repo, "VisualOpenEMS repository")
        ref = _validate_ref(self.config.source_ref, "VisualOpenEMS ref")
        self.console.section("VisualopenEMS")
        self.paths.base_dir.mkdir(parents=True, exist_ok=True)
        self.paths.state_dir.mkdir(parents=True, exist_ok=True)

        staging_app = Path(tempfile.mkdtemp(prefix=".app-install-", dir=self.paths.base_dir))
        venv_created = False
        app_moved = False
        try:
            # The venv must live at its final path: venv scripts and shebangs
            # contain absolute paths and cannot be relocated afterwards.
            for target in (self.paths.app_dir, self.paths.venv_dir):
                if target.exists() and target.is_dir() and is_empty_dir(target):
                    target.rmdir()
                elif target.exists() or target.is_symlink():
                    raise InstallerError(
                        t("Target already exists: {target}", "Ziel existiert bereits: {target}", target=target)
                    )

            self.console.step(1, t("Cloning the source code ...", "Klonen des Quellcodes ..."))
            self.runner.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--branch",
                    ref,
                    "--recurse-submodules",
                    self.config.source_repo,
                    str(staging_app),
                ],
                stream=True,
                echo=self.config.verbose,
                timeout=900,
            )
            self.runner.run(
                ["git", "-C", str(staging_app), "submodule", "update", "--init", "--recursive"],
                stream=True,
                echo=self.config.verbose,
                timeout=600,
            )
            if not (staging_app / "main.py").is_file():
                raise InstallerError(
                    t(
                        "The cloned source code does not contain main.py.",
                        "Der geklonte Quellcode enthält main.py nicht.",
                    )
                )

            self.console.step(2, t("Creating the Python venv ...", "Python-venv anlegen ..."))
            venv_created = True
            self.runner.run(
                [str(self.python_info.path), "-m", "venv", str(self.paths.venv_dir)],
                stream=True,
                echo=self.config.verbose,
                timeout=300,
            )
            venv_python = self.paths.venv_dir / "bin" / "python"
            if not venv_python.is_file():
                raise InstallerError(
                    t(
                        "The venv was created but bin/python is missing.",
                        "venv wurde angelegt, aber bin/python fehlt.",
                    )
                )
            env = self._venv_env(self.paths.venv_dir, None)

            self.console.step(
                3,
                t(
                    "Installing GUI dependencies (this can take a few minutes) ...",
                    "GUI-Abhängigkeiten installieren (kann einige Minuten dauern) ...",
                ),
            )
            self.runner.run(
                [str(venv_python), "-m", "pip", "install", "--upgrade", "pip", "setuptools", "wheel"],
                env=env,
                stream=True,
                echo=self.config.verbose,
                timeout=900,
            )
            self.runner.run(
                [str(venv_python), "-m", "pip", "install", "-r", str(staging_app / "requirements.txt")],
                cwd=staging_app,
                env=env,
                stream=True,
                echo=self.config.verbose,
                timeout=3600,
            )
            self.console.step(4, t("Installing easyMesh4openEMS ...", "easyMesh4openEMS installieren ..."))
            self.runner.run(
                [str(venv_python), "-m", "pip", "install", str(staging_app / "third_party" / "easyMesh4openEMS")],
                cwd=staging_app,
                env=env,
                stream=True,
                echo=self.config.verbose,
                timeout=900,
            )

            self.console.step(5, t("Moving the source code to its target ...", "Quellcode an den Zielort verschieben ..."))
            staging_app.rename(self.paths.app_dir)
            app_moved = True
            write_marker(self.paths.app_dir, kind="app", state_file=self.store.path, version=__version__)
            write_marker(self.paths.venv_dir, kind="venv", state_file=self.store.path, version=__version__)
            self.manifest.add_owned(self.paths.app_dir)
            self.manifest.add_owned(self.paths.venv_dir)
            self.manifest.visualopenems_ref = ref
            self.store.save(self.manifest)
            self.console.success(
                t(
                    "VisualopenEMS source: {path}",
                    "VisualopenEMS-Quellcode: {path}",
                    path=self.paths.app_dir,
                )
            )
        except Exception:
            if staging_app.exists():
                shutil.rmtree(staging_app, ignore_errors=True)
            if venv_created and self.paths.venv_dir.exists():
                shutil.rmtree(self.paths.venv_dir, ignore_errors=True)
            if app_moved and self.paths.app_dir.exists():
                shutil.rmtree(self.paths.app_dir, ignore_errors=True)
            raise

    # ------------------------------------------------------------ openEMS build
    def _install_openems(self) -> None:
        assert self.manifest is not None
        _validate_repo_url(self.config.openems_repo, "openEMS repository")
        ref = _validate_ref(self.config.openems_ref, "openEMS ref")
        self.console.section("openEMS / CSXCAD")
        self._prepare_openems_cache(ref)
        prefix = self.paths.openems_prefix
        prefix.mkdir(parents=True, exist_ok=True)
        write_marker(prefix, kind="openems", state_file=self.store.path, version=__version__)
        self.manifest.add_owned(prefix)
        self.manifest.openems_ref = ref
        self.store.save(self.manifest)

        check_script = self.paths.build_cache / "scripts" / "install_deps.sh"
        if check_script.is_file():
            check = self.runner.run(
                ["bash", str(check_script), "--check", "--python"],
                cwd=self.paths.build_cache,
                check=False,
                stream=False,
                echo=False,
                timeout=120,
            )
            if check.returncode != 0:
                self.console.warning(
                    t(
                        "The openEMS dependency check reports missing packages. "
                        "The build will still be attempted; details:\n",
                        "Die openEMS-Abhängigkeitsprüfung meldet fehlende Pakete. "
                        "Der Build wird trotzdem versucht; Details:\n",
                    )
                    + "\n".join(check.output.strip().splitlines()[-12:])
                )

        env = self._venv_env(self.paths.venv_dir, prefix)
        env["CSXCAD_INSTALL_PATH"] = str(prefix)
        env["OPENEMS_INSTALL_PATH"] = str(prefix)
        env["OPENEMS_NOSCM"] = "1"
        self.console.info(
            t(
                "openEMS is built from source. This can take 10-40 minutes and "
                "use a lot of CPU and disk space.",
                "openEMS wird aus dem Quellcode gebaut. Das kann 10-40 Minuten dauern "
                "und viel CPU/Plattenplatz verwenden.",
            )
        )
        self.runner.run(
            ["bash", str(self.paths.build_cache / "update_openEMS.sh"), str(prefix), "--python"],
            cwd=self.paths.build_cache,
            env=env,
            stream=True,
            echo=True,
            timeout=7200,
        )
        self.console.success(
            t("openEMS/CSXCAD build finished.", "openEMS/CSXCAD-Build beendet.")
        )

    def _prepare_openems_cache(self, ref: str) -> None:
        cache = self.paths.build_cache
        cache.parent.mkdir(parents=True, exist_ok=True)
        if cache.exists() and not (cache / ".git").is_dir():
            raise InstallerError(
                t(
                    "Build cache exists but is not a Git repository: {cache}\n"
                    "Set --openems-cache to a free path.",
                    "Build-Cache existiert, ist aber kein Git-Repository: {cache}\n"
                    "Bitte --openems-cache auf einen freien Pfad setzen.",
                    cache=cache,
                )
            )
        if not cache.exists():
            self.console.info(
                t("Cloning openEMS {ref} ...", "Klonen von openEMS {ref} ...", ref=ref)
            )
            self.runner.run(
                [
                    "git",
                    "clone",
                    "--depth",
                    "1",
                    "--branch",
                    ref,
                    "--recurse-submodules",
                    self.config.openems_repo,
                    str(cache),
                ],
                stream=True,
                echo=self.config.verbose,
                timeout=1800,
            )
            return

        remote = self.runner.query(["git", "-C", str(cache), "remote", "get-url", "origin"])
        if remote.returncode != 0 or remote.output.strip().rstrip("/").removesuffix(".git") != self.config.openems_repo.rstrip("/").removesuffix(".git"):
            raise InstallerError(
                t(
                    "Build cache {cache} belongs to a different repository. "
                    "Set --openems-cache to a free path.",
                    "Build-Cache {cache} gehört zu einem anderen Repository. "
                    "Bitte --openems-cache auf einen freien Pfad setzen.",
                    cache=cache,
                )
            )
        self.runner.run(
            ["git", "-C", str(cache), "fetch", "--tags", "--force", "origin"],
            stream=True,
            echo=self.config.verbose,
            timeout=900,
        )
        self.runner.run(
            ["git", "-C", str(cache), "checkout", "--force", ref],
            stream=True,
            echo=self.config.verbose,
            timeout=300,
        )
        self.runner.run(
            ["git", "-C", str(cache), "submodule", "update", "--init", "--recursive"],
            stream=True,
            echo=self.config.verbose,
            timeout=900,
        )

    # --------------------------------------------------------- app configuration
    def _configure_application(self) -> None:
        assert self.manifest is not None
        self.console.section(t("Configuration", "Konfiguration"))
        settings_path = self.paths.app_dir / "app_settings.json"
        settings = dict(self.preserved_settings or {})
        if not isinstance(settings, dict):
            settings = {}
        settings["work_dir"] = str(self.paths.work_dir)
        settings["template_dir"] = str(self.paths.template_dir)
        settings["simulation_python"] = str(self.paths.venv_dir / "bin" / "python")
        if self.config.no_openems:
            settings["openems_root"] = ""
        else:
            settings["openems_root"] = str(self.paths.openems_prefix)

        freecad_cmd, freecad_gui = detect_freecad()
        if freecad_cmd is not None:
            settings["freecad_cmd"] = str(freecad_cmd)
        elif not Path(str(settings.get("freecad_cmd", ""))).is_file():
            settings.pop("freecad_cmd", None)
        if freecad_gui is not None:
            settings["freecad_gui"] = str(freecad_gui)
        elif not Path(str(settings.get("freecad_gui", ""))).is_file():
            settings.pop("freecad_gui", None)

        self.paths.work_dir.mkdir(parents=True, exist_ok=True)
        self.paths.template_dir.mkdir(parents=True, exist_ok=True)
        self._atomic_write_text(
            settings_path,
            json.dumps(settings, indent=2) + "\n",
        )
        self.console.success(
            t(
                "Settings written: {path}",
                "Settings geschrieben: {path}",
                path=settings_path,
            )
        )

    def _create_launcher(self) -> None:
        assert self.manifest is not None
        self.console.section(t("Launcher and desktop entry", "Launcher und Desktop-Eintrag"))
        self.paths.launcher.parent.mkdir(parents=True, exist_ok=True)
        self.paths.desktop_file.parent.mkdir(parents=True, exist_ok=True)
        self.paths.icon_file.parent.mkdir(parents=True, exist_ok=True)

        prefix_line = ""
        if not self.config.no_openems:
            prefix_line = (
                f"export OPENEMS_ROOT={shlex.quote(str(self.paths.openems_prefix))}\n"
                f"export LD_LIBRARY_PATH={shlex.quote(str(self.paths.openems_prefix / 'lib'))}:"
                f"{shlex.quote(str(self.paths.openems_prefix / 'lib64'))}"
                ':${LD_LIBRARY_PATH:-}\n'
            )
        launcher = (
            "#!/usr/bin/env bash\n"
            f"# {_MANAGED_LAUNCHER_MARK}; changes are overwritten.\n"
            "set -euo pipefail\n"
            f"APP_DIR={shlex.quote(str(self.paths.app_dir))}\n"
            f"VENV={shlex.quote(str(self.paths.venv_dir))}\n"
            f"{prefix_line}"
            f"export SIMULATION_PYTHON={shlex.quote(str(self.paths.venv_dir / 'bin' / 'python'))}\n"
            'export PYTHONNOUSERSITE=1\n'
            'exec "$VENV/bin/python" "$APP_DIR/main.py" "$@"\n'
        )
        self._atomic_write_text(self.paths.launcher, launcher, mode=0o755)

        icon_src = self.paths.app_dir / "assets" / "app_icon.png"
        if icon_src.is_file():
            shutil.copy2(icon_src, self.paths.icon_file)
        else:
            self.console.warning(
                t("App icon missing: {path}", "App-Icon fehlt: {path}", path=icon_src)
            )
        exec_launcher = str(self.paths.launcher).replace('"', '\\"')
        exec_icon = str(self.paths.icon_file).replace('"', '\\"')
        try_exec = (
            ""
            if " " in str(self.paths.launcher)
            else f"TryExec={self.paths.launcher}\n"
        )
        icon_line = f'Icon="{exec_icon}"\n' if " " in str(self.paths.icon_file) else f"Icon={exec_icon}\n"
        desktop = (
            "[Desktop Entry]\n"
            "Version=1.0\n"
            "Type=Application\n"
            "Name=VisualopenEMS\n"
            "Comment=FreeCAD to openEMS antenna and PCB simulation\n"
            f'Exec="{exec_launcher}" %f\n'
            f"{try_exec}"
            f"{icon_line}"
            "Terminal=false\n"
            "Categories=Science;Engineering;Electronics;\n"
            "StartupWMClass=VisualopenEMS\n"
            f"{_MANAGED_DESKTOP_MARK}\n"
        )
        self._atomic_write_text(self.paths.desktop_file, desktop)

        for path in (self.paths.launcher, self.paths.desktop_file, self.paths.icon_file):
            self.manifest.add_owned(path)
        self.store.save(self.manifest)
        self.console.success(
            t("Start with: {path}", "Starten mit: {path}", path=self.paths.launcher)
        )
        if str(self.paths.launcher.parent) not in os.environ.get("PATH", "").split(os.pathsep):
            self.console.warning(
                t(
                    "{path} is not on PATH; use the desktop entry or the full path.",
                    "{path} ist nicht auf PATH; nutze den Desktop-Eintrag oder den vollen Pfad.",
                    path=self.paths.launcher.parent,
                )
            )
        for command in ("desktop-file-validate", "update-desktop-database"):
            if shutil.which(command):
                target = [command, str(self.paths.desktop_file)]
                if command == "update-desktop-database":
                    target = [command, str(self.paths.desktop_file.parent)]
                self.runner.run(target, check=False, stream=False, echo=False)

    # ------------------------------------------------------------------ verify
    def _verify_installation(self) -> None:
        assert self.manifest is not None
        self.console.section(t("Verification", "Verifikation"))
        env = self._venv_env(self.paths.venv_dir, self.paths.openems_prefix if not self.config.no_openems else None)
        venv_python = self.paths.venv_dir / "bin" / "python"
        if not venv_python.is_file():
            raise InstallerError(
                t("venv Python missing: {path}", "venv-Python fehlt: {path}", path=venv_python)
            )

        imports = "import PySide6, vtk, numpy, scipy, matplotlib, h5py, skrf, easyMesh"
        if not self.config.no_openems:
            imports += ", openEMS, CSXCAD"
        code = (
            "import json, sys\n"
            f"{imports}\n"
            "def ver(module, name):\n"
            "    try:\n"
            "        return str(getattr(module, '__version__', ''))\n"
            "    except Exception:\n"
            "        return ''\n"
            "out = {'python': sys.version.split()[0], 'pyside6': PySide6.__version__, 'vtk': vtk.vtkVersion.GetVTKVersion()}\n"
            "if 'openEMS' in globals():\n"
            "    out['openems'] = ver(openEMS, 'openEMS')\n"
            "    out['csxcad'] = ver(CSXCAD, 'CSXCAD')\n"
            "print(json.dumps(out))\n"
        )
        result = self.runner.run(
            [str(venv_python), "-c", code],
            env=env,
            stream=False,
            echo=False,
            timeout=180,
        )
        try:
            versions = json.loads(result.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError) as exc:
            raise InstallerError(
                t(
                    "Verification returned no valid output: {output}",
                    "Verifikation lieferte keine gültige Ausgabe: {output}",
                    output=result.output[-500:],
                )
            ) from exc
        self.manifest.versions = {str(k): str(v) for k, v in versions.items()}

        if not self.config.no_openems:
            if not (self.paths.openems_prefix / "lib").exists() and not (self.paths.openems_prefix / "lib64").exists():
                raise InstallerError(
                    t(
                        "openEMS library directory is missing under {path}",
                        "openEMS-Bibliotheksordner fehlt unter {path}",
                        path=self.paths.openems_prefix,
                    )
                )
            self.console.success(
                t(
                    "openEMS importable ({version})",
                    "openEMS importierbar ({version})",
                    version=versions.get("openems") or t("unknown version", "Version unbekannt"),
                )
            )
        self.console.success(
            t(
                "Python dependencies and Qt/VTK are importable.",
                "Python-Abhängigkeiten und Qt/VTK sind importierbar.",
            )
        )

        # Qt needs a platform plugin even for a headless smoke test.
        qt_env = dict(env)
        qt_env["QT_QPA_PLATFORM"] = "offscreen"
        smoke = (
            "from PySide6.QtWidgets import QApplication\n"
            "app = QApplication([])\n"
            "print('Qt platform:', app.platformName())\n"
        )
        qt = self.runner.run(
            [str(venv_python), "-c", smoke],
            env=qt_env,
            check=False,
            stream=False,
            echo=False,
            timeout=60,
        )
        if qt.returncode == 0:
            self.console.success(qt.output.strip())
        else:
            self.console.warning(
                t(
                    "Qt could not start in offscreen mode. This is normal on a "
                    "headless system; on a desktop, XCB packages may be missing. "
                    "Output: {output}",
                    "Qt konnte im Offscreen-Modus nicht starten. Das ist auf einem "
                    "headless System normal; auf dem Desktop fehlen ggf. XCB-Pakete. "
                    "Ausgabe: {output}",
                    output=qt.output.strip()[:300],
                )
            )

        if not self.config.no_openems:
            verify_script = self.paths.app_dir / "tests" / "verify_imports.py"
            if verify_script.is_file():
                result = self.runner.run(
                    [str(venv_python), str(verify_script)],
                    cwd=self.paths.app_dir,
                    env=env,
                    check=False,
                    stream=False,
                    echo=False,
                    timeout=180,
                )
                if result.returncode == 0:
                    self.console.success("tests/verify_imports.py: PASS")
                else:
                    self.console.warning(
                        t(
                            "tests/verify_imports.py reports problems:\n",
                            "tests/verify_imports.py meldet Probleme:\n",
                        )
                        + "\n".join(result.output.strip().splitlines()[-15:])
                    )
        self.store.save(self.manifest)

    # --------------------------------------------------------------- uninstall
    def _remove_owned_paths(self, manifest: Manifest, *, include_openems: bool) -> None:
        if self.config.dry_run:
            return
        candidates = [Path(p) for p in manifest.owned_paths]
        if not include_openems and manifest.openems_prefix:
            candidates = [p for p in candidates if str(p) != manifest.openems_prefix]
        existing = [p for p in candidates if p.exists() or p.is_symlink()]
        if not existing:
            return
        self.console.section(
            t("Removing managed files", "Entfernen der verwalteten Dateien")
        )
        for path in sorted(existing, key=lambda p: len(p.parts), reverse=True):
            if not self._removal_is_safe(path, manifest):
                self.console.warning(
                    t(
                        "Skipped (no longer recognisable as managed): {path}",
                        "Übersprungen (nicht mehr als verwaltet erkennbar): {path}",
                        path=path,
                    )
                )
                continue
            size = human_size(path_size(path))
            self.console.info(
                t("Removing {path} ({size}) ...", "Entferne {path} ({size}) ...", path=path, size=size)
            )
            remove_path(path, owned_paths=manifest.owned_paths, home=self.paths.home)
            manifest.owned_paths = [p for p in manifest.owned_paths if str(Path(p)) != str(path)]
            self.store.save(manifest)
        if not any(Path(p).exists() or Path(p).is_symlink() for p in manifest.owned_paths):
            self._remove_base_marker(manifest)

    def _removal_is_safe(self, path: Path, manifest: Manifest) -> bool:
        if not is_within(path, self.paths.home):
            return False
        if path == self.paths.launcher:
            return self._file_has_mark(path, _MANAGED_LAUNCHER_MARK)
        if path == self.paths.desktop_file:
            return self._file_has_mark(path, _MANAGED_DESKTOP_MARK)
        if path == self.paths.icon_file:
            return True
        if path == self.paths.openems_prefix:
            return marker_ok(path, kind="openems")
        if path in {self.paths.app_dir, self.paths.venv_dir}:
            return marker_ok(path)
        return False

    def _remove_base_marker(self, manifest: Manifest) -> None:
        base = Path(manifest.base_dir)
        if base.is_symlink():
            return
        marker = base / ".visualopenems-installer.json"
        if marker.is_file() and is_within(base, self.paths.home):
            marker.unlink()
        if base.is_dir() and is_empty_dir(base):
            try:
                base.rmdir()
            except OSError:
                pass

    def _remove_data_paths(self, manifest: Manifest) -> None:
        for path in (Path(manifest.work_dir), Path(manifest.template_dir)):
            if not path.exists():
                continue
            if not is_within(path, manifest.base_dir) or path.resolve(strict=False) == Path(manifest.base_dir).resolve(strict=False):
                self.console.warning(
                    t(
                        "Work data outside the base directory skipped: {path}",
                        "Arbeitsdaten außerhalb des Basisordners übersprungen: {path}",
                        path=path,
                    )
                )
                continue
            if path.is_symlink():
                self.console.warning(
                    t(
                        "Work data is a symlink and is not followed: {path}",
                        "Arbeitsdaten sind ein Symlink und werden nicht verfolgt: {path}",
                        path=path,
                    )
                )
                continue
            errors = validate_for_removal(
                path,
                owned_paths=[str(path)],
                home=self.paths.home,
            )
            if errors:
                self.console.warning(
                    t(
                        "Work data will not be deleted: {errors}",
                        "Arbeitsdaten werden nicht gelöscht: {errors}",
                        errors="; ".join(errors),
                    )
                )
                continue
            size = human_size(path_size(path))
            if self.config.assume_yes or self.console.ask_yes_no(
                t(
                    "Really delete work data: {path} ({size})?",
                    "Arbeitsdaten wirklich löschen: {path} ({size})?",
                    path=path,
                    size=size,
                ),
                default=False,
                destructive=True,
            ):
                shutil.rmtree(path)

    def _remove_cache_paths(self, manifest: Manifest) -> None:
        for path in (Path(p) for p in manifest.cache_paths):
            if not path.exists():
                continue
            path_errors = validate_managed_root(
                path, self.paths.home, t("build cache", "Build-Cache")
            )
            path_errors += validate_for_removal(
                path,
                owned_paths=[str(path)],
                home=self.paths.home,
            )
            if path_errors:
                self.console.warning(
                    t(
                        "Cache will not be deleted ({errors}): {path}",
                        "Cache wird nicht gelöscht ({errors}): {path}",
                        errors="; ".join(path_errors),
                        path=path,
                    )
                )
                continue
            size = human_size(path_size(path))
            if self.config.assume_yes or self.console.ask_yes_no(
                t(
                    "Really delete the build cache: {path} ({size})?",
                    "Build-Cache wirklich löschen: {path} ({size})?",
                    path=path,
                    size=size,
                ),
                default=False,
                destructive=True,
            ):
                shutil.rmtree(path)

    def _finalize_state_after_uninstall(self, manifest: Manifest) -> None:
        base = Path(manifest.base_dir)
        if base.is_dir() and is_empty_dir(base):
            try:
                base.rmdir()
            except OSError:
                pass
        self.store.remove()
        if self.config.purge and self.paths.state_dir.is_dir() and is_empty_dir(self.paths.state_dir):
            try:
                self.paths.state_dir.rmdir()
            except OSError:
                pass

    def _remove_logs(self) -> None:
        log_dir = self.paths.log_dir
        if not log_dir.is_dir():
            return
        for entry in log_dir.iterdir():
            if entry.is_file() and entry.suffix == ".log":
                try:
                    entry.unlink()
                except OSError:
                    continue
        if is_empty_dir(log_dir):
            try:
                log_dir.rmdir()
            except OSError:
                pass
        if is_empty_dir(self.paths.state_dir):
            try:
                self.paths.state_dir.rmdir()
            except OSError:
                pass

    # ------------------------------------------------------------------ helpers
    def _ensure_manifest(self, packages: list[str]) -> None:
        self.paths.state_dir.mkdir(parents=True, exist_ok=True)
        self.paths.base_dir.mkdir(parents=True, exist_ok=True)
        write_marker(self.paths.base_dir, kind="base", state_file=self.store.path, version=__version__)
        manifest = Manifest(
            installer_version=__version__,
            status="in-progress",
            base_dir=str(self.paths.base_dir),
            app_dir=str(self.paths.app_dir),
            venv_dir=str(self.paths.venv_dir),
            work_dir=str(self.paths.work_dir),
            template_dir=str(self.paths.template_dir),
            openems_prefix=None if self.config.no_openems else str(self.paths.openems_prefix),
            launcher=str(self.paths.launcher),
            desktop_file=str(self.paths.desktop_file),
            icon_file=str(self.paths.icon_file),
            visualopenems_ref=self.config.source_ref,
            openems_ref=None if self.config.no_openems else self.config.openems_ref,
            python=str(self.python_info.path),
            apt_packages=packages,
        )
        manifest.add_owned(self.paths.app_dir)
        manifest.add_owned(self.paths.venv_dir)
        if not self.config.no_openems:
            manifest.add_owned(self.paths.openems_prefix)
        manifest.add_owned(self.paths.launcher)
        manifest.add_owned(self.paths.desktop_file)
        manifest.add_owned(self.paths.icon_file)
        manifest.add_data(self.paths.work_dir)
        manifest.add_data(self.paths.template_dir)
        manifest.add_cache(self.paths.build_cache)
        self.manifest = manifest
        self.store.save(manifest)

    def _venv_env(self, venv: Path, openems_prefix: Path | None) -> dict[str, str]:
        env = {
            "VIRTUAL_ENV": str(venv),
            "PATH": str(venv / "bin") + os.pathsep + os.environ.get("PATH", ""),
            "PYTHONNOUSERSITE": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
        }
        if openems_prefix is not None:
            env["OPENEMS_ROOT"] = str(openems_prefix)
            env["SIMULATION_PYTHON"] = str(venv / "bin" / "python")
            lib_dirs = [
                str(openems_prefix),
                str(openems_prefix / "lib"),
                str(openems_prefix / "lib64"),
            ]
            current = os.environ.get("LD_LIBRARY_PATH", "")
            env["LD_LIBRARY_PATH"] = os.pathsep.join(lib_dirs + ([current] if current else []))
        return env

    def _atomic_write_text(
        self,
        path: Path,
        text: str,
        *,
        mode: int | None = None,
    ) -> None:
        """Write a small file atomically without following a temp-file symlink."""
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            if mode is not None:
                os.chmod(tmp_path, mode)
            os.replace(tmp_path, path)
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _preserve_settings(self, app_dir: Path) -> None:
        settings = app_dir / "app_settings.json"
        if not settings.is_file():
            return
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self.console.warning(
                t(
                    "Existing app_settings.json cannot be read: {error}",
                    "Vorhandene app_settings.json kann nicht gelesen werden: {error}",
                    error=exc,
                )
            )
            return
        if isinstance(data, dict):
            self.preserved_settings = data
            self.console.info(
                t(
                    "Existing GUI settings will be kept.",
                    "Vorhandene GUI-Einstellungen werden übernommen.",
                )
            )

    def _mark_failed(self, exc: Exception) -> None:
        if self.manifest is None:
            return
        self.manifest.status = "failed"
        self.manifest.last_error = f"{type(exc).__name__}: {exc}"
        try:
            self.store.save(self.manifest)
        except OSError:
            pass
        self.console.error(
            t("Installation failed: {error}", "Installation fehlgeschlagen: {error}", error=exc)
        )
        self.console.info(f"{t('Log', 'Log')}: {self.runner.log_path}")
        self.console.info(
            t(
                "Files created so far are recorded in the state file. Start again "
                "to continue or run 'install.py uninstall' to clean up.",
                "Die bisher erstellten Dateien sind in der Statusdatei vermerkt. "
                "Erneut starten zum Fortsetzen oder 'install.py uninstall' zum Aufräumen.",
            )
        )

    def _show_manifest_paths(self, manifest: Manifest) -> None:
        self.console.section(
            t("Managed paths to remove", "Zu entfernende verwaltete Pfade")
        )
        total = 0
        for text in manifest.owned_paths:
            path = Path(text)
            kind = path_kind(path)
            size = path_size(path) if kind != "missing" else 0
            total += size
            self.console.kv(path.name or str(path), f"{kind:<8} {human_size(size):<10} {path}")
        self.console.info(f"{t('Total', 'Gesamt')}: {human_size(total)}")

    def _report_unmanaged_paths(self) -> None:
        known = [
            self.paths.base_dir,
            self.paths.openems_prefix,
            self.paths.launcher,
            self.paths.desktop_file,
        ]
        existing = [p for p in known if p.exists() or p.is_symlink()]
        if not existing:
            return
        self.console.section(
            t("Found paths that are not managed", "Gefundene, aber nicht verwaltete Pfade")
        )
        for path in existing:
            self.console.bullet(f"{path} ({path_kind(path)})")
        self.console.info(
            t(
                "These paths are not deleted automatically. Please check them manually.",
                "Diese Pfade werden nicht automatisch gelöscht. Bitte manuell prüfen.",
            )
        )

    def _print_success(self) -> None:
        assert self.manifest is not None
        self.console.section(t("Done", "Fertig"))
        self.console.success(
            t(
                "VisualopenEMS {ref} is installed.",
                "VisualopenEMS {ref} ist installiert.",
                ref=self.config.source_ref,
            )
        )
        if not self.config.no_openems:
            self.console.success(
                t(
                    "openEMS {ref} is installed.",
                    "openEMS {ref} ist installiert.",
                    ref=self.config.openems_ref,
                )
            )
        self.console.kv(t("Start", "Starten"), str(self.paths.launcher))
        self.console.kv(t("Work directory", "Arbeitsordner"), str(self.paths.work_dir))
        self.console.kv(t("Log", "Log"), str(self.runner.log_path))
        self.console.info("")
        self.console.info(
            t(
                "Note: apt packages remain installed; 'install.py uninstall' "
                "removes only the managed VisualopenEMS/openEMS files.",
                "Hinweis: apt-Pakete bleiben installiert; 'install.py uninstall' "
                "entfernt nur die verwalteten VisualopenEMS/openEMS-Dateien.",
            )
        )
