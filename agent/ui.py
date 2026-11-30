"""עזרי תצוגה לטרמינל: עברית מימין לשמאל, טבלאות עלות ושגיאות.

בעיה ידועה: חלון הפקודה של Windows (cmd / PowerShell / Windows Terminal) לא תומך ב-BiDi,
ולכן עברית מוצגת "הפוכה". הפתרון: עוטפים את הטקסט לשורות לפי רוחב המסך, הופכים כל שורה
לסדר "ויזואלי" (python-bidi) ומיישרים לימין. אפשר לכבות/להדליק עם /rtl.
"""

from __future__ import annotations

import os
import re
import sys
import textwrap

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

console = Console(highlight=False, soft_wrap=False)

_HEB = re.compile(r"[֐-׿]")
_state = {"rtl": os.getenv("QUIZ_RTL", "1" if sys.platform == "win32" else "0") == "1"}


def rtl_enabled() -> bool:
    return _state["rtl"]


def toggle_rtl() -> bool:
    _state["rtl"] = not _state["rtl"]
    return _state["rtl"]


def _strip_md(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"(?<!\w)_(.+?)_(?!\w)", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    return re.sub(r"^#+\s*", "", text, flags=re.M)


def _visual(line: str) -> str:
    try:
        from bidi import get_display

        return get_display(line)
    except Exception:
        return line


def say(text: str, style: str = "") -> None:
    """מדפיס טקסט (עברית/אנגלית) בצורה קריאה בכל טרמינל."""
    width = max(40, console.width - 2)
    for raw in _strip_md(text).splitlines() or [""]:
        if not raw.strip():
            console.print()
            continue
        indent = len(raw) - len(raw.lstrip())
        for line in textwrap.wrap(raw.strip(), width=width - indent) or [""]:
            if rtl_enabled() and _HEB.search(line):
                console.print(_visual(line), style=style, justify="right", markup=False)
            else:
                console.print(" " * indent + line, style=style, markup=False)


def info(text: str) -> None:
    console.print(f"[bold cyan]\\[INFO][/] {text}")


def node_enter(name: str) -> None:
    console.print(f"[bold cyan]\\[INFO] Entering Node:[/] [bold]{name}[/]...")


def node_done(name: str, seconds: float) -> None:
    console.print(f"[dim]\\[DONE] {name} ({seconds:.1f}s)[/]")


def progress(text: str) -> None:
    prefix = "[dim]   ↳[/] "
    if rtl_enabled() and _HEB.search(text):
        console.print(prefix + _visual(text).replace("[", "\\["), style="dim")
    else:
        console.print(prefix + text.replace("[", "\\["), style="dim")


def error_panel(title: str, message: str, hint: str = "") -> None:
    body = message + (f"\n\n>> {hint}" if hint else "")
    if rtl_enabled():
        body = "\n".join(_visual(l) if _HEB.search(l) else l for l in body.splitlines())
        title = _visual(title)
    console.print(Panel(body.replace("[", "\\["), title=f"[bold red]ERROR: {title}[/]", border_style="red", expand=False))


def ask_yes_no(question: str) -> bool:
    q = _visual(question) if rtl_enabled() and _HEB.search(question) else question
    while True:
        ans = console.input(f"[bold yellow]\\[HITL][/] {q} [bold]\\[Y/N][/] ").strip().lower()
        if ans in ("y", "yes", "כ", "כן"):
            return True
        if ans in ("n", "no", "ל", "לא", ""):
            return False


def cost_table(usage: list[dict], title: str = "Cost & Usage") -> Table:
    t = Table(title=title, title_style="bold", show_lines=False)
    for col, just in (("Node", "left"), ("Model", "left"), ("In tok", "right"), ("Out tok", "right"),
                      ("Time", "right"), ("Actual $", "right"), ("Theoretical $", "right")):
        t.add_column(col, justify=just)
    tot = {"in": 0, "out": 0, "t": 0.0, "a": 0.0, "th": 0.0}
    for u in usage:
        t.add_row(u["node"], u["model"], f"{u['input_tokens']:,}", f"{u['output_tokens']:,}", f"{u['latency_s']:.1f}s",
                  f"{u['actual_usd']:.6f}", f"{u['theoretical_usd']:.6f}")
        tot["in"] += u["input_tokens"]; tot["out"] += u["output_tokens"]; tot["t"] += u["latency_s"]
        tot["a"] += u["actual_usd"]; tot["th"] += u["theoretical_usd"]
    t.add_section()
    t.add_row("[bold]TOTAL[/]", f"{len(usage)} LLM calls", f"{tot['in']:,}", f"{tot['out']:,}", f"{tot['t']:.1f}s",
              f"[bold]{tot['a']:.6f}[/]", f"{tot['th']:.6f}")
    return t
