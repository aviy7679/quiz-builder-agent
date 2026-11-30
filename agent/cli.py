"""ממשק CLI אינטראקטיבי ל-QuizBuilder (נקודת הכניסה של agent.exe).

הרצה:
    python -m agent.cli                      # מצב אינטראקטיבי
    python -m agent.cli --file notes.pdf --ask "צור 5 שאלות" --yes   # הרצה בודדת (סקריפטים)

מה הממשק עושה:
  * Streaming: מדפיס בזמן אמת "[INFO] Entering Node: X" + הודעות התקדמות מתוך הנודים
  * HITL: כשהגרף עוצר ב-interrupt() – שואל [Y/N] וממשיך עם Command(resume=...)
  * עלויות: טבלת עלות לכל נוד + סה"כ, בסוף כל משימה ובפקודה /cost
  * שגיאות: הודעה ברורה בעברית + רמז; traceback מלא נשמר ל-logs/agent_errors.log
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path

from langgraph.checkpoint.memory import MemorySaver
from langgraph.types import Command

from agent import AGENT_NAME, __version__, ui
from agent.config import (
    SUPPORTED_EXTENSIONS,
    default_model,
    key_problem,
    mask_key,
    langsmith_status,
    load_env,
    output_dir,
    resource_path,
    user_config_dir,
)
from agent.errors import explain
from agent.graph import build_graph
from agent.pricing import available_models, is_free, load_prices

HELP = f"""
{AGENT_NAME} v{__version__} – יוצר מבחנים אמריקאיים מחומר לימוד

שימוש:
  1. צרפי קובץ:   /file C:\\path\\to\\summary.pdf      (או כתבי את הנתיב בתוך הבקשה)
  2. בקשי:        צור 6 שאלות ברמה קשה על פרק ב'
  3. אשרי שמירה:  [Y/N] – המבחן נשמר כ-Markdown או Word

פקודות:
  help  או  ?          מדריך זה
  /file <path>         צירוף קובץ (txt, md, pdf, docx)
  /demo                צירוף קובץ דוגמה (מחזור המים בטבע)
  /model [id]          הצגת / החלפת מודל  (למשל /model openai/gpt-4o-mini)
  /models [free]       רשימת מודלים זמינים ב-OpenRouter
  /cost                עלות ושימוש מצטברים בשיחה
  /summary             ייצוא תקציר השיחה לקובץ טקסט
  /key                 הזנת מפתח OpenRouter
  /rtl                 הפעלה/כיבוי תיקון תצוגת עברית בטרמינל
  /new                 שיחה חדשה (שוכח את המסמך הקודם)
  /debug               הצגת traceback מלא בשגיאות
  exit                 יציאה
"""


class Session:
    def __init__(self, model: str, auto_yes: bool = False):
        self.graph = build_graph(checkpointer=MemorySaver())  # checkpointer נדרש ל-interrupt
        self.model = model
        self.auto_yes = auto_yes
        self.thread_id = str(uuid.uuid4())
        self.pending_file: str | None = None
        self.usage: list[dict] = []
        self.turns: list[dict] = []
        self.debug = False
        self.started = datetime.now()

    def config(self) -> dict:
        return {
            "configurable": {"thread_id": self.thread_id, "model": self.model, "hitl_mode": "ask"},
            "run_name": AGENT_NAME,
            "tags": ["cli", f"v{__version__}"],
            "metadata": {"model": self.model, "interface": "cli"},
        }

    # ------------------------------------------------------------ ריצה + streaming
    def _stream(self, payload) -> None:
        started: dict[str, float] = {}
        for mode, chunk in self.graph.stream(payload, self.config(), stream_mode=["tasks", "custom"]):
            if mode == "tasks":
                name = chunk.get("name", "?")
                if "input" in chunk:            # תחילת נוד
                    started[chunk["id"]] = time.perf_counter()
                    ui.node_enter(name)
                elif chunk.get("error"):
                    ui.console.print(f"[red]\\[FAIL] {name}[/]")
                elif chunk.get("interrupts"):
                    ui.console.print(f"[yellow]\\[WAIT] {name} – waiting for user approval[/]")
                else:                            # סיום נוד
                    ui.node_done(name, time.perf_counter() - started.get(chunk["id"], time.perf_counter()))
            elif mode == "custom" and isinstance(chunk, dict) and "progress" in chunk:
                ui.progress(chunk["progress"])

    def run_turn(self, text: str) -> None:
        if self.pending_file:
            text = f"{text}\n[קובץ: {self.pending_file}]"
            self.pending_file = None
        state0 = self.graph.get_state(self.config()).values
        n_msgs, n_usage = len(state0.get("messages", [])), len(state0.get("usage", []))

        t0 = time.perf_counter()
        self._stream({"messages": [("user", text)]})
        shown = n_msgs + 1
        while True:  # לולאת HITL: כל עוד הגרף עצור ב-interrupt
            snap = self.graph.get_state(self.config())
            msgs = snap.values.get("messages", [])
            for m in msgs[shown:]:
                ui.console.rule(style="dim")
                ui.say(m.content)
            shown = len(msgs)
            interrupts = [i for t in snap.tasks for i in (t.interrupts or [])]
            if not interrupts:
                break
            req = interrupts[0].value
            approved = self.auto_yes or self._ask_approval(req)
            self._stream(Command(resume={"approved": approved}))

        values = self.graph.get_state(self.config()).values
        turn_usage = values.get("usage", [])[n_usage:]
        self.usage += turn_usage
        self._record_turn(text, values, turn_usage, time.perf_counter() - t0)
        if turn_usage:
            ui.console.print()
            ui.console.print(ui.cost_table(turn_usage, title=f"Task cost · {time.perf_counter() - t0:.1f}s"))

    def _ask_approval(self, req: dict) -> bool:
        d = req.get("details", {})
        if req.get("action") == "save_quiz":
            ui.say(f"פעולה רגישה: כתיבת קובץ ({d.get('format')}) עם {d.get('questions')} שאלות לתיקייה:", "yellow")
            ui.console.print(f"   {d.get('directory')}", markup=False)
            return ui.ask_yes_no("לשמור את המבחן?")
        ui.console.print(req, markup=False)
        return ui.ask_yes_no("לאשר את הפעולה?")

    def _record_turn(self, text: str, values: dict, usage: list[dict], seconds: float) -> None:
        quiz = values.get("quiz") or {}
        self.turns.append({
            "time": datetime.now().strftime("%H:%M:%S"),
            "request": text.splitlines()[0][:200],
            "category": (values.get("guard") or {}).get("category"),
            "refused": values.get("refused"),
            "quiz_title": quiz.get("title"),
            "questions": len(quiz.get("questions", [])),
            "score": (values.get("evaluation") or {}).get("score"),
            "saved_path": values.get("saved_path"),
            "cost": sum(u["actual_usd"] for u in usage),
            "theoretical": sum(u["theoretical_usd"] for u in usage),
            "seconds": round(seconds, 1),
        })

    # ------------------------------------------------------------ פקודות
    def handle_command(self, line: str) -> bool:
        """מחזיר False אם צריך לצאת."""
        cmd, _, arg = line.partition(" ")
        cmd, arg = cmd.lower(), arg.strip().strip('"').strip("'")
        if cmd in ("exit", "quit", "/exit", "/quit", "יציאה"):
            return False
        if cmd in ("help", "?", "/help", "עזרה"):
            ui.say(HELP)
        elif cmd == "/file":
            self._attach(arg)
        elif cmd == "/demo":
            self._attach(str(resource_path("samples/water_cycle.md")))
            ui.say("עכשיו כתבי בקשה, למשל: צור 5 שאלות ברמה בינונית על מי תהום")
        elif cmd == "/model":
            if arg:
                models = available_models()
                if models and arg not in models and len(models) > 50:
                    ui.error_panel("מודל לא מוכר", f"'{arg}' לא נמצא ברשימת OpenRouter.", "הקלידי /models לרשימה.")
                else:
                    self.model = arg
            ui.info(f"Model: {self.model} ({'free' if is_free(self.model) else 'paid'})")
        elif cmd == "/models":
            self._list_models(arg)
        elif cmd == "/cost":
            ui.console.print(ui.cost_table(self.usage, title="Session cost") if self.usage else "No LLM calls yet.")
        elif cmd == "/summary":
            self._export_summary()
        elif cmd == "/key":
            ask_for_key(force=True)
        elif cmd == "/rtl":
            ui.info(f"RTL display fix: {'on' if ui.toggle_rtl() else 'off'}")
        elif cmd == "/new":
            self.thread_id, self.pending_file = str(uuid.uuid4()), None
            ui.info("New conversation started.")
        elif cmd == "/debug":
            self.debug = not self.debug
            ui.info(f"Debug: {'on' if self.debug else 'off'}")
        else:
            ui.error_panel("פקודה לא מוכרת", line, "הקלידי help לרשימת הפקודות.")
        return True

    def _attach(self, path: str) -> None:
        p = Path(path).expanduser()
        if not path:
            ui.error_panel("חסר נתיב", "יש לכתוב /file ואחריו נתיב לקובץ.", "אפשר לגרור את הקובץ לחלון הטרמינל.")
        elif not p.is_file():
            ui.error_panel("הקובץ לא נמצא", str(p), "בדקי את הנתיב (או גררי את הקובץ לחלון).")
        elif p.suffix.lower() not in SUPPORTED_EXTENSIONS:
            ui.error_panel("סוג קובץ לא נתמך", p.suffix, f"נתמכים: {', '.join(SUPPORTED_EXTENSIONS)}")
        else:
            self.pending_file = str(p.resolve())
            ui.info(f"Attached: {p.name} ({p.stat().st_size / 1024:.0f} KB) – will be used in your next request")

    def _list_models(self, flt: str) -> None:
        from agent import pricing

        prices = load_prices()
        if pricing._source != "openrouter":
            ui.info("OpenRouter catalog unreachable – showing the offline fallback price table.")
        rows = sorted(prices.items(), key=lambda kv: (kv[1][0] + kv[1][1], kv[0]))
        if flt == "free":
            rows = [r for r in rows if r[0].endswith(":free")]
        elif flt:
            rows = [r for r in rows if flt.lower() in r[0].lower()]
        from rich.table import Table

        t = Table(title=f"OpenRouter models ({len(rows)})")
        t.add_column("Model id"); t.add_column("$ / 1M in", justify="right"); t.add_column("$ / 1M out", justify="right")
        for mid, (pin, pout) in rows[:40]:
            t.add_row(mid, f"{pin:.3f}", f"{pout:.3f}")
        ui.console.print(t)
        if len(rows) > 40:
            ui.info("Showing 40 cheapest. Filter: /models free  |  /models gpt")

    def _export_summary(self) -> None:
        if not self.turns:
            ui.info("Nothing to summarize yet.")
            return
        out = Path.cwd() / "summaries" / f"summary_{datetime.now():%Y%m%d_%H%M%S}.txt"
        if not (self.auto_yes or ui.ask_yes_no(f"לכתוב תקציר שיחה לקובץ {out.name}?")):
            return
        out.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"{AGENT_NAME} – תקציר שיחה", f"התחלה: {self.started:%Y-%m-%d %H:%M}", f"מודל: {self.model}", ""]
        for i, t in enumerate(self.turns, 1):
            lines.append(f"{i}. [{t['time']}] {t['request']}")
            if t["refused"]:
                lines.append("   תוצאה: סירוב (מחוץ לתחום)")
            elif t["quiz_title"]:
                lines.append(f"   תוצאה: מבחן '{t['quiz_title']}' – {t['questions']} שאלות, ציון איכות {t['score']}/5")
            else:
                lines.append(f"   תוצאה: {t['category']}")
            if t["saved_path"]:
                lines.append(f"   נשמר: {t['saved_path']}")
            lines.append(f"   עלות: ${t['cost']:.6f} (תיאורטית ${t['theoretical']:.6f}) · {t['seconds']}s")
        total = sum(t["cost"] for t in self.turns)
        lines += ["", f"סה\"כ: {len(self.turns)} בקשות · {len(self.usage)} קריאות LLM · ${total:.6f}"]
        out.write_text("\n".join(lines), encoding="utf-8")
        ui.info(f"Summary saved: {out}")


# ------------------------------------------------------------------ אתחול
def ask_for_key(force: bool = False) -> bool:
    """מוודא שיש מפתח OpenRouter תקין. מפתח לא תקין (למשל הדבקה שגויה) לא נשמר לעולם."""
    current = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if current and not force:
        problem = key_problem(current)
        if not problem:
            return True
        ui.error_panel("המפתח השמור אינו תקין", problem, f"מקור: {_key_source()}. הזיני מפתח חדש עכשיו.")
    else:
        ui.say("הזיני מפתח OpenRouter. אפשר ליצור מפתח ב- https://openrouter.ai/keys", "yellow")

    for _ in range(3):
        key = getpass.getpass("OPENROUTER_API_KEY (hidden, Enter to cancel): ").strip()
        if not key:
            return False
        problem = key_problem(key)
        if problem:
            ui.error_panel("מפתח לא תקין", problem, "העתיקי שוב את המפתח מ-openrouter.ai/keys ונסי שוב.")
            continue
        os.environ["OPENROUTER_API_KEY"] = key
        ui.info(f"Key accepted: {mask_key(key)}")
        if ui.ask_yes_no("לשמור את המפתח לשימוש הבא (בתיקיית המשתמש)?"):
            env = user_config_dir() / ".env"
            env.parent.mkdir(parents=True, exist_ok=True)
            lines = [l for l in (env.read_text("utf-8").splitlines() if env.exists() else []) if not l.startswith("OPENROUTER_API_KEY=")]
            env.write_text("\n".join(lines + [f"OPENROUTER_API_KEY={key}"]) + "\n", encoding="utf-8")
            ui.info(f"Saved to {env}")
        return True
    return False


_ENV_FILES: list[Path] = []


def _key_source() -> str:
    """באיזה קובץ .env הוגדר המפתח – כדי שהמשתמשת תדע מה לתקן."""
    for f in _ENV_FILES:
        try:
            if any(l.startswith("OPENROUTER_API_KEY=") for l in f.read_text("utf-8").splitlines()):
                return str(f)
        except OSError:
            continue
    return "משתנה סביבה"


def log_error(exc: BaseException) -> Path:
    log = Path.cwd() / "logs" / "agent_errors.log"
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as f:
            f.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} ===\n{''.join(traceback.format_exception(exc))}")
    except OSError:
        pass
    return log


def banner(session: Session) -> None:
    from rich.panel import Panel

    ui.console.print(Panel.fit(
        f"[bold]{AGENT_NAME}[/] v{__version__}  ·  Quiz generator from study material\n"
        f"Model: [cyan]{session.model}[/]  ·  LangSmith: {langsmith_status()}  ·  Output: {output_dir()}\n"
        "Type [bold]help[/] or [bold]?[/] for the guide, [bold]/demo[/] to try a sample file, [bold]exit[/] to quit.",
        border_style="cyan"))


def main(argv: list[str] | None = None) -> int:
    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stdin.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="agent", description=f"{AGENT_NAME} – quiz generator agent")
    ap.add_argument("--model", help="OpenRouter model id")
    ap.add_argument("--file", help="study material file to attach")
    ap.add_argument("--ask", help="run a single request and exit")
    ap.add_argument("--yes", action="store_true", help="auto-approve HITL prompts (non-interactive)")
    ap.add_argument("--version", action="version", version=f"{AGENT_NAME} {__version__}")
    args = ap.parse_args(argv)

    _ENV_FILES.extend(load_env())
    session = Session(model=args.model or default_model(), auto_yes=args.yes)
    banner(session)
    if not ask_for_key():
        ui.error_panel("חסר מפתח", "אי אפשר לעבוד בלי OPENROUTER_API_KEY.", "הגדירי אותו בקובץ .env (ראי .env.example).")
        return 2
    if args.file:
        session._attach(args.file)

    def safe_turn(text: str) -> bool:
        try:
            session.run_turn(text)
            return True
        except KeyboardInterrupt:
            ui.info("Cancelled.")
            session.thread_id = str(uuid.uuid4())  # הגרף נעצר באמצע – מתחילים thread נקי
        except Exception as exc:  # כל שגיאה מוצגת בצורה מובנת – והאפליקציה לא קורסת
            title, msg, hint = explain(exc)
            ui.error_panel(title, msg, hint)
            log = log_error(exc)
            if session.debug:
                ui.console.print_exception()
            else:
                ui.console.print(f"[dim]details: {log}[/]")
            session.thread_id = str(uuid.uuid4())
        return False

    if args.ask:
        return 0 if safe_turn(args.ask) else 1

    while True:
        try:
            line = ui.console.input("\n[bold green]you >[/] ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        if line.startswith("/") and not Path(line.split(" ")[0]).exists() or line.lower() in ("help", "?", "exit", "quit", "עזרה", "יציאה"):
            if not session.handle_command(line):
                break
            continue
        safe_turn(line)

    if session.usage:
        ui.console.print(ui.cost_table(session.usage, title="Session total"))
    ui.info("Goodbye.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
