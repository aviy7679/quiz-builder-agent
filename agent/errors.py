"""שגיאות ברורות למשתמש.

כל שגיאה צפויה מתורגמת להודעה קצרה בעברית + רמז מה לעשות.
את ה-traceback המלא שומרים בקובץ לוג (ולא מציפים בו את המסך).
"""

from __future__ import annotations


class AgentError(Exception):
    """שגיאה צפויה עם הודעה ידידותית."""

    title = "שגיאה"

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint


class MissingAPIKeyError(AgentError):
    title = "חסר מפתח API"


class DocumentError(AgentError):
    title = "בעיה בקובץ"


class LLMOutputError(AgentError):
    title = "המודל החזיר פלט לא תקין"


def explain(exc: BaseException) -> tuple[str, str, str]:
    """מחזיר (כותרת, הודעה, רמז) לכל חריגה – כולל שגיאות OpenRouter/רשת."""
    if isinstance(exc, AgentError):
        return exc.title, exc.message, exc.hint

    name = type(exc).__name__
    status = getattr(exc, "status_code", None)
    text = str(exc)

    if isinstance(exc, UnicodeEncodeError) and "authorization" in text.lower():
        return ("מפתח OpenRouter לא תקין", "המפתח מכיל תווים שאינם באנגלית – כנראה הודבק טקסט אחר במקום המפתח.",
                "הקלידי /key והדביקי את המפתח מ-openrouter.ai/keys (או תקני את OPENROUTER_API_KEY בקובץ .env).")
    if status == 401 or name == "AuthenticationError":
        return ("מפתח OpenRouter לא תקין", "השרת דחה את המפתח (401).",
                "בדקי את OPENROUTER_API_KEY בקובץ .env, או הריצי /key כדי להזין מפתח חדש.")
    if status == 402 or "insufficient" in text.lower() or "credits" in text.lower():
        return ("אין מספיק קרדיט", "לחשבון OpenRouter אין יתרה עבור המודל הזה (402).",
                "החליפי למודל חינמי עם /model, או הוסיפי קרדיט ב-openrouter.ai/credits.")
    if status == 404 or name == "NotFoundError":
        return ("המודל לא נמצא", "OpenRouter לא מכיר את מזהה המודל שנבחר (404).",
                "הקלידי /models כדי לראות מודלים זמינים, ואז /model <id>.")
    if status == 429 or name == "RateLimitError":
        return ("חריגה ממגבלת קצב", "נשלחו יותר מדי בקשות בזמן קצר (429). במודלים חינמיים המגבלה נמוכה.",
                "המתיני דקה ונסי שוב, או בחרי מודל אחר.")
    if name in ("APIConnectionError", "ConnectError", "ConnectTimeout") or "connection" in text.lower():
        return ("אין חיבור לשרת", "לא הצלחתי להתחבר ל-OpenRouter.",
                "בדקי חיבור לאינטרנט / חומת אש, ונסי שוב.")
    if name in ("APITimeoutError", "TimeoutException", "ReadTimeout"):
        return ("תם הזמן", "המודל לא הגיב בזמן.", "נסי שוב, או בחרי מודל מהיר יותר.")
    if isinstance(exc, KeyboardInterrupt):
        return ("בוטל", "הפעולה בוטלה על ידי המשתמש.", "")
    return ("שגיאה לא צפויה", f"{name}: {text[:300]}", "הפרטים המלאים נשמרו ב-logs/agent_errors.log")
