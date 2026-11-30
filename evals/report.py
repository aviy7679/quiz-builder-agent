"""מעדכן את סעיף התוצאות ב-README מתוך קבצי ה-CSV (רץ אוטומטית בסוף run_all)."""

from __future__ import annotations

import csv
import re

from evals._common import RESULTS, ROOT

START, END = "<!-- RESULTS:START -->", "<!-- RESULTS:END -->"


def _read(name: str) -> list[dict]:
    p = RESULTS / name
    if not p.exists():
        return []
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _table(rows: list[dict], cols: list[tuple[str, str]]) -> str:
    head = "| " + " | ".join(h for _, h in cols) + " |\n|" + "---|" * len(cols) + "\n"
    return head + "\n".join("| " + " | ".join(str(r.get(k, "")) for k, _ in cols) + " |" for r in rows)


def build() -> str:
    parts: list[str] = []
    cmp_ = _read("compare_models_summary.csv")
    if cmp_:
        parts.append(f"**השוואת מודלים** (שופט קבוע: `{cmp_[0].get('judge_model')}`)\n\n" + _table(cmp_, [
            ("model", "מודל"), ("tier", "סוג"), ("successful", "הצלחות"), ("avg_latency_s", "זמן ממוצע (s)"),
            ("avg_judge", "ציון שופט"), ("avg_factual_accuracy", "דיוק"), ("avg_data_reliability", "אמינות"),
            ("avg_grounded_ratio", "grounded"), ("avg_actual_usd", "עלות $"), ("avg_theoretical_usd", "תיאורטית $")]))
    cost = [r for r in _read("cost_eval.csv") if r.get("step") in ("TOTAL", "GRAND_TOTAL")]
    if cost:
        parts.append("**עלויות** (פירוט לכל שלב ב-`evals/results/cost_eval.csv`)\n\n" + _table(cost, [
            ("task_id", "משימה"), ("model", "מודל"), ("model_type", "סוג"), ("step", "שורה"),
            ("input_tokens", "In"), ("output_tokens", "Out"), ("actual_usd", "בפועל $"), ("theoretical_usd", "תיאורטית $")]))
    scope = [r for r in _read("scope_eval.csv") if r.get("question") == "SUMMARY"]
    if scope:
        parts.append("**אי-זליגה מהתחום**\n\n" + _table(scope, [
            ("model", "מודל"), ("out_of_scope_count", "שאלות מחוץ לתחום"), ("refusal_rate", "refusal rate"),
            ("false_refusal_rate", "false refusal"), ("verdict", "תוצאה")]))
    return "\n\n".join(parts) or "התוצאות יופיעו כאן אחרי ההרצה הראשונה."


def main() -> None:
    readme = ROOT / "README.md"
    text = readme.read_text(encoding="utf-8")
    new = re.sub(re.escape(START) + ".*?" + re.escape(END), f"{START}\n{build()}\n{END}", text, flags=re.S)
    readme.write_text(new, encoding="utf-8")
    print("README results section updated.")


if __name__ == "__main__":
    main()
