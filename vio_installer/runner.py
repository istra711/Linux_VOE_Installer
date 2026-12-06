"""Command execution with logging, dry-run support and output capture."""

from __future__ import annotations

import os
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

from .i18n import t
from .ui import Console


class CommandError(RuntimeError):
    def __init__(self, command: Sequence[str], returncode: int, output: str):
        self.command = list(command)
        self.returncode = returncode
        self.output = output
        super().__init__(
            f"Command failed with exit code {returncode}: {shlex.join(self.command)}"
        )


@dataclass(frozen=True)
class CommandResult:
    command: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    duration_s: float

    @property
    def output(self) -> str:
        if self.stdout and self.stderr:
            return self.stdout.rstrip() + "\n" + self.stderr.rstrip()
        return (self.stdout or self.stderr).rstrip()


class CommandRunner:
    def __init__(
        self,
        console: Console,
        *,
        log_path: Path | str,
        dry_run: bool = False,
        verbose: bool = False,
        privilege_command: str = "sudo",
    ) -> None:
        self.console = console
        self.log_path = Path(log_path)
        self.dry_run = dry_run
        self.verbose = verbose
        self.privilege_command = privilege_command
        self.supports_credential_cache = privilege_command == "sudo"
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_handle = self.log_path.open("a", encoding="utf-8", errors="replace")
        try:
            os.chmod(self.log_path, 0o600)
        except OSError:
            pass

    def close(self) -> None:
        try:
            self._log_handle.close()
        except OSError:
            pass

    def __enter__(self) -> "CommandRunner":
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def _log(self, text: str) -> None:
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        for line in text.splitlines() or [""]:
            self._log_handle.write(f"[{timestamp}] {line}\n")
        self._log_handle.flush()

    def _effective_args(self, args: Sequence[str | Path], sudo: bool) -> list[str]:
        command = [str(item) for item in args]
        if not command:
            raise ValueError("empty command")
        if sudo and os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() != 0:
            command = [self.privilege_command, *command]
        return command

    def run(
        self,
        args: Sequence[str | Path],
        *,
        check: bool = True,
        mutating: bool = True,
        cwd: Path | str | None = None,
        env: Mapping[str, str] | None = None,
        sudo: bool = False,
        stream: bool = False,
        echo: bool | None = None,
        timeout: float | None = None,
        description: str = "",
    ) -> CommandResult:
        command = self._effective_args(args, sudo)
        if description:
            self.console.info(description)
        if mutating and self.dry_run:
            line = shlex.join(command)
            self.console.command(f"[{t('dry run', 'Trockenlauf')}] {line}")
            self._log(f"[dry-run] {line}")
            return CommandResult(tuple(command), 0, "", "", 0.0)

        child_env = os.environ.copy()
        if env:
            child_env.update({str(k): str(v) for k, v in env.items()})
        cwd_text = str(cwd) if cwd is not None else None
        self._log(f"cwd={cwd_text or os.getcwd()} $ {shlex.join(command)}")
        if self.verbose or (echo is not None and echo):
            self.console.command(shlex.join(command))

        started = time.monotonic()
        if stream:
            return self._run_stream(
                command,
                cwd=cwd_text,
                env=child_env,
                check=check,
                timeout=timeout,
                echo=bool(echo),
            )

        try:
            proc = subprocess.run(
                command,
                cwd=cwd_text,
                env=child_env,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise CommandError(command, 127, str(exc)) from exc
        duration = time.monotonic() - started
        result = CommandResult(
            command=tuple(command),
            returncode=proc.returncode,
            stdout=proc.stdout or "",
            stderr=proc.stderr or "",
            duration_s=duration,
        )
        self._log(result.output)
        if check and proc.returncode != 0:
            self._print_failure(result)
            raise CommandError(command, proc.returncode, result.output)
        return result

    def _run_stream(
        self,
        command: list[str],
        *,
        cwd: str | None,
        env: Mapping[str, str],
        check: bool,
        timeout: float | None,
        echo: bool,
    ) -> CommandResult:
        started = time.monotonic()
        try:
            proc = subprocess.Popen(
                command,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
                bufsize=1,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise CommandError(command, 127, str(exc)) from exc

        lines: list[str] = []
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                line = line.rstrip("\n")
                lines.append(line)
                self._log(line)
                if echo:
                    self.console.emit(f"  {line}")
            returncode = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            returncode = proc.wait()
            lines.append(f"timeout after {timeout} seconds")
        duration = time.monotonic() - started
        output = "\n".join(lines)
        result = CommandResult(tuple(command), returncode, output, "", duration)
        if check and returncode != 0:
            self._print_failure(result)
            raise CommandError(command, returncode, output)
        return result

    def query(
        self,
        args: Sequence[str | Path],
        *,
        cwd: Path | str | None = None,
        timeout: float | None = 30,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        """Read-only command: still runs during a dry-run."""
        return self.run(
            args,
            check=False,
            mutating=False,
            cwd=cwd,
            timeout=timeout,
            env=env,
        )

    def query_ok(self, args: Sequence[str | Path], **kwargs) -> bool:
        return self.query(args, **kwargs).returncode == 0

    def _print_failure(self, result: CommandResult) -> None:
        output = result.output.strip().splitlines()
        self.console.error(
            t(
                "Command failed (exit {code}): {command}",
                "Befehl fehlgeschlagen (Exit {code}): {command}",
                code=result.returncode,
                command=shlex.join(result.command),
            )
        )
        for line in output[-25:]:
            self.console.emit(f"  {line}", error=True)
        if len(output) > 25:
            self.console.error(
                t(
                    "... {count} more lines are in the log: {path}",
                    "... {count} weitere Zeilen stehen im Log: {path}",
                    count=len(output) - 25,
                    path=self.log_path,
                )
            )
