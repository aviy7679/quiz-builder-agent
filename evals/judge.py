"""LLM-as-Judge – נוד הערכה ייעודי (גרף LangGraph קטן ונפרד).

מקבל את מסמך המקור, הבקשה והמבחן, ומחזיר ציון 1–5 לכל קריטריון ב-rubric.md.
השופט רץ על מודל יחיד וקבוע (JUDGE_MODEL) – כך ההשוואה בין המודלים הוגנת.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from evals._common import ROOT  # noqa: F401  (מוסיף את שורש הפרויקט ל-sys.path)
from agent.llm import call_json
from agent.tools import grounding_overlap

RUBRIC = (Path(__file__).parent / "rubric.md").read_text(encoding="utf-8")
CRITERIA = ["relevance", "factual_accuracy", "completeness", "format_compliance", "data_quality", "data_reliability"]

JUDGE_SYSTEM = f"""You are an impartial senior examiner evaluating an AI-generated multiple-choice quiz.
Score strictly according to this rubric (integer 1-5 per criterion):

{RUBRIC}

Return ONLY JSON:
{{"relevance": n, "factual_accuracy": n, "completeness": n, "format_compliance": n,
  "data_quality": n, "data_reliability": n, "rationale": "<max 2 sentences>"}}"""


class JudgeScores(BaseModel):
    relevance: int = Field(ge=1, le=5)
    factual_accuracy: int = Field(ge=1, le=5)
    completeness: int = Field(ge=1, le=5)
    format_compliance: int = Field(ge=1, le=5)
    data_quality: int = Field(ge=1, le=5)
    data_reliability: int = Field(ge=1, le=5)
    rationale: str = ""


class JudgeState(TypedDict, total=False):
    source: str
    request: str
    quiz: dict
    judge_model: str
    scores: dict
    usage: list


def judge_node(state: JudgeState, config=None) -> dict:
    user = (
        f"SOURCE DOCUMENT:\n<<<\n{state['source']}\n>>>\n\n"
        f"USER REQUEST:\n{state['request']}\n\n"
        f"GENERATED QUIZ (JSON):\n{json.dumps(state['quiz'], ensure_ascii=False, indent=1)}"
    )
    scores, usage = call_json("judge", config, JUDGE_SYSTEM, user, JudgeScores,
                              model=state["judge_model"], temperature=0)
    s = scores.model_dump()
    s["judge_avg"] = round(sum(s[c] for c in CRITERIA) / len(CRITERIA), 2)
    return {"scores": s, "usage": usage}


def _build():
    g = StateGraph(JudgeState)
    g.add_node("judge", judge_node)
    g.add_edge(START, "judge")
    g.add_edge("judge", END)
    return g.compile(name="quiz_judge")


judge_graph = _build()


def judge(source: str, request: str, quiz: dict, model: str) -> tuple[dict, list[dict]]:
    out = judge_graph.invoke({"source": source, "request": request, "quiz": quiz, "judge_model": model},
                             {"run_name": "LLM-as-judge", "tags": ["eval", "judge"]})
    return out["scores"], out["usage"]


def grounded_ratio(quiz: dict, chunks: list[dict]) -> float:
    """מדד דטרמיניסטי לאמינות: אחוז השאלות שהציטוט שלהן נמצא בקטע שצוין."""
    by_id = {c["id"]: c["text"] for c in chunks}
    qs = quiz.get("questions", [])
    if not qs:
        return 0.0
    ok = sum(1 for q in qs if grounding_overlap(q.get("source_quote", ""), by_id.get(q.get("source_chunk_id"), "")) >= 0.6)
    return round(ok / len(qs), 3)
