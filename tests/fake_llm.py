"""מודל מזויף לבדיקות – מאפשר להריץ את כל הגרף בלי רשת ובלי עלות.

מזהה לפי ה-system prompt איזה נוד קורא לו ומחזיר JSON מתאים, כולל usage_metadata.
"""

from __future__ import annotations

import json
import re

from langchain_core.messages import AIMessage

from agent import prompts


class FakeLLM:
    def __init__(self, model: str = "fake/model", *, guard_category: str | None = None,
                 review_scores: list[int] | None = None, broken_json_once: bool = False):
        self.model = model
        self.guard_category = guard_category
        self.review_scores = list(review_scores or [5])
        self.broken_json_once = broken_json_once
        self.calls: list[str] = []

    # מחקה את הממשק של ChatOpenAI.invoke
    def invoke(self, messages, config=None):
        system = messages[0].content
        user = messages[1].content
        if system == prompts.GUARD_SYSTEM:
            node, body = "guard", self._guard(user)
        elif system == prompts.PLAN_SYSTEM:
            node, body = "plan", self._plan(user)
        elif system == prompts.GENERATE_SYSTEM:
            node, body = "generate", self._generate(user)
        elif system == prompts.EVALUATE_SYSTEM:
            node, body = "evaluate", self._evaluate()
        else:  # judge ב-evals
            node, body = "judge", json.dumps({"relevance": 5, "factual_accuracy": 4, "completeness": 4,
                                              "format_compliance": 5, "data_quality": 4,
                                              "data_reliability": 5, "rationale": "ok"})
        self.calls.append(node)
        if self.broken_json_once and node == "generate" and self.calls.count("generate") == 1:
            body = "sorry, here is the quiz: {not json"
        return AIMessage(body, usage_metadata={"input_tokens": 1000, "output_tokens": 200, "total_tokens": 1200})

    def _guard(self, user: str) -> str:
        if self.guard_category:
            cat = self.guard_category
        elif re.search(r"מבחן|חידון|שאלות|quiz|test|exam", user, re.I):
            cat = "create_quiz"
        elif re.search(r"שלום|עזרה|יודע לעשות|help", user, re.I):
            cat = "help"
        else:
            cat = "out_of_scope"
        return json.dumps({"category": cat, "reason": "fake"})

    def _plan(self, user: str) -> str:
        m = re.search(r"(\d+)\s*(שאלות|questions)", user)
        return "```json\n" + json.dumps({"num_questions": int(m.group(1)) if m else 3, "difficulty": "medium",
                                         "topic": None, "language": "he", "output_format": "md"}) + "\n```"

    def _generate(self, user: str) -> str:
        n = int(re.search(r"Write (\d+) questions", user).group(1))
        chunks = re.findall(r"\[(C\d+)\]\n(.+)", user)
        qs = []
        for i in range(n):
            cid, line = chunks[i % len(chunks)]
            quote = " ".join(line.split()[:12])
            qs.append({"question": f"שאלה מספר {i + 1} על {cid}?", "options": [f"תשובה {i}-{j}" for j in range(4)],
                       "answer_index": i % 4, "explanation": "כך כתוב בטקסט", "source_chunk_id": cid,
                       "source_quote": quote})
        return json.dumps({"title": "מבחן בדיקה", "questions": qs}, ensure_ascii=False)

    def _evaluate(self) -> str:
        score = self.review_scores.pop(0) if len(self.review_scores) > 1 else self.review_scores[0]
        issues = [] if score >= 4 else [{"question": 1, "problem": "ambiguous", "fix": "clarify"}]
        return json.dumps({"score": score, "content_safe": True, "issues": issues})


def install(monkeypatch, **kwargs) -> FakeLLM:
    """מחליף את מפעל ה-LLM במודל המזויף. מחזיר את המופע לבדיקת הקריאות."""
    import agent.llm as llm_mod

    fake = FakeLLM(**kwargs)
    monkeypatch.setattr(llm_mod, "LLM_FACTORY", lambda config, model=None, temperature=0.2: fake)
    return fake
