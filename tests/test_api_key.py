"""בדיקות לאימות מפתח OpenRouter (באג: הדבקה שגויה עם עברית נשמרה כמפתח)."""

from __future__ import annotations

import pytest

from agent.config import key_problem, mask_key
from agent.errors import MissingAPIKeyError, explain

GOOD = "sk-or-v1-" + "a1b2c3d4" * 8


def test_valid_key_passes():
    assert key_problem(GOOD) is None
    assert key_problem(f"  {GOOD}\n") is None  # רווחים בקצוות נחתכים


@pytest.mark.parametrize("bad", [
    "",
    "sk-or-v1-abc שלום",                       # עברית
    "x" * 900,                                  # הודבק טקסט ארוך
    f'"{GOOD}"',                                # מרכאות
    "sk-or-v1 abc def ghi jkl mno pqr",         # רווחים
    "short",
])
def test_bad_keys_rejected(bad):
    assert key_problem(bad)


def test_get_llm_rejects_bad_key_with_clear_error(monkeypatch):
    from agent.llm import get_llm

    monkeypatch.setenv("OPENROUTER_API_KEY", "טקסט שהודבק בטעות " * 50)
    with pytest.raises(MissingAPIKeyError) as e:
        get_llm({"configurable": {"model": "openai/gpt-4o-mini"}})
    assert "אינו תקין" in e.value.message


def test_unicode_header_error_is_explained():
    title, msg, hint = explain(UnicodeEncodeError("ascii", "x" * 5, 0, 1, "ordinal not in range(128) (header 'Authorization')"))
    assert title == "מפתח OpenRouter לא תקין" and "/key" in hint


def test_mask_never_shows_full_key():
    masked = mask_key(GOOD)
    assert GOOD not in masked and masked.startswith("sk-or-v1")


def test_cli_does_not_save_bad_key(monkeypatch, tmp_path):
    """הדבקה שגויה → שגיאה וניסיון חוזר; רק מפתח תקין נשמר."""
    import agent.cli as cli

    answers = iter(["שלום " * 100, GOOD])
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": next(answers))
    monkeypatch.setattr(cli.ui, "ask_yes_no", lambda q: True)
    monkeypatch.setattr(cli, "user_config_dir", lambda: tmp_path)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    assert cli.ask_for_key() is True
    saved = (tmp_path / ".env").read_text("utf-8")
    assert saved.strip() == f"OPENROUTER_API_KEY={GOOD}"


def test_cli_detects_bad_saved_key_at_startup(monkeypatch, tmp_path):
    import agent.cli as cli

    monkeypatch.setenv("OPENROUTER_API_KEY", "טקסט " * 200)
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt="": GOOD)
    monkeypatch.setattr(cli.ui, "ask_yes_no", lambda q: False)
    assert cli.ask_for_key() is True
    import os
    assert os.environ["OPENROUTER_API_KEY"] == GOOD
