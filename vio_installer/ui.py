"""Small, dependency-free terminal UI with explicit destructive defaults."""

from __future__ import annotations

import os
import sys
from typing import Iterable, Sequence

from .i18n import t


class UserAbort(RuntimeError):
    """The user explicitly cancelled the operation."""


class Console:
    def __init__(
        self,
        *,
        assume_yes: bool = False,
        dry_run: bool = False,
        verbose: bool = False,
        color: bool | None = None,
    ) -> None:
        self.assume_yes = assume_yes
        self.dry_run = dry_run
        self.verbose = verbose
        if color is None:
            color = (
                sys.stdout.isatty()
                and os.environ.get("NO_COLOR", "") == ""
                and os.environ.get("TERM", "") != "dumb"
            )
        self.color = color

    def _c(self, code: str, text: str) -> str:
        return f"\033[{code}m{text}\033[0m" if self.color else text

    def emit(self, text: str = "", *, error: bool = False) -> None:
        """Output hook; the GUI console overrides this instead of stdout."""
        print(text, file=sys.stderr if error else sys.stdout)

    def plain(self, text: str = "") -> None:
        self.emit(text)

    def info(self, text: str) -> None:
        self.emit(text)

    def detail(self, text: str) -> None:
        self.emit(f"  {text}")

    def step(self, number: int | str, text: str) -> None:
        self.emit(self._c("1;36", f"[{number}]") + f" {text}")

    def success(self, text: str) -> None:
        self.emit(self._c("1;32", "OK") + f"  {text}")

    def warning(self, text: str) -> None:
        self.emit(self._c("1;33", "WARN") + f" {text}")

    def error(self, text: str) -> None:
        self.emit(self._c("1;31", t("ERROR", "FEHLER")) + f" {text}", error=True)

    def section(self, text: str) -> None:
        self.emit("")
        self.emit(self._c("1;36", f"== {text} =="))

    def header(self, title: str, subtitle: str = "") -> None:
        self.emit("")
        self.emit(self._c("1;36", title))
        if subtitle:
            self.emit(subtitle)
        self.emit(self._c("2", "-" * max(20, min(78, len(title) + len(subtitle)))))

    def command(self, text: str) -> None:
        self.emit(self._c("2", f"$ {text}"))

    def kv(self, key: str, value: str) -> None:
        self.emit(f"  {key:<22} {value}")

    def bullet(self, text: str) -> None:
        self.emit(f"  - {text}")

    def ask_yes_no(self, question: str, *, default: bool = False, destructive: bool = False) -> bool:
        """Ask a yes/no question. --yes never approves a destructive action."""
        suffix = "[Y/n]" if default else "[y/N]"
        if self.dry_run:
            self.emit(
                f"{question} {suffix} "
                f"[{t('dry run', 'Trockenlauf')}: "
                f"{t('yes', 'ja') if default else t('no', 'nein')}]"
            )
            return default
        if self.assume_yes and not destructive:
            self.emit(
                f"{question} {suffix} [--yes: "
                f"{t('yes', 'ja') if default else t('no', 'nein')}]"
            )
            return default
        while True:
            try:
                answer = input(f"{question} {suffix} ").strip().lower()
            except EOFError as exc:
                raise UserAbort(t("No more input available.", "Keine Eingabe mehr verfügbar.")) from exc
            if not answer:
                return default
            if answer in {"y", "yes", "j", "ja"}:
                return True
            if answer in {"n", "no", "nein"}:
                return False
            self.emit(t("Please enter y/yes or n/no.", "Bitte y/yes/j/ja oder n/no/nein eingeben."))

    def ask_text(self, question: str, *, default: str = "") -> str:
        if self.assume_yes:
            self.emit(f"{question} [{default}] [--yes]")
            return default
        try:
            value = input(f"{question} [{default}] ").strip()
        except EOFError as exc:
            raise UserAbort(t("No more input available.", "Keine Eingabe mehr verfügbar.")) from exc
        return value or default

    def ask_choice(
        self,
        question: str,
        choices: Sequence[tuple[str, str]],
        *,
        default: str,
    ) -> str:
        """choices: sequence of (key, description). Returns the key."""
        keys = {key for key, _ in choices}
        if self.dry_run or self.assume_yes:
            chosen = default
            self.emit(f"{question} [{t('dry run/--yes', 'Trockenlauf/--yes')}: {chosen}]")
            return chosen
        for key, description in choices:
            self.emit(f"  [{key}] {description}")
        while True:
            try:
                answer = input(f"{question} [{default}] ").strip().lower()
            except EOFError as exc:
                raise UserAbort(t("No more input available.", "Keine Eingabe mehr verfügbar.")) from exc
            if not answer:
                return default
            if answer in keys:
                return answer
            self.emit(
                t(
                    "Please choose one of: {keys}",
                    "Bitte eine der Optionen wählen: {keys}",
                    keys=", ".join(sorted(keys)),
                )
            )

    def confirm_phrase(self, question: str, phrase: str, *, enabled: bool = True) -> bool:
        """Typed confirmation for irreversible operations."""
        if not enabled:
            return True
        if self.dry_run or self.assume_yes:
            self.emit(f"{question} [{t('dry run/--yes: confirmed', 'Trockenlauf/--yes: bestätigt')}]")
            return True
        try:
            prompt = t(
                "{question}\nType '{phrase}' to confirm: ",
                "{question}\nZum Bestätigen '{phrase}' eingeben: ",
                question=question,
                phrase=phrase,
            )
            answer = input(prompt).strip()
        except EOFError as exc:
            raise UserAbort(t("No more input available.", "Keine Eingabe mehr verfügbar.")) from exc
        return answer == phrase

    def print_list(self, items: Iterable[str], *, indent: int = 2) -> None:
        prefix = " " * indent
        for item in items:
            self.emit(f"{prefix}- {item}")
