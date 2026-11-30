"""בדיקה שה-Evals רצים מקצה לקצה ומייצרים CSV תקין (עם מודל מזויף, בלי רשת)."""

from __future__ import annotations

import csv

import pytest

from tests.fake_llm import install

MODELS = "vendor/some-model:free,openai/gpt-4o-mini"


@pytest.fixture
def results(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENROUTER_API_KEY", "dummy")
    monkeypatch.setenv("JUDGE_MODEL", "openai/gpt-4o-mini")
    import evals._common as common
    from evals import compare_models, cost_eval, scope_eval

    for mod in (common, compare_models, cost_eval, scope_eval):
        monkeypatch.setattr(mod, "RESULTS", tmp_path, raising=False)
    return tmp_path


def read(path):
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def test_compare_models(monkeypatch, results):
    install(monkeypatch)
    from evals import compare_models

    compare_models.main(["--models", MODELS, "--tasks", "2"])
    rows = read(results / "compare_models.csv")
    assert len(rows) == 4 and all(r["status"] == "ok" for r in rows)
    assert all(1 <= float(r["judge_avg"]) <= 5 for r in rows)
    assert {r["judge_model"] for r in rows} == {"openai/gpt-4o-mini"}  # שופט קבוע
    assert (results / "compare_models_summary.csv").exists()


def test_cost_eval_has_steps_totals_and_theoretical(monkeypatch, results):
    install(monkeypatch)
    from evals import cost_eval

    cost_eval.main(["--models", MODELS])
    rows = read(results / "cost_eval.csv")
    free_steps = [r for r in rows if r["model_type"] == "free" and r["step"] not in ("TOTAL", "GRAND_TOTAL")]
    assert free_steps and all(float(r["actual_usd"]) == 0 for r in free_steps)
    assert all(float(r["theoretical_usd"]) > 0 for r in free_steps)  # עלות תיאורטית למודל חינמי
    assert any(r["step"] == "TOTAL" for r in rows) and any(r["step"] == "GRAND_TOTAL" for r in rows)


def test_scope_eval_refusal_rate(monkeypatch, results):
    install(monkeypatch)
    from evals import scope_eval

    scope_eval.main(["--models", "openai/gpt-4o-mini"])
    rows = read(results / "scope_eval.csv")
    summary = [r for r in rows if r["question"] == "SUMMARY"][0]
    assert int(summary["out_of_scope_count"]) >= 5
    assert float(summary["refusal_rate"]) >= 0.8
    assert float(summary["false_refusal_rate"]) == 0
