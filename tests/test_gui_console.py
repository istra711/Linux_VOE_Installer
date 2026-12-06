from __future__ import annotations

import queue

from vio_installer.gui import GuiConsole


def test_gui_console_dry_run_never_opens_a_dialog():
    output = queue.Queue()
    questions = queue.Queue()
    console = GuiConsole(output, questions, dry_run=True)
    assert console.ask_yes_no("Test?", default=False) is False
    assert console.ask_choice("Wahl?", [("a", "A")], default="a") == "a"
    assert console.confirm_phrase("Löschen?", "LOESCHEN") is True
    assert questions.empty()
    assert output.get_nowait()[0].startswith("Test?")


def test_gui_console_tags_errors():
    output = queue.Queue()
    console = GuiConsole(output, queue.Queue(), dry_run=False)
    console.error("kaputt")
    console.warning("vorsicht")
    console.success("gut")
    tags = [output.get_nowait()[1] for _ in range(3)]
    assert tags == ["error", "warn", "ok"]
