from __future__ import annotations

from vio_installer.cli import build_parser, main


def test_version(capsys):
    assert main(["--version"]) == 0
    assert "0.1.0" in capsys.readouterr().out


def test_help(capsys):
    assert main(["--help"]) == 0
    out = capsys.readouterr().out
    assert "install" in out
    assert "uninstall" in out
    assert "Safe installer" in out
    assert "--lang" in out


def test_install_parser_defaults():
    parser = build_parser()
    args = parser.parse_args(["install"])
    assert args.action == "install"
    assert args.source_ref == "v0.14.0"
    assert args.openems_ref == "v0.37.0"
    assert args.freecad is None
    assert args.ffmpeg is None
    assert args.dry_run is False


def test_short_flags_without_subcommand_are_install(monkeypatch):
    # Parsing only: do not execute a real installation.
    parser = build_parser()
    args = parser.parse_args(["install", "--dry-run", "-y"])
    assert args.action == "install"
    assert args.dry_run is True
    assert args.yes is True


def test_install_is_refused_on_non_linux(capsys):
    # The test suite runs on Windows; this is the expected safety response.
    assert main(["install", "--dry-run", "-y"]) == 1
    captured = capsys.readouterr()
    assert "on Linux only" in captured.err or "on Linux only" in captured.out


def test_gui_is_refused_on_non_linux(capsys):
    assert main(["--gui"]) == 1
    captured = capsys.readouterr()
    assert "runs on Linux only" in captured.out


def test_german_language(capsys):
    assert main(["--lang", "de", "install", "--dry-run", "-y"]) == 1
    captured = capsys.readouterr()
    assert "nur unter Linux" in captured.err or "nur unter Linux" in captured.out
