"""Eval 1 – השוואת מודלים.

אותן משימות בדיוק רצות על כמה מודלים (חינמי / זול בתשלום / חזק בתשלום).
נמדד לכל ריצה:
  * זמן (אוטומטית)
  * איכות התשובה, איכות הנתונים ואמינות הנתונים – LLM-as-judge לפי evals/rubric.md (שופט קבוע)
  * grounded_ratio – מדד אמינות דטרמיניסטי (בלי LLM)
  * טוקנים ועלות

פלט: evals/results/compare_models.csv  (שורה לכל משימה×מודל)
      evals/results/compare_models_summary.csv  (ממוצע לכל מודל)

הרצה:  python -m evals.compare_models [--models a,b,c] [--tasks 1]
"""

from __future__ import annotations

import argparse
import statistics

from evals._common import RESULTS, TASKS, now, resolve_models, run_agent, setup, usage_totals, with_file, write_csv
from evals.judge import CRITERIA, grounded_ratio, judge
from evals._common import judge_model as pick_judge


def main(argv=None) -> list[dict]:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", help="comma separated OpenRouter ids (default: auto-pick free/cheap/strong)")
    ap.add_argument("--tasks", type=int, default=len(TASKS), help="number of tasks to run")
    args = ap.parse_args(argv)
    setup()

    models = resolve_models(args.models)
    jmodel = pick_judge()
    print(f"Models: {models}\nJudge (fixed): {jmodel}\n")
    rows: list[dict] = []

    for task in TASKS[: args.tasks]:
        source = task["file"].read_text(encoding="utf-8")
        request = with_file(task["prompt"], task["file"])
        for tier, model in models.items():
            print(f"> {task['id']} on {model} ...", flush=True)
            row = {"timestamp": now(), "task_id": task["id"], "model": model, "tier": tier, "judge_model": jmodel}
            try:
                state, secs = run_agent(request, model)
                quiz = state.get("quiz") or {}
                ev = state.get("evaluation") or {}
                row.update({
                    "status": "ok" if quiz else "no_quiz",
                    "latency_s": round(secs, 2),
                    **usage_totals(state.get("usage", [])),
                    "attempts": state.get("attempts"),
                    "evaluator_score": ev.get("score"),
                    "n_questions": len(quiz.get("questions", [])),
                    "grounded_ratio": grounded_ratio(quiz, state.get("chunks", [])) if quiz else 0,
                })
                if quiz:
                    scores, j_usage = judge(source, task["prompt"], quiz, jmodel)
                    row.update({c: scores[c] for c in CRITERIA})
                    row["judge_avg"] = scores["judge_avg"]
                    row["judge_rationale"] = scores["rationale"]
                    row["judge_cost_usd"] = round(sum(u["actual_usd"] for u in j_usage), 6)
            except Exception as exc:  # ממשיכים לשאר המודלים – השגיאה נרשמת ב-CSV
                row.update({"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
            print(f"  {row.get('status')} · {row.get('latency_s')}s · judge={row.get('judge_avg')} · ${row.get('actual_usd')}")
            rows.append(row)

    path = write_csv(RESULTS / "compare_models.csv", rows)

    # סיכום לכל מודל
    summary = []
    for tier, model in models.items():
        ok = [r for r in rows if r["model"] == model and r.get("judge_avg") is not None]
        allr = [r for r in rows if r["model"] == model]
        avg = lambda k, n=3: round(statistics.mean(float(r[k]) for r in ok), n) if ok else None  # noqa: E731
        summary.append({
            "model": model, "tier": tier, "runs": len(allr), "successful": len(ok),
            "avg_latency_s": avg("latency_s"), "avg_judge": avg("judge_avg"),
            **{f"avg_{c}": avg(c) for c in CRITERIA},
            "avg_grounded_ratio": avg("grounded_ratio"),
            "avg_actual_usd": avg("actual_usd", 6), "avg_theoretical_usd": avg("theoretical_usd", 6),
            "judge_model": jmodel,
        })
    write_csv(RESULTS / "compare_models_summary.csv", summary)
    print(f"\nSaved: {path}\nSaved: {RESULTS / 'compare_models_summary.csv'}")
    for s in summary:
        print(f"  {s['model']:<45} judge={s['avg_judge']}  latency={s['avg_latency_s']}s  cost=${s['avg_actual_usd']}")
    return rows


if __name__ == "__main__":
    main()
