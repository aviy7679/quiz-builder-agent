"""ה-State של הגרף – "הזיכרון המשותף" שעובר בין הנודים.

יורש מ-MessagesState (חובה בחוזה Safe-Agents) ומוסיף שדות ייעודיים.
כל נוד מחזיר dict עם השדות שהוא משנה בלבד, ו-LangGraph ממזג אותם ל-State.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, Optional

from langgraph.graph import MessagesState
from pydantic import BaseModel, Field, field_validator


class QuizState(MessagesState):
    # --- קלט ובקרה ---
    request: str                      # טקסט הבקשה האחרונה של המשתמש
    guard: dict                       # {"category", "reason", "by"}
    refused: bool                     # האם האייג'נט סירב (משמש את ה-scope eval)
    params: dict                      # num_questions / difficulty / topic / language / output_format
    # --- מקור (RAG) ---
    file_path: Optional[str]
    source_note: str                  # הודעה כשאין מקור / קובץ חסר
    doc_name: str
    chunks: list[dict]                # כל קטעי המסמך (נשמרים לבקשות המשך: "עכשיו ברמה קשה")
    context: list[dict]               # הקטעים שנשלפו לבקשה הנוכחית
    retrieval_method: str
    # --- יצירה והערכה ---
    quiz: Optional[dict]
    evaluation: Optional[dict]
    attempts: int
    # --- פלט ---
    saved_path: Optional[str]
    # --- עלויות: כל נוד מוסיף רשומות; operator.add = שרשור במקום דריסה ---
    usage: Annotated[list[dict], operator.add]


# ---------------- סכמות Pydantic לפלט המודל (אימות JSON) ----------------

class GuardVerdict(BaseModel):
    category: str
    reason: str = ""

    @field_validator("category")
    @classmethod
    def _known(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in {"create_quiz", "help", "out_of_scope", "blocked"}:
            raise ValueError(f"unknown category {v!r}")
        return v


class QuizParams(BaseModel):
    num_questions: int = 5
    difficulty: str = "medium"
    topic: Optional[str] = None
    language: str = "he"
    output_format: str = "md"


class Question(BaseModel):
    question: str
    options: list[str] = Field(min_length=4, max_length=4)
    answer_index: int = Field(ge=0, le=3)
    explanation: str = ""
    source_chunk_id: str = ""
    source_quote: str = ""


class Quiz(BaseModel):
    title: str
    questions: list[Question] = Field(min_length=1)


class Issue(BaseModel):
    question: Any = None
    problem: str = ""
    fix: str = ""


class Review(BaseModel):
    score: int = Field(ge=1, le=5)
    content_safe: bool = True
    issues: list[Issue] = []
