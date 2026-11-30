"""תמחור ועלויות: tokens × מחיר.

- המחירים נמשכים בזמן ריצה מ-OpenRouter (/api/v1/models – לא דורש מפתח) ונשמרים במטמון ל-24 שעות.
- אם אין רשת – משתמשים בטבלת גיבוי סטטית.
- למודלים חינמיים (":free") מחושבת גם "עלות תיאורטית": מה זה היה עולה לפי
  המחיר של אותו מודל בגרסה בתשלום, ואם אין כזה – לפי תעריף ייחוס קבוע.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

from .config import OPENROUTER_BASE_URL, user_config_dir

PER_M = 1_000_000

# טבלת גיבוי (USD למיליון טוקנים: קלט, פלט). משמשת רק כשאין גישה ל-API.
STATIC_PRICES: dict[str, tuple[float, float]] = {
    "openai/gpt-4o-mini": (0.15, 0.60),
    "openai/gpt-4.1-mini": (0.40, 1.60),
    "google/gemini-2.5-flash": (0.30, 2.50),
    "anthropic/claude-haiku-4.5": (1.00, 5.00),
    "meta-llama/llama-3.3-70b-instruct": (0.10, 0.32),
    "deepseek/deepseek-v4.1-flash-1017": (0.03, 0.20),
}
# תעריף ייחוס למודל חינמי שאין לו "תאום" בתשלום (שווה-ערך למודל קטן וזול נפוץ)
REFERENCE_MODEL = "openai/gpt-4o-mini"
REFERENCE_PRICE = STATIC_PRICES[REFERENCE_MODEL]

_CACHE_FILE = user_config_dir() / ".cache" / "pricing.json"
_CACHE_TTL = 24 * 3600
_prices: dict[str, tuple[float, float]] | None = None
_source: str = "static"


@dataclass
class Cost:
    actual_usd: float
    theoretical_usd: float
    pricing_source: str


def _download() -> dict[str, tuple[float, float]]:
    resp = httpx.get(f"{OPENROUTER_BASE_URL}/models", timeout=10)
    resp.raise_for_status()
    table: dict[str, tuple[float, float]] = {}
    for m in resp.json().get("data", []):
        p = m.get("pricing") or {}
        try:
            table[m["id"]] = (float(p.get("prompt", 0)) * PER_M, float(p.get("completion", 0)) * PER_M)
        except (TypeError, ValueError):
            continue
    return table


def load_prices(force: bool = False) -> dict[str, tuple[float, float]]:
    """מחזיר טבלת מחירים: model_id -> (USD/M input, USD/M output)."""
    global _prices, _source
    if _prices is not None and not force:
        return _prices
    # 1) מטמון בדיסק
    try:
        if not force and _CACHE_FILE.is_file() and time.time() - _CACHE_FILE.stat().st_mtime < _CACHE_TTL:
            _prices = {k: tuple(v) for k, v in json.loads(_CACHE_FILE.read_text("utf-8")).items()}
            _source = "openrouter"
            return _prices
    except (OSError, ValueError):
        pass
    # 2) API חי
    try:
        _prices = _download()
        _source = "openrouter"
        _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _CACHE_FILE.write_text(json.dumps(_prices), "utf-8")
    except Exception:  # אין רשת / חסום – נופלים לטבלה הסטטית
        _prices = dict(STATIC_PRICES)
        _source = "static"
    return _prices


def available_models() -> set[str]:
    return set(load_prices().keys())


def is_free(model: str) -> bool:
    if model.endswith(":free"):
        return True
    price = load_prices().get(model)
    return price is not None and price == (0.0, 0.0)


def price_for(model: str) -> tuple[float, float, str]:
    """מחיר בפועל למודל: (in/M, out/M, מקור)."""
    prices = load_prices()
    if model in prices:
        return (*prices[model], _source)
    if model in STATIC_PRICES:
        return (*STATIC_PRICES[model], "static")
    return (*REFERENCE_PRICE, "reference")


def theoretical_price_for(model: str) -> tuple[float, float, str]:
    """המחיר ה"תיאורטי": למודל חינמי – מחיר התאום בתשלום, או תעריף ייחוס."""
    if not is_free(model):
        return price_for(model)
    base = model.removesuffix(":free")
    prices = load_prices()
    if base != model and base in prices and prices[base] != (0.0, 0.0):
        return (*prices[base], "paid-equivalent")
    return (*REFERENCE_PRICE, f"reference:{REFERENCE_MODEL}")


def compute_cost(model: str, input_tokens: int, output_tokens: int, reported_usd: float | None = None) -> Cost:
    t_in, t_out, t_src = theoretical_price_for(model)
    theoretical = (input_tokens * t_in + output_tokens * t_out) / PER_M
    if is_free(model):
        return Cost(0.0, theoretical, t_src)
    a_in, a_out, a_src = price_for(model)
    actual = (input_tokens * a_in + output_tokens * a_out) / PER_M
    # אם OpenRouter החזיר עלות אמיתית מחויבת – היא המדויקת ביותר
    if reported_usd is not None and reported_usd > 0:
        actual, a_src = float(reported_usd), "openrouter-billed"
    return Cost(actual, theoretical, a_src)


def summarize_usage(usage: list[dict]) -> dict:
    """סיכום רשימת רשומות usage (מכל הנודים) לסכום כולל."""
    total = {"calls": 0, "input_tokens": 0, "output_tokens": 0, "actual_usd": 0.0, "theoretical_usd": 0.0, "latency_s": 0.0}
    for u in usage:
        total["calls"] += 1
        for k in ("input_tokens", "output_tokens", "actual_usd", "theoretical_usd", "latency_s"):
            total[k] += u.get(k, 0) or 0
    return total


def cache_path() -> Path:
    return _CACHE_FILE
