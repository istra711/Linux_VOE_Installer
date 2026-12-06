"""Tkinter GUI for the VisualopenEMS Linux installer.

Tkinter is used deliberately: it is part of the Python standard library and
does not require PySide6 or any other package before the actual installation.
On a minimal Ubuntu installation the small ``python3-tk`` package may be
missing; ``run_gui`` offers to install it with the same conservative apt
flags as the main installer.
"""

from __future__ import annotations

import importlib
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .detect import DetectionError
from .i18n import SUPPORTED_LANGUAGES, get_language, set_language, t
from .installer import Installer, InstallerError
from .manifest import ManifestError, ManifestStore
from .model import InstallConfig, InstallPaths
from .runner import CommandError, CommandRunner
from .safety import SafetyError
from .ui import Console, UserAbort

# Loaded lazily by _load_tk(): importing this module must work on systems
# without python3-tk, because the GUI bootstrap itself needs to run first.
tk = None
ttk = None
messagebox = None
filedialog = None
simpledialog = None
scrolledtext = None


def _load_tk() -> None:
    global tk, ttk, messagebox, filedialog, simpledialog, scrolledtext
    import tkinter as _tk
    from tkinter import filedialog as _filedialog
    from tkinter import messagebox as _messagebox
    from tkinter import scrolledtext as _scrolledtext
    from tkinter import simpledialog as _simpledialog
    from tkinter import ttk as _ttk

    tk = _tk
    ttk = _ttk
    messagebox = _messagebox
    filedialog = _filedialog
    simpledialog = _simpledialog
    scrolledtext = _scrolledtext


def _display_available() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _ask_tk_install() -> bool:
    question = t(
        "The GUI needs Tkinter (package python3-tk), which is missing on this "
        "system.\n\nInstall it now with apt-get install --no-remove --no-upgrade?",
        "Die GUI benötigt Tkinter (Paket python3-tk), das auf diesem System "
        "fehlt.\n\nJetzt mit apt-get install --no-remove --no-upgrade installieren?",
    )
    if sys.stdin.isatty():
        print()
        print(question)
        try:
            answer = input(
                t("Install python3-tk now? [y/N] ", "python3-tk jetzt installieren? [y/N] ")
            ).strip().lower()
        except EOFError:
            answer = ""
        return answer in {"y", "yes", "j", "ja"}
    zenity = shutil.which("zenity")
    if zenity:
        try:
            result = subprocess.run(
                [
                    zenity,
                    "--question",
                    "--title=VisualopenEMS Installer",
                    "--text=" + question,
                    "--ok-label=" + t("Install", "Installieren"),
                    "--cancel-label=" + t("Cancel", "Abbrechen"),
                ],
                check=False,
            )
            return result.returncode == 0
        except OSError:
            pass
    kdialog = shutil.which("kdialog")
    if kdialog:
        try:
            result = subprocess.run(
                [
                    kdialog,
                    "--title",
                    "VisualopenEMS Installer",
                    "--yesno",
                    question,
                ],
                check=False,
            )
            return result.returncode == 0
        except OSError:
            pass
    return False


def _install_tkinter() -> bool:
    """Offer the one-time python3-tk installation before the GUI starts."""
    print()
    print(
        t(
            "The GUI needs Tkinter (package python3-tk), which is missing on this system.",
            "Die GUI benötigt Tkinter (Paket python3-tk), das auf diesem System fehlt.",
        )
    )
    print(
        t(
            "It can be installed now with the same safe apt options:",
            "Es kann jetzt mit denselben sicheren apt-Optionen installiert werden:",
        )
    )
    print("  apt-get install -y --no-remove --no-upgrade python3-tk")
    if not _ask_tk_install():
        print(
            t(
                "Please install it first: sudo apt install python3-tk",
                "Bitte zuerst installieren: sudo apt install python3-tk",
            )
        )
        return False
    command = [
        "env",
        "DEBIAN_FRONTEND=noninteractive",
        "apt-get",
        "install",
        "-y",
        "--no-remove",
        "--no-upgrade",
        "-o",
        "Dpkg::Options::=--force-confdef",
        "-o",
        "Dpkg::Options::=--force-confold",
        "python3-tk",
    ]
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        if sys.stdin.isatty():
            command = ["sudo", *command]
        elif shutil.which("pkexec"):
            command = ["pkexec", *command]
        else:
            print(
                t(
                    "Without a terminal, pkexec is required for apt permission. "
                    "Start from a terminal or install python3-tk manually.",
                    "Ohne Terminal wird pkexec für die apt-Berechtigung benötigt. "
                    "Bitte aus einem Terminal starten oder python3-tk manuell installieren.",
                )
            )
            return False
    try:
        result = subprocess.run(command, check=False)
    except OSError as exc:
        print(
            t(
                "python3-tk could not be installed: {error}",
                "python3-tk konnte nicht installiert werden: {error}",
                error=exc,
            )
        )
        return False
    if result.returncode != 0:
        print(
            t(
                "python3-tk installation failed.",
                "python3-tk-Installation fehlgeschlagen.",
            )
        )
        return False
    importlib.invalidate_caches()
    return True


def _ensure_tkinter(allow_apt: bool = True) -> bool:
    try:
        import tkinter  # noqa: F401
        return True
    except ImportError:
        if not allow_apt:
            print(
                t(
                    "Tkinter is missing. Please install python3-tk manually.",
                    "Tkinter fehlt. Bitte python3-tk manuell installieren.",
                )
            )
            return False
        if not _install_tkinter():
            return False
        try:
            import tkinter  # noqa: F401
            return True
        except ImportError as exc:
            print(
                t(
                    "Tkinter cannot be imported after installation: {error}",
                    "Tkinter ist nach der Installation nicht importierbar: {error}",
                    error=exc,
                )
            )
            return False


@dataclass
class _Question:
    kind: str
    text: str
    default: Any = None
    choices: tuple[tuple[str, str], ...] = ()
    phrase: str = ""
    result: Any = None
    cancelled: bool = False
    event: threading.Event = field(default_factory=threading.Event)


class GuiConsole(Console):
    """Console adapter that sends output and questions to the Tk main thread."""

    def __init__(
        self,
        output_queue: queue.Queue,
        question_queue: queue.Queue,
        *,
        dry_run: bool = False,
        verbose: bool = True,
    ) -> None:
        super().__init__(
            assume_yes=False,
            dry_run=dry_run,
            verbose=verbose,
            color=False,
        )
        self.output_queue = output_queue
        self.question_queue = question_queue
        self._pending: list[_Question] = []
        self._pending_lock = threading.Lock()

    def _put(self, text: str, tag: str = "info") -> None:
        self.output_queue.put((text, tag))

    def emit(self, text: str = "", *, error: bool = False) -> None:
        self._put(text, "error" if error else "info")

    def warning(self, text: str) -> None:
        self._put(f"WARN  {text}", "warn")

    def success(self, text: str) -> None:
        self._put(f"OK    {text}", "ok")

    def error(self, text: str) -> None:
        self._put(f"{t('ERROR', 'FEHLER')} {text}", "error")

    def _ask(self, question: _Question) -> Any:
        with self._pending_lock:
            self._pending.append(question)
        self.question_queue.put(question)
        question.event.wait()
        with self._pending_lock:
            if question in self._pending:
                self._pending.remove(question)
        if question.cancelled:
            raise UserAbort(
                t("Question cancelled in the GUI.", "Rückfrage im GUI abgebrochen.")
            )
        return question.result

    def ask_yes_no(self, question: str, *, default: bool = False, destructive: bool = False) -> bool:
        if self.dry_run:
            self.emit(
                t(
                    "{question} [dry run: {answer}]",
                    "{question} [Trockenlauf: {answer}]",
                    question=question,
                    answer=t("yes", "ja") if default else t("no", "nein"),
                )
            )
            return default
        if self.assume_yes and not destructive:
            return default
        return bool(
            self._ask(_Question("yesno", question, default=default))
        )

    def ask_text(self, question: str, *, default: str = "") -> str:
        if self.dry_run or self.assume_yes:
            return default
        return str(self._ask(_Question("text", question, default=default)) or default)

    def ask_choice(
        self,
        question: str,
        choices: Sequence[tuple[str, str]],
        *,
        default: str,
    ) -> str:
        if self.dry_run or self.assume_yes:
            self.emit(
                t(
                    "{question} [dry run/--yes: {answer}]",
                    "{question} [Trockenlauf/--yes: {answer}]",
                    question=question,
                    answer=default,
                )
            )
            return default
        return str(
            self._ask(
                _Question(
                    "choice",
                    question,
                    default=default,
                    choices=tuple(choices),
                )
            )
        )

    def confirm_phrase(self, question: str, phrase: str, *, enabled: bool = True) -> bool:
        if not enabled or self.dry_run or self.assume_yes:
            return True
        return bool(
            self._ask(
                _Question(
                    "phrase",
                    question,
                    default=False,
                    phrase=phrase,
                )
            )
        )

    def cancel_pending(self) -> None:
        with self._pending_lock:
            pending = list(self._pending)
        for question in pending:
            question.cancelled = True
            question.event.set()


class _ChoiceDialog:
    def __init__(
        self,
        parent,
        question: str,
        choices: Sequence[tuple[str, str]],
        default: str,
    ) -> None:
        self.result: str | None = None
        self.top = tk.Toplevel(parent)
        self.top.title(t("Question", "Rückfrage"))
        self.top.transient(parent)
        self.top.resizable(False, False)
        body = ttk.Frame(self.top, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=question, wraplength=520, justify="left").pack(
            anchor="w", pady=(0, 10)
        )
        self.var = tk.StringVar(value=default)
        for key, description in choices:
            ttk.Radiobutton(
                body,
                text=f"{key}: {description}",
                value=key,
                variable=self.var,
            ).pack(anchor="w", pady=2)
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(
            buttons, text=t("Cancel", "Abbrechen"), command=self._cancel
        ).pack(side="right", padx=(6, 0))
        ttk.Button(buttons, text="OK", command=self._ok).pack(side="right")
        self.top.protocol("WM_DELETE_WINDOW", self._cancel)
        self.top.bind("<Escape>", lambda _event: self._cancel())
        self.top.update_idletasks()
        self.top.geometry(
            f"+{parent.winfo_rootx() + 80}+{parent.winfo_rooty() + 80}"
        )
        self.top.grab_set()
        self.top.focus_force()
        self.top.wait_window()

    def _ok(self) -> None:
        self.result = self.var.get()
        self.top.destroy()

    def _cancel(self) -> None:
        self.result = None
        self.top.destroy()


class _PhraseDialog:
    def __init__(self, parent, question: str, phrase: str) -> None:
        self.phrase = phrase
        self.result = False
        self.top = tk.Toplevel(parent)
        self.top.title(t("Confirmation", "Bestätigung"))
        self.top.transient(parent)
        self.top.resizable(False, False)
        body = ttk.Frame(self.top, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=question, wraplength=520, justify="left").pack(
            anchor="w", pady=(0, 6)
        )
        ttk.Label(
            body,
            text=t(
                "Type “{phrase}” to confirm:",
                "Zum Bestätigen „{phrase}“ eingeben:",
                phrase=phrase,
            ),
            font=("TkDefaultFont", 9, "bold"),
        ).pack(anchor="w", pady=(0, 4))
        self.entry = ttk.Entry(body, width=32)
        self.entry.pack(anchor="w")
        self.entry.focus_set()
        self.entry.bind("<Return>", lambda _event: self._ok())
        self.top.bind("<Escape>", lambda _event: self._cancel())
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(
            buttons, text=t("Cancel", "Abbrechen"), command=self._cancel
        ).pack(side="right", padx=(6, 0))
        ttk.Button(
            buttons, text=t("Confirm deletion", "Löschen bestätigen"), command=self._ok
        ).pack(side="right")
        self.top.protocol("WM_DELETE_WINDOW", self._cancel)
        self.top.grab_set()
        self.top.focus_force()
        self.top.wait_window()

    def _ok(self) -> None:
        if self.entry.get().strip() != self.phrase:
            messagebox.showerror(
                t("Confirmation", "Bestätigung"),
                t(
                    "The text does not match. Expected: {phrase}",
                    "Der Text stimmt nicht. Erwartet: {phrase}",
                    phrase=self.phrase,
                ),
                parent=self.top,
            )
            self.entry.focus_set()
            return
        self.result = True
        self.top.destroy()

    def _cancel(self) -> None:
        self.result = False
        self.top.destroy()


class InstallerApp:
    def __init__(
        self,
        initial_action: str = "install",
        initial_config: InstallConfig | None = None,
    ) -> None:
        self.initial_action = initial_action
        self.root = tk.Tk()
        self.root.title(f"VisualopenEMS Installer {__version__}")
        self.root.geometry("1000x780")
        self.root.minsize(820, 640)
        try:
            ttk.Style().theme_use("clam")
        except Exception:
            pass

        self.output_queue: queue.Queue = queue.Queue()
        self.question_queue: queue.Queue = queue.Queue()
        self.done_queue: queue.Queue = queue.Queue()
        self.console: GuiConsole | None = None
        self.running = False
        self.exit_code = 0
        self._log_text = ""

        defaults = InstallPaths.defaults()
        cfg = initial_config or InstallConfig()
        try:
            existing = ManifestStore(defaults.state_dir).load()
        except ManifestError:
            existing = None
        existing_cache = (
            existing.cache_paths[0] if existing and existing.cache_paths else None
        )
        self.base_dir = tk.StringVar(
            value=cfg.base_dir
            or (existing.base_dir if existing else "")
            or str(defaults.base_dir)
        )
        self.openems_prefix = tk.StringVar(
            value=cfg.openems_prefix
            or (existing.openems_prefix if existing else "")
            or str(defaults.openems_prefix)
        )
        self.openems_cache = tk.StringVar(
            value=cfg.openems_cache
            or existing_cache
            or str(defaults.build_cache)
        )
        self.python_path = tk.StringVar(value=cfg.python or sys.executable)
        self.source_ref = tk.StringVar(value=cfg.source_ref)
        self.openems_ref = tk.StringVar(value=cfg.openems_ref)
        self.source_repo = cfg.source_repo
        self.openems_repo = cfg.openems_repo
        self.min_free_gb = tk.StringVar(value=str(cfg.min_free_gb or 0))

        self.install_openems = tk.BooleanVar(value=not cfg.no_openems)
        self.install_freecad = tk.BooleanVar(value=bool(cfg.freecad))
        self.install_ffmpeg = tk.BooleanVar(
            value=True if cfg.ffmpeg is None else bool(cfg.ffmpeg)
        )
        self.no_apt = tk.BooleanVar(value=cfg.no_apt)
        self.dry_run = tk.BooleanVar(value=cfg.dry_run)
        self.allow_untested_os = tk.BooleanVar(value=cfg.allow_untested_os)
        self.allow_untested_python = tk.BooleanVar(value=cfg.allow_untested_python)
        self.remove_work = tk.BooleanVar(value=cfg.remove_work)
        self.purge_cache = tk.BooleanVar(value=cfg.purge_cache)
        self.purge = tk.BooleanVar(value=cfg.purge)

        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._poll)
        self._append_log(
            t(
                f"VisualopenEMS Linux Installer {__version__}\n"
                f"Code: {Path(__file__).resolve().parent}\n"
                "Run \"Check plan\" (dry run) first, then install.\n",
                f"VisualopenEMS Linux-Installer {__version__}\n"
                f"Code: {Path(__file__).resolve().parent}\n"
                "Erst „Plan prüfen“ (Trockenlauf) ausführen, dann installieren.\n",
            ),
            "info",
        )
        self._refresh_state()
        if initial_action == "status":
            self.root.after(300, self.on_status)

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=0)

        self.paned = ttk.Panedwindow(self.root, orient=tk.VERTICAL)
        self.paned.grid(row=0, column=0, sticky="nsew")

        form_pane = ttk.Frame(self.paned)
        form_pane.columnconfigure(0, weight=1)
        form_pane.rowconfigure(0, weight=1)
        self.form_canvas = tk.Canvas(
            form_pane,
            highlightthickness=0,
            borderwidth=0,
            background=self.root.cget("background"),
        )
        self.form_canvas.grid(row=0, column=0, sticky="nsew")
        form_scroll = ttk.Scrollbar(
            form_pane, orient="vertical", command=self.form_canvas.yview
        )
        form_scroll.grid(row=0, column=1, sticky="ns")
        self.form_canvas.configure(yscrollcommand=form_scroll.set)

        outer = ttk.Frame(self.form_canvas, padding=12)
        outer.columnconfigure(0, weight=1)
        self._form_window = self.form_canvas.create_window(
            (0, 0), window=outer, anchor="nw"
        )
        outer.bind("<Configure>", self._update_form_scrollregion)
        self.form_canvas.bind("<Configure>", self._resize_form_canvas)
        self.paned.add(form_pane, weight=4)

        log_pane = ttk.Frame(self.paned)
        log_pane.columnconfigure(0, weight=1)
        log_pane.rowconfigure(0, weight=1)
        self.paned.add(log_pane, weight=2)
        self._log_pane = log_pane

        title_frame = ttk.Frame(outer)
        title_frame.grid(row=0, column=0, sticky="w")
        title = ttk.Label(
            title_frame,
            text=t(
                "Install VisualopenEMS on Linux",
                "VisualopenEMS unter Linux installieren",
            ),
            font=("TkDefaultFont", 15, "bold"),
        )
        title.pack(side="left")
        self.version_label = ttk.Label(
            title_frame,
            text=f"Version {__version__}",
            font=("TkDefaultFont", 9, "bold"),
            foreground="#4a6fa5",
        )
        self.version_label.pack(side="left", padx=(12, 0), pady=(4, 0))
        language_frame = ttk.Frame(outer)
        language_frame.grid(row=0, column=1, sticky="e")
        ttk.Label(language_frame, text=t("Language", "Sprache")).pack(
            side="left", padx=(0, 4)
        )
        self.language_combo = ttk.Combobox(
            language_frame,
            values=list(SUPPORTED_LANGUAGES.values()),
            state="readonly",
            width=10,
        )
        self.language_combo.set(SUPPORTED_LANGUAGES.get(get_language(), "English"))
        self.language_combo.pack(side="left")
        self.language_combo.bind("<<ComboboxSelected>>", self._on_language_changed)
        ttk.Label(
            outer,
            text=t(
                "User-local installation with venv, openEMS 0.37, safety checks "
                "and confirmation prompts.",
                "Benutzereigene Installation mit venv, openEMS 0.37, "
                "Sicherheitsprüfungen und Rückfragen.",
            ),
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(2, 10))

        targets = ttk.LabelFrame(outer, text=t("Targets", "Ziele"), padding=10)
        targets.grid(row=2, column=0, columnspan=2, sticky="ew")
        targets.columnconfigure(1, weight=1)
        self._path_row(targets, 0, t("Base directory", "Basisordner"), self.base_dir, True)
        self._path_row(
            targets, 1, t("openEMS prefix", "openEMS-Prefix"), self.openems_prefix, True
        )
        self._path_row(
            targets, 2, t("openEMS cache", "openEMS-Cache"), self.openems_cache, True
        )
        self._path_row(targets, 3, "Python", self.python_path, False)

        versions = ttk.LabelFrame(outer, text=t("Versions", "Versionen"), padding=10)
        versions.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        versions.columnconfigure(1, weight=1)
        versions.columnconfigure(3, weight=1)
        ttk.Label(versions, text="VisualopenEMS").grid(row=0, column=0, sticky="w")
        ttk.Entry(versions, textvariable=self.source_ref, width=24).grid(
            row=0, column=1, sticky="ew", padx=(6, 18)
        )
        ttk.Label(versions, text="openEMS").grid(row=0, column=2, sticky="w")
        ttk.Entry(versions, textvariable=self.openems_ref, width=24).grid(
            row=0, column=3, sticky="ew", padx=(6, 0)
        )

        options = ttk.LabelFrame(outer, text=t("Options", "Optionen"), padding=10)
        options.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        for column in range(3):
            options.columnconfigure(column, weight=1)
        ttk.Checkbutton(
            options,
            text=t("Build openEMS/CSXCAD", "openEMS/CSXCAD bauen"),
            variable=self.install_openems,
        ).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(
            options,
            text=t("FreeCAD via apt", "FreeCAD per apt"),
            variable=self.install_freecad,
        ).grid(row=0, column=1, sticky="w")
        ttk.Checkbutton(
            options,
            text=t("FFmpeg via apt", "FFmpeg per apt"),
            variable=self.install_ffmpeg,
        ).grid(row=0, column=2, sticky="w")
        ttk.Checkbutton(
            options,
            text=t("Dry run (change nothing)", "Trockenlauf (nichts ändern)"),
            variable=self.dry_run,
        ).grid(row=1, column=0, sticky="w")
        ttk.Checkbutton(
            options,
            text=t("No apt packages (--no-apt)", "Keine apt-Pakete (--no-apt)"),
            variable=self.no_apt,
        ).grid(row=1, column=1, sticky="w")
        ttk.Checkbutton(
            options,
            text=t("Allow untested OS", "Untested OS erlauben"),
            variable=self.allow_untested_os,
        ).grid(row=1, column=2, sticky="w")
        ttk.Checkbutton(
            options,
            text=t("Allow untested Python", "Untested Python erlauben"),
            variable=self.allow_untested_python,
        ).grid(row=2, column=0, sticky="w")
        ttk.Label(options, text=t("Minimum free (GB):", "Mindestens frei (GB):")).grid(
            row=2, column=1, sticky="e", padx=(0, 6)
        )
        ttk.Spinbox(
            options, from_=0, to=100, textvariable=self.min_free_gb, width=8
        ).grid(row=2, column=2, sticky="w")

        uninstall_box = ttk.LabelFrame(
            outer, text=t("Uninstall options", "Nur für Deinstallation"), padding=10
        )
        uninstall_box.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Checkbutton(
            uninstall_box,
            text=t("Delete work data/templates", "Arbeitsdaten/Templates löschen"),
            variable=self.remove_work,
        ).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(
            uninstall_box,
            text=t("Delete build cache", "Build-Cache löschen"),
            variable=self.purge_cache,
        ).grid(row=0, column=1, sticky="w")
        ttk.Checkbutton(
            uninstall_box,
            text=t(
                "Delete permanently (also logs/state)",
                "Endgültig löschen (auch Logs/Status)",
            ),
            variable=self.purge,
        ).grid(row=0, column=2, sticky="w")

        buttons = ttk.Frame(outer)
        buttons.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(10, 4))
        self.btn_plan = ttk.Button(
            buttons, text=t("Check plan", "Plan prüfen"), command=self.on_plan
        )
        self.btn_plan.pack(side="left")
        self.btn_install = ttk.Button(
            buttons, text=t("Install", "Installieren"), command=self.on_install
        )
        self.btn_install.pack(side="left", padx=(6, 0))
        self.btn_reinstall = ttk.Button(
            buttons, text=t("Reinstall", "Neu installieren"), command=self.on_reinstall
        )
        self.btn_reinstall.pack(side="left", padx=(6, 0))
        self.btn_uninstall = ttk.Button(
            buttons, text=t("Uninstall", "Deinstallieren"), command=self.on_uninstall
        )
        self.btn_uninstall.pack(side="left", padx=(6, 0))
        self.btn_status = ttk.Button(
            buttons, text=t("Status", "Status"), command=self.on_status
        )
        self.btn_status.pack(side="left", padx=(6, 0))
        ttk.Button(
            buttons, text=t("Save log", "Log speichern"), command=self.on_save_log
        ).pack(side="right")
        ttk.Button(
            buttons, text=t("Clear log", "Log leeren"), command=self.on_clear_log
        ).pack(side="right", padx=(0, 6))

        self.progress = ttk.Progressbar(outer, mode="indeterminate")
        self.progress.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(2, 6))

        log_frame = ttk.LabelFrame(self._log_pane, text=t("Log", "Log"), padding=4)
        log_frame.grid(row=0, column=0, sticky="nsew")
        self.log = scrolledtext.ScrolledText(
            log_frame,
            height=16,
            wrap="word",
            state="disabled",
            font=("TkFixedFont", 9),
        )
        self.log.pack(fill="both", expand=True)
        self.log.tag_configure("error", foreground="#b00020")
        self.log.tag_configure("warn", foreground="#9a6700")
        self.log.tag_configure("ok", foreground="#1a7f37")
        self.log.tag_configure("info", foreground="#202124")

        self.status_var = tk.StringVar(value=t("Ready.", "Bereit."))
        ttk.Label(self.root, textvariable=self.status_var, anchor="w", padding=(12, 4)).grid(
            row=1, column=0, sticky="ew"
        )
        self._bind_form_mousewheel(outer)
        self.form_canvas.bind("<MouseWheel>", self._on_form_mousewheel, add="+")
        self.form_canvas.bind("<Button-4>", self._on_form_mousewheel, add="+")
        self.form_canvas.bind("<Button-5>", self._on_form_mousewheel, add="+")
        self.root.after(120, self._set_initial_sash)

    def _update_form_scrollregion(self, _event=None) -> None:
        try:
            self.form_canvas.configure(scrollregion=self.form_canvas.bbox("all"))
        except Exception:
            pass

    def _resize_form_canvas(self, event) -> None:
        try:
            self.form_canvas.itemconfigure(self._form_window, width=event.width)
        except Exception:
            pass
        self._update_form_scrollregion()

    def _bind_form_mousewheel(self, widget) -> None:
        for child in widget.winfo_children():
            self._bind_form_mousewheel(child)
        try:
            widget.bind("<MouseWheel>", self._on_form_mousewheel, add="+")
            widget.bind("<Button-4>", self._on_form_mousewheel, add="+")
            widget.bind("<Button-5>", self._on_form_mousewheel, add="+")
        except Exception:
            pass

    def _on_form_mousewheel(self, event):
        if getattr(event, "num", None) == 4:
            step = -1
        elif getattr(event, "num", None) == 5:
            step = 1
        else:
            delta = int(getattr(event, "delta", 0) or 0)
            step = -1 if delta > 0 else 1
        self.form_canvas.yview_scroll(step, "units")
        return "break"

    def _set_initial_sash(self) -> None:
        try:
            height = self.paned.winfo_height()
            if height > 100:
                self.paned.sashpos(0, max(260, int(height * 0.62)))
        except Exception:
            pass

    def _path_row(self, parent, row: int, label: str, variable, directory: bool) -> None:
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=2)
        ttk.Entry(parent, textvariable=variable).grid(
            row=row, column=1, sticky="ew", padx=(6, 6), pady=2
        )
        ttk.Button(
            parent,
            text=t("Choose…", "Wählen…"),
            command=lambda: self._browse(variable, directory),
        ).grid(row=row, column=2, sticky="e", pady=2)

    def _browse(self, variable, directory: bool) -> None:
        current = Path(variable.get()).expanduser()
        initial = current if current.exists() else current.parent
        if directory:
            chosen = filedialog.askdirectory(
                parent=self.root,
                initialdir=str(initial) if initial.exists() else str(Path.home()),
                title=t("Choose folder", "Ordner wählen"),
            )
        else:
            chosen = filedialog.askopenfilename(
                parent=self.root,
                initialdir=str(initial.parent) if initial.parent.exists() else str(Path.home()),
                title=t("Choose Python interpreter", "Python-Interpreter wählen"),
            )
        if chosen:
            variable.set(chosen)

    # ------------------------------------------------------------------ actions
    def _config(self, action: str, *, force_dry_run: bool = False) -> InstallConfig:
        try:
            minimum = float(self.min_free_gb.get().replace(",", "."))
        except ValueError:
            raise InstallerError(
                t(
                    "Minimum free space is not a number.",
                    "Mindestens freier Speicher ist keine Zahl.",
                )
            ) from None
        return InstallConfig(
            action=action,
            dry_run=bool(self.dry_run.get() or force_dry_run),
            assume_yes=False,
            verbose=True,
            no_apt=bool(self.no_apt.get()),
            no_openems=not bool(self.install_openems.get()),
            freecad=bool(self.install_freecad.get()),
            ffmpeg=bool(self.install_ffmpeg.get()),
            remove_work=bool(self.remove_work.get()),
            purge_cache=bool(self.purge_cache.get()),
            purge=bool(self.purge.get()),
            source_repo=self.source_repo,
            source_ref=self.source_ref.get().strip() or "v0.14.0",
            openems_repo=self.openems_repo,
            openems_ref=self.openems_ref.get().strip() or "v0.37.0",
            python=self.python_path.get().strip() or None,
            base_dir=self.base_dir.get().strip() or None,
            openems_prefix=self.openems_prefix.get().strip() or None,
            openems_cache=self.openems_cache.get().strip() or None,
            min_free_gb=minimum,
            allow_untested_os=bool(self.allow_untested_os.get()),
            allow_untested_python=bool(self.allow_untested_python.get()),
        )

    def on_plan(self) -> None:
        self._start("install", force_dry_run=True)

    def on_install(self) -> None:
        self._start("install")

    def on_reinstall(self) -> None:
        self._start("reinstall")

    def on_uninstall(self) -> None:
        self._start("uninstall")

    def on_status(self) -> None:
        self._start("status", force_dry_run=False)

    def _start(self, action: str, *, force_dry_run: bool = False) -> None:
        if self.running:
            return
        try:
            config = self._config(action, force_dry_run=force_dry_run)
        except InstallerError as exc:
            messagebox.showerror(t("Input", "Eingabe"), str(exc), parent=self.root)
            return
        paths = InstallPaths.defaults(
            home=Path.home(),
            base_dir=config.base_dir,
            openems_prefix=config.openems_prefix,
            openems_cache=config.openems_cache,
        )
        store = ManifestStore(paths.state_dir)
        log_root = paths.log_dir
        if config.dry_run or action == "status":
            log_root = Path(tempfile.gettempdir()) / "visualopenems-installer-gui"
        log_path = log_root / f"gui-{action}.log"
        self.console = GuiConsole(
            self.output_queue,
            self.question_queue,
            dry_run=config.dry_run,
            verbose=True,
        )
        self._set_running(True)
        action_label = {
            "install": t("INSTALL", "INSTALLATION"),
            "reinstall": t("REINSTALL", "NEUINSTALLATION"),
            "uninstall": t("UNINSTALL", "DEINSTALLATION"),
            "status": t("STATUS", "STATUS"),
        }.get(action, action.upper())
        self._append_log(
            t(
                "\n--- {action} starts ---\nLog: {log}\n",
                "\n--- {action} startet ---\nLog: {log}\n",
                action=action_label,
                log=log_path,
            ),
            "info",
        )
        self.status_var.set(
            t("{action} running ...", "{action} läuft ...", action=action_label)
        )

        def worker() -> None:
            code = 1
            runner = None
            privilege = "sudo"
            if not sys.stdin.isatty() and shutil.which("pkexec"):
                privilege = "pkexec"
                self.console.info(
                    t(
                        "Note: GUI without a terminal; apt uses pkexec "
                        "(PolicyKit password dialog).",
                        "Hinweis: GUI ohne Terminal; apt verwendet pkexec "
                        "(PolicyKit-Passwortdialog).",
                    )
                )
            try:
                runner = CommandRunner(
                    self.console,
                    log_path=log_path,
                    dry_run=config.dry_run,
                    verbose=True,
                    privilege_command=privilege,
                )
                installer = Installer(config, self.console, paths, store, runner)
                code = int(installer.run())
            except UserAbort as exc:
                self.console.warning(
                    t("Cancelled: {reason}", "Abgebrochen: {reason}", reason=exc)
                )
                code = 1
            except (
                InstallerError,
                SafetyError,
                CommandError,
                DetectionError,
                ManifestError,
                OSError,
            ) as exc:
                self.console.error(str(exc))
                code = 1
            except Exception:
                self.console.error(traceback.format_exc())
                code = 1
            finally:
                if runner is not None:
                    runner.close()
                self.done_queue.put(code)

        threading.Thread(target=worker, name="visualopenems-installer", daemon=True).start()

    def _set_running(self, running: bool) -> None:
        self.running = running
        state = "disabled" if running else "normal"
        for button in (
            self.btn_plan,
            self.btn_install,
            self.btn_reinstall,
            self.btn_uninstall,
            self.btn_status,
        ):
            button.configure(state=state)
        if running:
            self.progress.start(12)
        else:
            self.progress.stop()

    # -------------------------------------------------------------------- poll
    def _poll(self) -> None:
        try:
            while True:
                text, tag = self.output_queue.get_nowait()
                self._append_log(text + "\n", tag)
        except queue.Empty:
            pass
        try:
            question = self.question_queue.get_nowait()
            self._answer_question(question)
        except queue.Empty:
            pass
        try:
            code = self.done_queue.get_nowait()
        except queue.Empty:
            code = None
        if code is not None:
            self.exit_code = int(code)
            self._set_running(False)
            if code == 0:
                self.status_var.set(t("Done.", "Fertig."))
                self._append_log(f"\n{t('Done.', 'Fertig.')}\n", "ok")
            else:
                self.status_var.set(
                    t(
                        "Finished with an error (exit {code}).",
                        "Beendet mit Fehler (Exit {code}).",
                        code=code,
                    )
                )
                self._append_log(
                    t(
                        "\nFinished with exit {code}.\n",
                        "\nBeendet mit Exit {code}.\n",
                        code=code,
                    ),
                    "error",
                )
            self._refresh_state()
        self.root.after(100, self._poll)

    def _answer_question(self, question: _Question) -> None:
        try:
            if question.kind == "yesno":
                question.result = messagebox.askyesno(
                    t("Question", "Rückfrage"),
                    question.text,
                    icon="question",
                    default="yes" if question.default else "no",
                    parent=self.root,
                )
            elif question.kind == "choice":
                dialog = _ChoiceDialog(
                    self.root,
                    question.text,
                    question.choices,
                    str(question.default),
                )
                if dialog.result is None:
                    question.cancelled = True
                else:
                    question.result = dialog.result
            elif question.kind == "text":
                result = simpledialog.askstring(
                    t("Input", "Eingabe"),
                    question.text,
                    initialvalue=str(question.default),
                    parent=self.root,
                )
                if result is None:
                    question.cancelled = True
                else:
                    question.result = result
            elif question.kind == "phrase":
                dialog = _PhraseDialog(self.root, question.text, question.phrase)
                question.result = bool(dialog.result)
        except Exception as exc:  # noqa: BLE001 - never leave the worker blocked
            question.cancelled = True
            self._append_log(
                t(
                    "Question failed: {error}\n",
                    "Rückfrage fehlgeschlagen: {error}\n",
                    error=exc,
                ),
                "error",
            )
        finally:
            question.event.set()

    # -------------------------------------------------------------------- log
    def _append_log(self, text: str, tag: str = "info") -> None:
        self._log_text += text
        self.log.configure(state="normal")
        self.log.insert("end", text, tag)
        self.log.see("end")
        self.log.configure(state="disabled")

    def on_save_log(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title=t("Save log", "Log speichern"),
            defaultextension=".txt",
            filetypes=[
                (t("Text", "Text"), "*.txt"),
                (t("All files", "Alle Dateien"), "*.*"),
            ],
        )
        if not path:
            return
        try:
            Path(path).write_text(self._log_text, encoding="utf-8")
            self.status_var.set(
                t("Log saved: {path}", "Log gespeichert: {path}", path=path)
            )
        except OSError as exc:
            messagebox.showerror(
                t("Save log", "Log speichern"), str(exc), parent=self.root
            )

    def on_clear_log(self) -> None:
        self._log_text = ""
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _refresh_state(self) -> None:
        paths = InstallPaths.defaults()
        try:
            manifest = ManifestStore(paths.state_dir).load()
        except ManifestError:
            manifest = None
        if manifest is None:
            self.status_var.set(
                t(
                    "No managed installation found.",
                    "Keine verwaltete Installation gefunden.",
                )
            )
        else:
            self.status_var.set(
                t(
                    "Installed: {ref} (status: {status})",
                    "Installiert: {ref} (Status: {status})",
                    ref=manifest.visualopenems_ref,
                    status=manifest.status,
                )
            )

    # ------------------------------------------------------------------- close
    def _on_close(self) -> None:
        if self.running:
            messagebox.showwarning(
                t("Installation running", "Installation läuft"),
                t(
                    "Please wait until the current operation has finished. "
                    "Interrupting a build can leave files behind.",
                    "Bitte warten, bis der aktuelle Vorgang beendet ist. "
                    "Ein Abbruch mitten im Build kann Dateien zurücklassen.",
                ),
                parent=self.root,
            )
            return
        self.root.destroy()

    def _on_language_changed(self, _event=None) -> None:
        if self.running:
            self.language_combo.set(
                SUPPORTED_LANGUAGES.get(get_language(), "English")
            )
            return
        label = self.language_combo.get()
        code = next(
            (key for key, value in SUPPORTED_LANGUAGES.items() if value == label),
            get_language(),
        )
        if code == get_language():
            return
        set_language(code)
        old_log = self._log_text
        for child in self.root.winfo_children():
            child.destroy()
        self._build()
        self._log_text = ""
        self._append_log(old_log, "info")
        self._refresh_state()

    def run(self) -> int:
        self.root.mainloop()
        return self.exit_code


def run_gui(
    initial_action: str = "install",
    *,
    initial_config: InstallConfig | None = None,
    language: str | None = None,
    allow_apt: bool = True,
) -> int:
    if language:
        set_language(language)
    if not sys.platform.startswith("linux"):
        print(t("The installer GUI runs on Linux only.", "Die GUI des Installers läuft nur unter Linux."))
        return 1
    if not _display_available():
        print(
            t(
                "No graphical session found (DISPLAY/WAYLAND_DISPLAY missing). "
                "Use the CLI: python3 install.py",
                "Keine grafische Sitzung gefunden (DISPLAY/WAYLAND_DISPLAY fehlt). "
                "Bitte die CLI verwenden: python3 install.py",
            )
        )
        return 1
    if not _ensure_tkinter(allow_apt=allow_apt):
        return 1
    try:
        _load_tk()
        app = InstallerApp(
            initial_action=initial_action,
            initial_config=initial_config,
        )
        return app.run()
    except Exception as exc:  # noqa: BLE001 - Tk can fail on exotic displays
        print(
            t(
                "GUI could not be started: {error}",
                "GUI konnte nicht gestartet werden: {error}",
                error=exc,
            )
        )
        return 1
