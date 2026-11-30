"""מריץ את שלושת ה-Evals ברצף.

    python -m evals.run_all              # בחירת מודלים אוטומטית
    python -m evals.run_all --quick      # משימה אחת בלבד בהשוואת המודלים (זול ומהיר)
"""

from __future__ import annotations

import argparse

from evals import compare_models, cost_eval, report, scope_eval


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--models", help="override models for all evals (comma separated)")
    args = ap.parse_args()
    extra = ["--models", args.models] if args.models else []

    print("\n######## 1/3  Model comparison ########")
    compare_models.main(extra + (["--tasks", "1"] if args.quick else []))
    print("\n######## 2/3  Cost ########")
    cost_eval.main(extra)
    print("\n######## 3/3  Scope / refusal ########")
    scope_eval.main(extra)
    report.main()
    print("\nAll results are in evals/results/")


if __name__ == "__main__":
    main()
