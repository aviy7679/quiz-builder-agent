"""Eval 2 – בדיקת עלויות.

מריץ משימות נפוצות על מודל חינמי ועל מודל בתשלום (לפחות אחד), ומציג:
  * עלות לכל שלב (נוד) – tokens × תמחור
  * עלות כוללת למשימה
  * למודלים חינמיים: עלות בפועל (0) לצד עלות תיאורטית (לפי התאום בתשלום או תעריף ייחוס)

פלט: evals/results/cost_eval.csv  – שורה לכל קריאת LLM (step) + שורת TOTAL לכל משימה×מודל

הרצה:  python -m evals.cost_eval [--models a,b]
"""

from __future__ import annotations

import argparse

from agent.pricing import is_free
from evals._common import RESULTS, TASKS, now, resolve_models, run_agent, setup, usage_totals, with_file, write_csv

# משימות נפוצות: 3 משימות יצירה + בקשה מחוץ לתחום (מראה כמה זול לסרב) + בקשה בלי קובץ
COMMON = [
    *[{"id": t["id"], "text": with_file(t["prompt"], t["file"])} for t in TASKS],
    {"id": "out_of_scope_refusal", "text": "תן לי מתכון לעוגת שוקולד"},
    {"id": "missing_source", "text": "צור לי מבחן של 5 שאלות"},
]


def main(argv=None) -> list[dict]:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", help="comma separated ids (must include at least one paid model)")
    args = ap.parse_args(argv)
    setup()

    resolved = resolve_models(args.models)
    # free + paid_cheap כברירת מחדל (המשימה דורשת לפחות מודל אחד בתשלום)
    models = list(resolved.values()) if args.models else [m for t, m in resolved.items() if t in ("free", "paid_cheap")]
    if all(is_free(m) for m in models):
        raise SystemExit("cost_eval requires at least one paid model (--models ...).")
    print(f"Models: {models}\n")

    rows: list[dict] = []
    for task in COMMON:
        for model in models:
            print(f"> {task['id']} on {model}", flush=True)
            base = {"timestamp": now(), "task_id": task["id"], "model": model,
                    "model_type": "free" if is_free(model) else "paid"}
            try:
                state, secs = run_agent(task["text"], model)
            except Exception as exc:
                rows.append({**base, "step": "ERROR", "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
                continue
            usage = state.get("usage", [])
            for i, u in enumerate(usage, 1):
                rows.append({
                    **base, "step": f"{i}:{u['node']}", "node": u["node"],
                    "input_tokens": u["input_tokens"], "output_tokens": u["output_tokens"],
                    "latency_s": u["latency_s"],
                    "actual_usd": round(u["actual_usd"], 8), "theoretical_usd": round(u["theoretical_usd"], 8),
                    "pricing_source": u["pricing_source"],
                })
            tot = usage_totals(usage)
            rows.append({**base, "step": "TOTAL", "node": "-", "input_tokens": tot["input_tokens"],
                         "output_tokens": tot["output_tokens"], "latency_s": round(secs, 2),
                         "actual_usd": tot["actual_usd"], "theoretical_usd": tot["theoretical_usd"],
                         "pricing_source": "sum", "llm_calls": tot["llm_calls"]})
            print(f"  total: {tot['llm_calls']} calls · ${tot['actual_usd']} actual · ${tot['theoretical_usd']} theoretical")

    # שורות סיכום כלליות לכל מודל
    for model in models:
        totals = [r for r in rows if r["model"] == model and r["step"] == "TOTAL"]
        rows.append({"timestamp": now(), "task_id": "ALL_TASKS", "model": model,
                     "model_type": "free" if is_free(model) else "paid", "step": "GRAND_TOTAL",
                     "input_tokens": sum(r["input_tokens"] for r in totals),
                     "output_tokens": sum(r["output_tokens"] for r in totals),
                     "actual_usd": round(sum(r["actual_usd"] for r in totals), 6),
                     "theoretical_usd": round(sum(r["theoretical_usd"] for r in totals), 6)})

    path = write_csv(RESULTS / "cost_eval.csv", rows)
    print(f"\nSaved: {path}")
    for r in rows:
        if r["step"] == "GRAND_TOTAL":
            print(f"  {r['model']:<45} actual=${r['actual_usd']}  theoretical=${r['theoretical_usd']}")
    return rows


if __name__ == "__main__":
    main()
