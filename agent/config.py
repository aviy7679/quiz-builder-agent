"""הגדרות מרכזיות: טעינת משתני סביבה, נתיבים וקבועים.

חשוב (חוזה Safe-Agents): לא קוראים מפתחות ולא יוצרים לקוח LLM בזמן import.
כאן רק מגדירים פונקציות שקוראות את הסביבה *בזמן ריצה*.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# ---------- קבועים ----------
DEFAULT_MODEL = "openai/gpt-4o-mini"
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

SUPPORTED_EXTENSIONS = (".txt", ".md", ".pdf", ".docx")
MAX_FILE_MB = 15
MIN_QUESTIONS, MAX_QUESTIONS, DEFAULT_QUESTIONS = 1, 20, 5

# RAG
CHUNK_SIZE = 900           # תווים לקטע
CHUNK_OVERLAP = 150
SMALL_DOC_CHARS = 3500     # מסמך קטן מזה נשלח כולו – אין צורך בשליפה
TOP_K_MIN, TOP_K_MAX = 3, 10

# Evaluator
PASS_SCORE = 4             # ציון מינימלי (1-5) כדי לעבור את ה-Evaluator
MAX_ATTEMPTS = 2           # כמה פעמים מותר לייצר מחדש לפי משוב

# GuardRails
MAX_REQUEST_CHARS = 4000


def is_frozen() -> bool:
    """האם רצים מתוך קובץ exe שנבנה ב-PyInstaller."""
    return getattr(sys, "frozen", False)


def app_dir() -> Path:
    """התיקייה של האפליקציה (ליד ה-exe, או שורש הפרויקט)."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_path(relative: str) -> Path:
    """נתיב לקובץ שנארז בתוך ה-exe (למשל samples/)."""
    base = Path(getattr(sys, "_MEIPASS", app_dir()))
    return base / relative


def load_env() -> list[Path]:
    """טוען .env מכמה מיקומים אפשריים. מחזיר את רשימת הקבצים שנטענו."""
    loaded: list[Path] = []
    for candidate in (Path.cwd() / ".env", app_dir() / ".env", user_config_dir() / ".env"):
        if candidate.is_file() and candidate not in loaded:
            load_dotenv(candidate, override=False)
            loaded.append(candidate)
    configure_langsmith()
    return loaded


def user_config_dir() -> Path:
    return Path.home() / ".quiz-builder"


def configure_langsmith() -> bool:
    """מפעיל ניטור LangSmith אוטומטית אם יש מפתח. מחזיר האם הניטור פעיל."""
    key = os.getenv("LANGSMITH_API_KEY") or os.getenv("LANGCHAIN_API_KEY")
    if not key:
        return False
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_PROJECT", "quiz-builder-agent")
    return os.environ.get("LANGSMITH_TRACING", "").lower() == "true"


def langsmith_status() -> str:
    if configure_langsmith():
        return f"on (project: {os.environ.get('LANGSMITH_PROJECT')})"
    return "off"


def key_problem(key: str) -> str | None:
    """בודק שמפתח OpenRouter נראה תקין. מחזיר תיאור הבעיה, או None אם תקין.

    נועד לתפוס הדבקה שגויה (למשל טקסט אחר מהלוח) לפני שהמפתח נשמר או נשלח –
    מפתח עם תווים שאינם ASCII גורם לשגיאה לא מובנת בכותרת ה-HTTP.
    """
    key = (key or "").strip()
    if not key:
        return "המפתח ריק."
    if not key.isascii():
        return "המפתח מכיל תווים שאינם באנגלית (כנראה הודבק טקסט אחר מהלוח)."
    if any(c.isspace() for c in key) or '"' in key or "'" in key:
        return "המפתח מכיל רווחים או מרכאות."
    if len(key) < 20 or len(key) > 200:
        return f"אורך המפתח ({len(key)} תווים) לא סביר – מפתח OpenRouter הוא כ-70 תווים."
    return None


def mask_key(key: str) -> str:
    key = (key or "").strip()
    return f"{key[:8]}…{key[-4:]} ({len(key)} chars)" if len(key) > 14 else "***"


def output_dir() -> Path:
    custom = os.getenv("QUIZ_OUTPUT_DIR", "").strip()
    return Path(custom).expanduser() if custom else Path.cwd() / "quizzes"


def default_model() -> str:
    return os.getenv("QUIZ_MODEL", "").strip() or DEFAULT_MODEL
