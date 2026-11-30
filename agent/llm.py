"""שכבת ה-LLM: חיבור ל-OpenRouter, קריאה שמחזירה JSON מאומת, ומדידת שימוש/עלות.

למה JSON דרך הפרומפט ולא tool-calling?
  ב-Eval השוואת המודלים מריצים גם מודלים חינמיים, ולא כולם תומכים ב-function calling.
  לכן מבקשים JSON בטקסט, מנקים, ומאמתים עם Pydantic. אם האימות נכשל – ניסיון תיקון אחד
  שבו מחזירים למודל את השגיאה (self-repair).
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Callable, TypeVar

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from .config import OPENROUTER_BASE_URL, default_model, key_problem
from .errors import LLMOutputError, MissingAPIKeyError
from .pricing import compute_cost

T = TypeVar("T", bound=BaseModel)


def model_from_config(config: dict | None) -> str:
    cfg = (config or {}).get("configurable", {}) or {}
    return cfg.get("model") or default_model()


def get_llm(config: dict | None, model: str | None = None, temperature: float = 0.2):
    """יוצר לקוח ChatOpenAI מול OpenRouter. נקרא *בתוך* נוד – לא בזמן import."""
    from langchain_openai import ChatOpenAI  # import מקומי – טעינה מהירה של הגרף

    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        raise MissingAPIKeyError(
            "לא הוגדר OPENROUTER_API_KEY.",
            "צרי קובץ .env (לפי .env.example) או הקלידי /key בממשק.",
        )
    problem = key_problem(key)
    if problem:
        raise MissingAPIKeyError(
            f"מפתח OpenRouter אינו תקין: {problem}",
            "הקלידי /key והדביקי מחדש את המפתח מ-openrouter.ai/keys "
            "(הוא מתחיל ב-sk-or- ומכיל רק אותיות באנגלית ומספרים).",
        )
    return ChatOpenAI(
        model=model or model_from_config(config),
        api_key=key,
        base_url=OPENROUTER_BASE_URL,
        temperature=temperature,
        stream_usage=True,  # כדי לקבל usage_metadata גם בסטרימינג (חוזה Safe-Agents)
        timeout=120,
        max_retries=2,
        default_headers={"X-Title": "QuizBuilder Agent"},
        extra_body={"usage": {"include": True}},  # OpenRouter מחזיר עלות מחויבת בפועל
    )


# נקודת הזרקה לבדיקות (tests מחליפים אותה במודל מזויף)
LLM_FACTORY: Callable[..., Any] = get_llm


def _extract_json(text: str) -> Any:
    """מוציא JSON מתוך תשובת מודל (גם אם עטוף ב-```json או בטקסט מסביב)."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = min([i for i in (text.find("{"), text.find("[")) if i != -1], default=-1)
    end = max(text.rfind("}"), text.rfind("]"))
    if start != -1 and end > start:
        return json.loads(text[start : end + 1])
    raise json.JSONDecodeError("no JSON object found", text, 0)


def _usage_record(node: str, model: str, msg: BaseMessage, latency: float) -> dict:
    meta = getattr(msg, "usage_metadata", None) or {}
    tin, tout = int(meta.get("input_tokens", 0)), int(meta.get("output_tokens", 0))
    reported = ((getattr(msg, "response_metadata", None) or {}).get("token_usage") or {}).get("cost")
    cost = compute_cost(model, tin, tout, reported)
    return {
        "node": node,
        "model": model,
        "input_tokens": tin,
        "output_tokens": tout,
        "latency_s": round(latency, 3),
        "actual_usd": cost.actual_usd,
        "theoretical_usd": cost.theoretical_usd,
        "pricing_source": cost.pricing_source,
    }


def call_json(
    node: str,
    config: dict | None,
    system: str,
    user: str,
    schema: type[T],
    *,
    model: str | None = None,
    temperature: float = 0.2,
) -> tuple[T, list[dict]]:
    """קורא למודל, מחזיר אובייקט Pydantic מאומת + רשומות usage (לחישוב עלויות לפי נוד)."""
    model = model or model_from_config(config)
    llm = LLM_FACTORY(config, model=model, temperature=temperature)
    messages: list[BaseMessage] = [SystemMessage(system), HumanMessage(user)]
    usage: list[dict] = []
    last_error = ""

    for attempt in range(2):  # ניסיון + ניסיון תיקון אחד
        t0 = time.perf_counter()
        reply = llm.invoke(messages, config={"run_name": f"{node}_llm", "tags": [node]})
        usage.append(_usage_record(node, model, reply, time.perf_counter() - t0))
        content = reply.content if isinstance(reply.content, str) else json.dumps(reply.content)
        try:
            return schema.model_validate(_extract_json(content)), usage
        except (json.JSONDecodeError, ValidationError) as exc:
            last_error = str(exc)[:600]
            messages += [
                reply,
                HumanMessage(
                    "התשובה שלך אינה JSON תקין לפי הסכמה. השגיאה:\n"
                    f"{last_error}\nהחזר אך ורק JSON תקין, בלי טקסט נוסף."
                ),
            ]
    raise LLMOutputError(
        f"הנוד '{node}' קיבל מהמודל {model} תשובה שאינה JSON תקין גם אחרי ניסיון תיקון.",
        "נסי שוב, או בחרי מודל חזק יותר עם /model.",
    )
