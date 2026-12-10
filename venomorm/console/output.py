"""Console output for the standalone `venomorm` command: plain text when not a terminal.

The shared command logic in venomorm.console.tasks only calls line, info, comment, warn, error,
newLine, table and twoColumn, so a Venom command (which has the same methods) can be passed in
place of this class.
"""

from __future__ import annotations

import os
import shutil
import sys
from typing import Any, Iterable, Sequence

STYLES = {
    "info": "\033[32m",
    "comment": "\033[33m",
    "warn": "\033[33m",
    "error": "\033[37;41m",
    "bold": "\033[1m",
    "dim": "\033[2m",
}
RESET = "\033[0m"


class ConsoleError(Exception):
    """A command stopped on purpose, with a message for the person who ran it."""


def wantsColor(stream: Any) -> bool:
    if os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    isTerminal = getattr(stream, "isatty", None)
    return bool(isTerminal and isTerminal())


def terminalWidth() -> int:
    """Laravel caps its dotted lines at 150 columns; pipes and files get a steady 100."""
    if not sys.stdout.isatty():
        return 100
    return max(60, min(shutil.get_terminal_size((100, 20)).columns, 150))


class ConsoleOutput:
    def __init__(this, stream: Any = None, errorStream: Any = None, color: bool | None = None) -> None:
        this.stream = stream or sys.stdout
        this.errorStream = errorStream or sys.stderr
        this.color = wantsColor(this.stream) if color is None else color

    def style(this, text: str, name: str) -> str:
        if not this.color or name not in STYLES:
            return text
        return f"{STYLES[name]}{text}{RESET}"

    def line(this, text: str = "", style: str | None = None) -> None:
        this.stream.write((this.style(text, style) if style else text) + "\n")
        this.stream.flush()

    def newLine(this, count: int = 1) -> None:
        this.stream.write("\n" * count)

    def info(this, text: str) -> None:
        this.line(text, "info")

    def comment(this, text: str) -> None:
        this.line(text, "comment")

    def warn(this, text: str) -> None:
        this.line(text, "warn")

    def error(this, text: str) -> None:
        this.errorStream.write(this.style(text, "error") + "\n")
        this.errorStream.flush()

    def table(this, headers: Sequence[str], rows: Iterable[Sequence[object]]) -> None:
        rows = [[str(cell) for cell in row] for row in rows]
        widths = [len(header) for header in headers]
        for row in rows:
            for index, cell in enumerate(row):
                widths[index] = max(widths[index], len(cell))
        divider = "+" + "+".join("-" * (width + 2) for width in widths) + "+"
        rowFormat = "|" + "|".join(f" {{:<{width}}} " for width in widths) + "|"
        this.line(divider)
        this.line(rowFormat.format(*headers))
        this.line(divider)
        for row in rows:
            this.line(rowFormat.format(*row))
        this.line(divider)

    def twoColumn(this, left: str, right: str = "", width: int | None = None) -> None:
        this.line(twoColumnLine(left, right, width))

    def confirm(this, question: str, default: bool = False) -> bool:
        if not sys.stdin.isatty():
            return default
        answer = input(f"{question} (yes/no) [{'yes' if default else 'no'}]: ").strip().lower()
        return default if not answer else answer in ("y", "yes")


def twoColumnLine(left: str, right: str = "", width: int | None = None) -> str:
    """Laravel's dotted detail line: `  users ............................ 3 rows`."""
    width = width or terminalWidth()
    dots = max(1, width - len(left) - len(right) - 6)
    return f"  {left} {'.' * dots} {right}".rstrip() if right else f"  {left} {'.' * dots}"


def writeTwoColumn(io: Any, left: str, right: str = "") -> None:
    """twoColumn on any output: ours, or a Venom command that only has line()."""
    writer = getattr(io, "twoColumn", None)
    if callable(writer):
        writer(left, right)
    else:
        io.line(twoColumnLine(left, right))
