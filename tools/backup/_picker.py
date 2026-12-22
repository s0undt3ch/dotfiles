"""A full-screen checklist drawn with Rich."""

from __future__ import annotations

import os
import re
import select
import sys
import termios
import tty
from collections.abc import Sequence
from dataclasses import dataclass, field

from rich.cells import cell_len
from rich.console import Console, Group
from rich.live import Live
from rich.table import Table
from rich.text import Text

from tools.backup._size import human

KEYS = re.compile(rb"\x1b[\[O](?:[ABHF]|[1-8]~)|[^\x1b]")
NAMES = {
    b"\x1b[A": "up", b"\x1bOA": "up", b"k": "up",
    b"\x1b[B": "down", b"\x1bOB": "down", b"j": "down",
    b"\x1b[5~": "page up", b"\x1b[6~": "page down",
    b"\x1b[H": "home", b"\x1bOH": "home", b"\x1b[1~": "home",
    b"\x1b[F": "end", b"\x1bOF": "end", b"\x1b[4~": "end",
    b" ": "toggle", b"a": "all", b"q": "cancel", b"\r": "accept", b"\n": "accept",
}
HELP = "↑↓ PgUp PgDn move   space toggle   a all/none   enter delete   q cancel"
# Everything on screen that is not a row: summary, table header, help.
CHROME = 3


@dataclass(frozen=True)
class Row:
    label: str
    size: int
    note: str
    preselected: bool


@dataclass
class Checklist:
    rows: Sequence[Row]
    cursor: int = 0
    top: int = 0
    ticked: set[int] = field(init=False)
    note_width: int = field(init=False)

    def __post_init__(self) -> None:
        self.ticked = self._preselected()
        self.note_width = max((cell_len(row.note) for row in self.rows), default=0)

    def _preselected(self) -> set[int]:
        return {number for number, row in enumerate(self.rows) if row.preselected}

    def press(self, key: str, page: int) -> None:
        moves = {
            "up": -1, "down": 1, "page up": -page, "page down": page,
            "home": -len(self.rows), "end": len(self.rows),
        }
        if key in moves:
            self.cursor = min(max(self.cursor + moves[key], 0), len(self.rows) - 1)
        elif key == "toggle":
            self.ticked ^= {self.cursor}
        elif key == "all":
            # Rows that start unticked are risky, so only an explicit toggle ticks them.
            safe = self._preselected()
            self.ticked = set() if safe <= self.ticked and self.ticked else safe

    def render(self, width: int, height: int) -> Group:
        page = page_size(height)
        self.top = min(max(self.top, self.cursor - page + 1), self.cursor)
        visible = range(self.top, min(self.top + page, len(self.rows)))
        label_width = max(width - self.note_width - 21, 10)

        table = Table(box=None, padding=(0, 1), header_style="bold")
        table.add_column("", width=3, no_wrap=True)
        table.add_column("File", width=label_width, no_wrap=True)
        table.add_column("Size", width=8, justify="right", no_wrap=True)
        table.add_column("Backup", width=self.note_width, no_wrap=True)
        for number in visible:
            row = self.rows[number]
            styles = [] if row.preselected else ["yellow"]
            if number == self.cursor:
                styles.append("reverse")
            table.add_row(
                Text("[x]" if number in self.ticked else "[ ]"),
                Text(_fit(printable(row.label), label_width)),
                Text(human(row.size)),
                Text(row.note),
                style=" ".join(styles),
            )
        size = sum(self.rows[number].size for number in self.ticked)
        summary = f"{len(self.ticked)} of {len(self.rows)} files ticked, {human(size)}"
        return Group(
            Text(summary, no_wrap=True, overflow="ellipsis"),
            table,
            Text(HELP, style="dim", no_wrap=True, overflow="ellipsis"),
        )


def page_size(height: int) -> int:
    return max(height - CHROME, 1)


def printable(text: str) -> str:
    """Escape what could move the cursor or fail to encode."""
    return "".join(char if char.isprintable() else ascii(char)[1:-1] for char in text)


def _fit(text: str, width: int) -> str:
    """Cut from the left, because the end of a path says the most."""
    if cell_len(text) <= width:
        return text
    while cell_len(text) >= width:
        text = text[1:]
    return f"…{text}"


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def pick(rows: Sequence[Row]) -> set[int] | None:
    """Let the user change what is ticked. None when they cancel."""
    checklist = Checklist(rows)
    console = Console()
    descriptor = sys.stdin.fileno()
    before = termios.tcgetattr(descriptor)
    try:
        tty.setcbreak(descriptor)
        with Live(console=console, screen=True, auto_refresh=False) as live:
            drawn = None
            while True:
                size = console.size
                if drawn != size:
                    live.update(checklist.render(size.width, size.height), refresh=True)
                    drawn = size
                # The timeout is there to notice a resized window.
                if not select.select([descriptor], [], [], 0.25)[0]:
                    continue
                data = os.read(descriptor, 1024)
                if not data:
                    return None
                for match in KEYS.finditer(data):
                    key = NAMES.get(match.group())
                    if key == "accept":
                        return checklist.ticked
                    if key == "cancel":
                        return None
                    if key:
                        checklist.press(key, page_size(size.height))
                drawn = None
    except KeyboardInterrupt:
        return None
    finally:
        # Flushing stops keys typed here from answering the next prompt.
        termios.tcsetattr(descriptor, termios.TCSAFLUSH, before)
