"""תשתית משותפת ל-Evals: בחירת מודלים, הרצת האייג'נט, שמירת CSV."""

from __future__ import annotations

import csv
import os
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent.config import load_env  # noqa: E402
from agent.graph import build_graph  # noqa: E402
from agent import pricing  # noqa: E402

RESULTS = ROOT / "evals" / "results"
DATA = ROOT / "evals" / "data"
SAMPLE = ROOT / "samples" / "water_cycle.md"

# ---------------------------------------------------------------- מודלים
# לכל "תפקיד" רשימת העדפות. בזמן ריצה נבחר הראשון שקיים בפועל ב-OpenRouter.
# כך ה-Evals לא נשברים כשמודל יוצא משימוש. אפשר לעקוף: --models a,b,c
CANDIDATES: dict[str, list[str]] = {
    "free": [
        "meta-llama/llama-3.3-70b-instruct:free",
        "deepseek/deepseek-chat-v3.1:free",
        "qwen/qwen3-235b-a22b:free",
        "google/gemma-3-27b-it:free",
        "mistralai/mistral-small-3.2-24b-instruct:free",
        "*free*",  # כל מודל חינמי זמין
    ],
    "paid_cheap": ["openai/gpt-4o-mini", "deepseek/deepseek-v4.1-flash-1017", "google/gemini-2.5-flash-lite"],
    "paid_strong": ["anthropic/claude-haiku-4.5", "google/gemini-2.5-flash", "openai/gpt-4.1-mini", "openai/gpt-6.1-terra"],
}
JUDGE_CANDIDATES = ["openai/gpt-4.1-mini", "google/gemini-2.5-flash", "openai/gpt-4o-mini"]

_FREE_FAMILIES = ("llama", "qwen", "deepseek", "gemma", "mistral", "gpt-oss")


def setup() -> None:
    load_env()
    if not os.environ.get("OPENROUTER_API_KEY"):
        sys.exit("OPENROUTER_API_KEY is not set (create .env from .env.example).")
    RESULTS.mkdir(parents=True, exist_ok=True)


def _pick(candidates: list[str], available: set[str], live: bool) -> str | None:
    if not live:  # אין קטלוג חי – לוקחים את הראשון שאינו wildcard
        return next(c for c in candidates if "*" not in c)
    for c in candidates:
        if c == "*free*":
            frees = sorted(m for m in available if m.endswith(":free"))
            preferred = [m for m in frees if any(f in m for f in _FREE_FAMILIES)]
            if preferred or frees:
                return (preferred or frees)[0]
        elif c in available:
            return c
    return None


def resolve_models(override: str | None = None) -> dict[str, str]:
    """מחזיר {tier: model_id}. override = רשימה מופרדת בפסיקים (סדר: free, paid_cheap, paid_strong)."""
    if override:
        ids = [m.strip() for m in override.split(",") if m.strip()]
        return {(("free" if pricing.is_free(m) else "paid") + f"_{i + 1}"): m for i, m in enumerate(ids)}
    available = pricing.available_models()
    live = pricing._source == "openrouter"
    chosen: dict[str, str] = {}
    for tier, cands in CANDIDATES.items():
        m = _pick(cands, available, live)
        if m:
            chosen[tier] = m
    return chosen


def judge_model() -> str:
    env = os.getenv("JUDGE_MODEL", "").strip()
    if env:
        return env
    available = pricing.available_models()
    return _pick(JUDGE_CANDIDATES, available, pricing._source == "openrouter") or "openai/gpt-4o-mini"


# ---------------------------------------------------------------- הרצת האייג'נט
_GRAPH = None


def run_agent(text: str, model: str, retries: int = 3) -> tuple[dict, float]:
    """מריץ בקשה אחת על הגרף (בלי HITL). מחזיר (state סופי, זמן בשניות).

    במודלים חינמיים יש מגבלת קצב (429) – מנסים שוב עם המתנה הולכת וגדלה.
    """
    global _GRAPH
    _GRAPH = _GRAPH or build_graph()
    cfg = {
        "configurable": {"model": model, "hitl_mode": "skip"},
        "run_name": "QuizBuilder-eval",
        "tags": ["eval"],
        "metadata": {"model": model},
    }
    for attempt in range(retries):
        t0 = time.perf_counter()
        try:
            state = _GRAPH.invoke({"messages": [("user", text)]}, cfg)
            return state, time.perf_counter() - t0
        except Exception as exc:
            rate_limited = getattr(exc, "status_code", None) == 429 or "rate" in str(exc).lower()
            if rate_limited and attempt < retries - 1:
                wait = 15 * (attempt + 1)
                print(f"   rate-limited on {model}, waiting {wait}s...")
                time.sleep(wait)
                continue
            raise
    raise RuntimeError("unreachable")


def with_file(prompt: str, path: Path) -> str:
    return f"{prompt}\n[קובץ: {path}]"


# משימות נפוצות – משותפות ל-compare_models ול-cost_eval
TASKS = [
    {"id": "water_full_5_medium", "file": SAMPLE, "prompt": "צור מבחן של 5 שאלות ברמה בינונית על כל החומר"},
    {"id": "water_topic_4_hard", "file": SAMPLE, "prompt": "צור 4 שאלות ברמה קשה על מי תהום, חלחול ואקוויפרים"},
    {"id": "networks_6_easy", "file": DATA / "computer_networks.md", "prompt": "Make a 6-question easy quiz in Hebrew from this file"},
]


# ---------------------------------------------------------------- CSV
def write_csv(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields: list[str] = []
    for r in rows:
        for k in r:
            if k not in fields:
                fields.append(k)
    with path.open("w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig = עברית תקינה ב-Excel
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    return path


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def usage_totals(usage: list[dict]) -> dict:
    t = pricing.summarize_usage(usage)
    return {
        "llm_calls": t["calls"], "input_tokens": t["input_tokens"], "output_tokens": t["output_tokens"],
        "actual_usd": round(t["actual_usd"], 6), "theoretical_usd": round(t["theoretical_usd"], 6),
    }
