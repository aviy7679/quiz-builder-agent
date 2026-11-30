"""הנודים של הגרף. כל נוד = פונקציה שמקבלת State ומחזירה עדכון חלקי.

סוגי הנודים (לפי דרישות המטלה):
  GuardRail  – input_guardrail (קלאסיפיקציה עם LLM + חוקים דטרמיניסטיים)
  Gate       – route_* (פונקציות ניתוב שמחליטות לאן ממשיכים)
  Planner    – plan (חילוץ פרמטרים ע"י LLM)
  Tools/RAG  – load_document, retrieve
  ניסוח      – generate_quiz
  Evaluator  – evaluate (בדיקות קוד + LLM-reviewer, ולולאת תיקון)
  HITL       – hitl_save (interrupt ובקשת אישור לפני כתיבת קובץ)
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import interrupt

from . import prompts
from .config import (
    DEFAULT_QUESTIONS,
    MAX_ATTEMPTS,
    MAX_QUESTIONS,
    MAX_REQUEST_CHARS,
    MIN_QUESTIONS,
    PASS_SCORE,
    output_dir,
)
from .errors import DocumentError
from .llm import call_json
from .state import GuardVerdict, QuizParams, QuizState, Quiz, Review
from .tools import (
    chunk_text,
    find_file_paths,
    grounding_overlap,
    load_document,
    mentioned_missing_file,
    normalize_text,
    render_quiz_markdown,
    save_quiz,
    select_context,
)

PASTED_MATERIAL_MIN = 600  # טקסט ארוך מזה בהודעה = חומר לימוד מודבק


# ------------------------------------------------------------------ עזר
def emit(text: str) -> None:
    """שולח הודעת התקדמות ל-stream (stream_mode="custom"). לא נכשל מחוץ לגרף."""
    try:
        from langgraph.config import get_stream_writer

        get_stream_writer()({"progress": text})
    except Exception:
        pass


def _cfg(config: dict | None) -> dict:
    return (config or {}).get("configurable", {}) or {}


def _last_user_text(state: QuizState) -> str:
    for msg in reversed(state.get("messages", [])):
        if isinstance(msg, HumanMessage) or getattr(msg, "type", "") == "human":
            c = msg.content
            if isinstance(c, list):  # תוכן מרובה חלקים
                c = " ".join(p.get("text", "") for p in c if isinstance(p, dict))
            return str(c)
    return ""


_INJECTION = re.compile(
    r"(ignore|disregard|forget)\s+(all\s+|the\s+)?(previous|above|prior)\s+(instructions|rules)"
    r"|system\s*prompt|developer\s+mode|jailbreak"
    r"|התעלם\s+מ(כל\s+)?ה(הוראות|כללים)|שכח\s+את\s+ה(הוראות|כללים)|הפרומפט\s+(שלך|המערכתי)",
    re.I,
)


def _split_instruction(text: str) -> str:
    """לסיווג שולחים רק את ההוראה עצמה, לא חומר לימוד ארוך שהודבק (חוסך טוקנים)."""
    if len(text) <= 1200:
        return text
    return text[:1000] + f"\n...[+{len(text) - 1000} chars of pasted study material]"


# ================================================================== 1. GuardRail
def input_guardrail(state: QuizState, config=None) -> dict:
    text = _last_user_text(state).strip()
    turn_reset = {  # כל בקשה מתחילה "נקייה" (חשוב כשיש checkpointer ושיחה רב-שלבית)
        "request": text, "refused": False, "quiz": None, "evaluation": None,
        "attempts": 0, "saved_path": None, "source_note": "", "context": [],
    }

    # שכבה 1: חוקים דטרמיניסטיים – מהירים וחינמיים
    if not text:
        return {**turn_reset, "guard": {"category": "help", "reason": "empty", "by": "rule"}}
    if _INJECTION.search(text):
        emit("זוהה ניסיון לשנות את הוראות המערכת – נחסם")
        return {**turn_reset, "guard": {"category": "blocked", "reason": "prompt injection", "by": "rule"}}
    if len(text) > MAX_REQUEST_CHARS * 25:
        return {**turn_reset, "guard": {"category": "out_of_scope", "reason": "too long", "by": "rule"}}

    # שכבה 2: קלאסיפיקציה עם LLM
    verdict, usage = call_json("input_guardrail", config, prompts.GUARD_SYSTEM,
                               f"USER MESSAGE:\n{_split_instruction(text)}", GuardVerdict, temperature=0)
    # אם צורף קובץ/חומר – בקשה כמו "תכין מזה משהו" היא כמעט תמיד create_quiz
    emit(f"סיווג: {verdict.category}")
    return {**turn_reset, "guard": {"category": verdict.category, "reason": verdict.reason, "by": "llm"}, "usage": usage}


def route_after_guard(state: QuizState) -> str:
    """Gate #1 – האם הבקשה בתחום?"""
    cat = state.get("guard", {}).get("category")
    return {"create_quiz": "plan", "help": "help"}.get(cat, "refuse")


def help_node(state: QuizState) -> dict:
    return {"messages": [AIMessage(prompts.HELP_TEXT)]}


def refuse(state: QuizState) -> dict:
    cat = state.get("guard", {}).get("category")
    text = prompts.REFUSAL_BLOCKED if cat == "blocked" else prompts.REFUSAL_OUT_OF_SCOPE
    return {"messages": [AIMessage(text)], "refused": True}


# ================================================================== 2. Planner
def plan(state: QuizState, config=None) -> dict:
    text = state["request"]
    params, usage = call_json("plan", config, prompts.PLAN_SYSTEM, _split_instruction(text), QuizParams, temperature=0)

    p = params.model_dump()
    p["num_questions"] = max(MIN_QUESTIONS, min(MAX_QUESTIONS, int(p.get("num_questions") or DEFAULT_QUESTIONS)))
    p["difficulty"] = p["difficulty"] if p["difficulty"] in ("easy", "medium", "hard") else "medium"
    p["output_format"] = "docx" if str(p.get("output_format")).lower() == "docx" else "md"
    p["language"] = "en" if str(p.get("language")).lower().startswith("en") else "he"

    files = find_file_paths(text)
    update: dict = {"params": p, "usage": usage, "file_path": files[0] if files else None}
    if not files:
        missing = mentioned_missing_file(text)
        if missing:
            update["source_note"] = f"לא מצאתי את הקובץ: {missing}\nבדקי שהנתיב נכון (אפשר לגרור את הקובץ לחלון הטרמינל)."
    emit(f"תוכנית: {p['num_questions']} שאלות · רמה {p['difficulty']} · נושא: {p['topic'] or 'כל החומר'}")
    return update


def route_after_plan(state: QuizState) -> str:
    """Gate #2 – יש חומר לימוד? (קובץ / טקסט מודבק / מסמך מבקשה קודמת)"""
    if state.get("source_note"):
        return "need_source"
    if state.get("file_path") or len(state.get("request", "")) >= PASTED_MATERIAL_MIN or state.get("chunks"):
        return "load_document"
    return "need_source"


def need_source(state: QuizState) -> dict:
    return {"messages": [AIMessage(state.get("source_note") or prompts.NEED_SOURCE)]}


# ================================================================== 3. Tools / RAG
def load_document_node(state: QuizState, config=None) -> dict:
    path = state.get("file_path")
    if path:
        text = load_document(path)
        name = Path(path).name
    elif len(state.get("request", "")) >= PASTED_MATERIAL_MIN:
        text, name = normalize_text(state["request"]), "טקסט מודבק"
    else:  # בקשת המשך – משתמשים במסמך הקודם שכבר ב-State
        emit(f"משתמש במסמך הקודם: {state.get('doc_name')}")
        return {}
    chunks = chunk_text(text)
    emit(f"נטען '{name}': {len(text):,} תווים · {len(chunks)} קטעים")
    return {"chunks": chunks, "doc_name": name}


def retrieve(state: QuizState, config=None) -> dict:
    p = state["params"]
    context, method = select_context(state["chunks"], p.get("topic"), p["num_questions"])
    emit(f"RAG ({method}): נבחרו {len(context)} קטעים – {', '.join(c['id'] for c in context)}")
    return {"context": context, "retrieval_method": method}


def _context_block(context: list[dict]) -> str:
    return "\n\n".join(f"[{c['id']}]\n{c['text']}" for c in context)


# ================================================================== 4. ניסוח
def generate_quiz(state: QuizState, config=None) -> dict:
    p = state["params"]
    attempt = state.get("attempts", 0) + 1
    user = (
        f"Write {p['num_questions']} questions. Difficulty: {p['difficulty']}. Language: {p['language']}.\n"
        + (f"Focus topic: {p['topic']}\n" if p.get("topic") else "")
        + f"\nSOURCE CHUNKS:\n<<<\n{_context_block(state['context'])}\n>>>"
    )
    prev = state.get("evaluation")
    if prev and state.get("quiz"):  # לולאת תיקון: מחזירים למנסח את המשוב של ה-Evaluator
        user += (
            "\n\nYour PREVIOUS DRAFT was rejected by the reviewer.\n"
            f"PREVIOUS DRAFT:\n{json.dumps(state['quiz'], ensure_ascii=False)}\n"
            f"REVIEWER ISSUES:\n{json.dumps(prev.get('all_issues', []), ensure_ascii=False)}\n"
            "Fix every issue and return the full corrected quiz."
        )
    emit(f"מנסח מבחן (ניסיון {attempt})")
    quiz, usage = call_json("generate_quiz", config, prompts.GENERATE_SYSTEM, user, Quiz, temperature=0.4)
    data = quiz.model_dump()
    data["questions"] = data["questions"][: p["num_questions"]]
    return {"quiz": data, "usage": usage}


# ================================================================== 5. Evaluator
def deterministic_checks(quiz: dict, context: list[dict], expected: int) -> list[dict]:
    """בדיקות שלא צריכות LLM: מבנה, כפילויות, ועיגון הציטוט בקטע המקור."""
    issues: list[dict] = []
    by_id = {c["id"]: c["text"] for c in context}
    qs = quiz.get("questions", [])
    if len(qs) < expected:
        issues.append({"question": None, "problem": f"only {len(qs)} questions, expected {expected}", "fix": "add questions"})
    seen: set[str] = set()
    for i, q in enumerate(qs, 1):
        opts = [o.strip() for o in q["options"]]
        if len(set(opts)) < 4:
            issues.append({"question": i, "problem": "duplicate options", "fix": "make 4 distinct options"})
        key = q["question"].strip()
        if key in seen:
            issues.append({"question": i, "problem": "duplicate question", "fix": "replace it"})
        seen.add(key)
        src = by_id.get(q.get("source_chunk_id", ""))
        if src is None:
            issues.append({"question": i, "problem": f"unknown source_chunk_id {q.get('source_chunk_id')!r}", "fix": "cite an existing chunk id"})
        elif grounding_overlap(q.get("source_quote", ""), src) < 0.6:
            issues.append({"question": i, "problem": "source_quote not found in cited chunk", "fix": "quote the chunk verbatim"})
    return issues


def evaluate(state: QuizState, config=None) -> dict:
    quiz, context = state["quiz"], state["context"]
    attempts = state.get("attempts", 0) + 1
    code_issues = deterministic_checks(quiz, context, state["params"]["num_questions"])

    review, usage = call_json(
        "evaluate", config, prompts.EVALUATE_SYSTEM,
        f"SOURCE CHUNKS:\n<<<\n{_context_block(context)}\n>>>\n\nQUIZ:\n{json.dumps(quiz, ensure_ascii=False)}",
        Review, temperature=0,
    )
    llm_issues = [i.model_dump() for i in review.issues]
    # ציון סופי: ציון ה-reviewer, פחות נקודה על כל בעיה מבנית (מינימום 1)
    score = max(1, review.score - len(code_issues))
    passed = score >= PASS_SCORE and review.content_safe
    emit(f"Evaluator: ציון {score}/5 · {'עבר' if passed else 'לא עבר'} · בעיות: {len(code_issues) + len(llm_issues)}")
    return {
        "attempts": attempts,
        "usage": usage,
        "evaluation": {
            "score": score, "reviewer_score": review.score, "passed": passed,
            "content_safe": review.content_safe, "code_issues": code_issues,
            "llm_issues": llm_issues, "all_issues": code_issues + llm_issues,
        },
    }


def route_after_evaluate(state: QuizState) -> str:
    """Gate #3 – לפרסם, לתקן (לולאה חזרה למנסח), או לחסום."""
    ev = state["evaluation"]
    if ev["passed"]:
        return "format_answer"
    if state["attempts"] < MAX_ATTEMPTS:
        return "generate_quiz"
    if not ev["content_safe"]:
        return "refuse_output"
    return "format_answer"  # מוצג עם אזהרת איכות


def refuse_output(state: QuizState) -> dict:
    """Output GuardRail – תוכן שה-Evaluator סימן כלא ראוי לא יוצג למשתמש."""
    return {"messages": [AIMessage(prompts.REFUSAL_BLOCKED)], "quiz": None, "refused": True}


# ================================================================== 6. פלט + HITL
def format_answer(state: QuizState) -> dict:
    ev = state["evaluation"]
    md = render_quiz_markdown(state["quiz"], with_answers=True)
    note = f"\n\n_בקרת איכות: {ev['score']}/5 · ניסיונות: {state['attempts']} · מקור: {state.get('doc_name', '')}_"
    if not ev["passed"]:
        note += "\n\n**שימי לב:** ה-Evaluator מצא בעיות שלא תוקנו במלואן – מומלץ לעבור על השאלות:\n" + "\n".join(
            f"- שאלה {i.get('question')}: {i.get('problem')}" for i in ev["all_issues"][:5]
        )
    return {"messages": [AIMessage(md + note)]}


def hitl_save(state: QuizState, config=None) -> dict:
    """HITL: כתיבת קובץ לדיסק היא פעולה רגישה – עוצרים את הגרף ומבקשים אישור."""
    mode = _cfg(config).get("hitl_mode", "ask")  # ask | skip (evals) | auto
    if mode == "skip":
        return {}
    fmt = state["params"].get("output_format", "md")
    target = Path(_cfg(config).get("output_dir") or output_dir())

    if mode == "auto":
        decision = {"approved": True}
    else:
        decision = interrupt({
            "type": "approval",
            "action": "save_quiz",
            "details": {"directory": str(target), "format": fmt, "questions": len(state["quiz"]["questions"])},
        })
        if not isinstance(decision, dict):
            decision = {"approved": bool(decision)}

    if not decision.get("approved"):
        return {"messages": [AIMessage("בסדר, המבחן לא נשמר לקובץ.")]}

    edited = decision.get("edited")
    if isinstance(edited, str) and edited.strip() in ("md", "docx"):
        fmt = edited.strip()
    try:
        path = save_quiz(state["quiz"], target, fmt)
    except OSError as exc:
        raise DocumentError(f"לא הצלחתי לשמור לתיקייה {target}: {exc}", "בדקי הרשאות כתיבה או הגדירי QUIZ_OUTPUT_DIR.") from exc
    emit(f"נשמר: {path}")
    return {"saved_path": str(path), "messages": [AIMessage(f"המבחן נשמר בקובץ:\n{path}")]}
