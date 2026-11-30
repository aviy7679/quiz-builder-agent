"""הרחבות (Tools) של האייג'נט – קוד דטרמיניסטי, בלי LLM:

1. קריאת קבצים מקומיים: txt / md / pdf / docx
2. RAG: חיתוך המסמך לקטעים (chunking) + שליפה לפי BM25 (מימוש עצמי) עם נרמול לעברית
3. כתיבת המבחן לקובץ (Markdown / Word) – פעולה רגישה שמתבצעת רק אחרי אישור HITL

למה BM25 ולא embeddings?
  - עובד אופליין, בלי עלות ובלי תלות בספק embeddings.
  - מסמך לימוד הוא בדרך כלל עשרות קטעים – BM25 מצוין בסדר גודל כזה.
  - נארז בקלות ל-exe (Python טהור).
"""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import datetime
from pathlib import Path

from .config import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    MAX_FILE_MB,
    SMALL_DOC_CHARS,
    SUPPORTED_EXTENSIONS,
    TOP_K_MAX,
    TOP_K_MIN,
)
from .errors import DocumentError

# ============================================================
# 1. איתור וקריאת קבצים
# ============================================================

_EXT = "|".join(e.lstrip(".") for e in SUPPORTED_EXTENSIONS)
_PATH_PATTERNS = [
    re.compile(r"\[(?:קובץ|file)\s*:\s*(.+?)\]", re.I),                 # [קובץ: C:\a b\c.pdf]
    re.compile(rf"[\"'“”]([^\"'“”\n]+?\.(?:{_EXT}))[\"'“”]", re.I),       # "C:\a b\c.pdf"
    re.compile(rf"((?:[A-Za-z]:)?[\\/~.]?[^\s\"'<>|]*\.(?:{_EXT}))\b", re.I),  # /a/b.txt  C:\x\y.docx  notes.md
]


def find_file_paths(text: str) -> list[str]:
    """מחפש בטקסט נתיבים לקבצים נתמכים. מחזיר רק קבצים שקיימים בפועל."""
    found: list[str] = []
    for pat in _PATH_PATTERNS:
        for m in pat.finditer(text or ""):
            raw = m.group(1).strip()
            p = Path(raw).expanduser()
            if p.is_file():
                s = str(p.resolve())
                if s not in found:
                    found.append(s)
    return found


def mentioned_missing_file(text: str) -> str | None:
    """אם המשתמש הזכיר קובץ שלא קיים – מחזיר את השם (כדי לתת שגיאה ברורה)."""
    for pat in _PATH_PATTERNS:
        for m in pat.finditer(text or ""):
            raw = m.group(1).strip()
            if not Path(raw).expanduser().is_file():
                return raw
    return None


def load_document(path: str | Path) -> str:
    p = Path(path).expanduser()
    if not p.is_file():
        raise DocumentError(f"הקובץ לא נמצא: {p}", "בדקי את הנתיב. אפשר לגרור את הקובץ לחלון הטרמינל כדי להדביק נתיב מדויק.")
    ext = p.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise DocumentError(f"סוג קובץ לא נתמך: {ext}", f"סוגים נתמכים: {', '.join(SUPPORTED_EXTENSIONS)}")
    size_mb = p.stat().st_size / 1_048_576
    if size_mb > MAX_FILE_MB:
        raise DocumentError(f"הקובץ גדול מדי ({size_mb:.1f}MB).", f"הגבול הוא {MAX_FILE_MB}MB. נסי לפצל אותו.")

    try:
        if ext == ".pdf":
            text = _read_pdf(p)
        elif ext == ".docx":
            text = _read_docx(p)
        else:
            text = _read_text(p)
    except DocumentError:
        raise
    except Exception as exc:  # קובץ פגום / מוצפן
        raise DocumentError(f"לא הצלחתי לקרוא את הקובץ ({type(exc).__name__}).", "ייתכן שהקובץ פגום או מוגן בסיסמה.") from exc

    text = normalize_text(text)
    if len(text) < 200:
        raise DocumentError(
            "בקובץ כמעט אין טקסט שאפשר לקרוא.",
            "אם זה PDF סרוק (תמונה) – צריך קודם להמיר אותו לטקסט (OCR).",
        )
    return text


def _read_text(p: Path) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1255", "latin-1"):
        try:
            return p.read_text(encoding=enc)
        except UnicodeDecodeError:
            continue
    raise DocumentError("לא הצלחתי לפענח את קידוד הקובץ.", "שמרי אותו מחדש בקידוד UTF-8.")


def _read_pdf(p: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(p))
    if reader.is_encrypted:
        raise DocumentError("קובץ ה-PDF מוגן בסיסמה.", "הסירי את ההגנה ונסי שוב.")
    return "\n\n".join((page.extract_text() or "") for page in reader.pages)


def _read_docx(p: Path) -> str:
    import docx

    d = docx.Document(str(p))
    parts = [para.text for para in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ============================================================
# 2. RAG – חיתוך ושליפה
# ============================================================

def chunk_text(text: str, size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[dict]:
    """חותך לפי פסקאות, ומאחד פסקאות קצרות עד ~size תווים. קטע ארוך מדי נחתך עם חפיפה."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n|\n(?=#)", text) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for para in paragraphs:
        if len(para) > size:  # פסקה ענקית – חיתוך עם חפיפה
            if buf:
                chunks.append(buf)
                buf = ""
            start = 0
            while start < len(para):
                chunks.append(para[start : start + size])
                start += size - overlap
            continue
        if len(buf) + len(para) + 1 <= size:
            buf = f"{buf}\n{para}".strip()
        else:
            chunks.append(buf)
            buf = para
    if buf:
        chunks.append(buf)
    return [{"id": f"C{i + 1}", "text": c} for i, c in enumerate(chunks)]


_NIQQUD = re.compile(r"[\u0591-\u05C7]")
_TOKEN = re.compile(r"[\w\u05D0-\u05EA]+", re.U)
_HE_PREFIXES = ("וה", "שה", "בה", "לה", "מה", "כש", "ו", "ה", "ב", "ל", "מ", "ש", "כ")
_STOP = {"של", "את", "על", "עם", "זה", "זו", "הוא", "היא", "הם", "גם", "או", "כי", "אם", "לא", "יש", "אין",
         "the", "a", "an", "of", "to", "in", "and", "is", "are", "on", "for", "with"}


def tokenize(text: str) -> list[str]:
    """טוקניזציה פשוטה לעברית/אנגלית: הסרת ניקוד, אותיות קטנות, הסרת תחיליות (ו/ה/ב/ל/מ/ש/כ)."""
    text = _NIQQUD.sub("", text.lower())
    out: list[str] = []
    for tok in _TOKEN.findall(text):
        if tok in _STOP or len(tok) < 2:
            continue
        out.append(tok)
        if re.match(r"[\u05D0-\u05EA]", tok) and len(tok) > 3:
            for pre in _HE_PREFIXES:
                if tok.startswith(pre) and len(tok) - len(pre) >= 3:
                    out.append(tok[len(pre):])  # גם הצורה בלי התחילית
                    break
    return out


def bm25_scores(chunks: list[dict], query: str, k1: float = 1.5, b: float = 0.75) -> list[float]:
    """BM25 Okapi – מימוש קצר בלי תלויות (שומר על exe קטן).

    score(d, q) = Σ IDF(t) · tf(t,d)·(k1+1) / (tf(t,d) + k1·(1 − b + b·|d|/avgdl))
    IDF מעניש מילים שמופיעות בכל הקטעים; k1 מגביל את ההשפעה של חזרות; b מנרמל לפי אורך הקטע.
    """
    corpus = [tokenize(c["text"]) for c in chunks]
    q = tokenize(query)
    if not q or not corpus:
        return [0.0] * len(chunks)
    n = len(corpus)
    avgdl = sum(len(d) for d in corpus) / n or 1.0
    df: dict[str, int] = {}
    for doc in corpus:
        for t in set(doc):
            df[t] = df.get(t, 0) + 1
    scores = []
    for doc in corpus:
        tf: dict[str, int] = {}
        for t in doc:
            tf[t] = tf.get(t, 0) + 1
        s = 0.0
        for t in q:
            if t not in tf:
                continue
            idf = math.log((n - df[t] + 0.5) / (df[t] + 0.5) + 1)
            s += idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * len(doc) / avgdl))
        scores.append(s)
    return scores


def _spread(chunks: list[dict], k: int) -> list[dict]:
    """בחירה מפוזרת לאורך המסמך – כשאין נושא ממוקד, כדי לכסות את כל החומר."""
    if len(chunks) <= k:
        return list(chunks)
    step = len(chunks) / k
    return [chunks[math.floor(i * step)] for i in range(k)]


def select_context(chunks: list[dict], query: str | None, n_questions: int) -> tuple[list[dict], str]:
    """מחזיר (קטעים נבחרים, שיטה). השיטה מוצגת למשתמש ונשמרת ל-LangSmith."""
    total = sum(len(c["text"]) for c in chunks)
    if total <= SMALL_DOC_CHARS:
        return list(chunks), "full-document"
    k = max(TOP_K_MIN, min(TOP_K_MAX, n_questions))
    if not query or not query.strip():
        return _spread(chunks, k), "spread"
    scores = bm25_scores(chunks, query)
    ranked = sorted(range(len(chunks)), key=lambda i: scores[i], reverse=True)
    picked = [i for i in ranked[:k] if scores[i] > 0]
    if not picked:  # הנושא לא נמצא במסמך – נופלים לפיזור
        return _spread(chunks, k), "spread(no-match)"
    picked.sort()  # שמירה על סדר המסמך – הקשר קריא יותר למודל
    return [dict(chunks[i], score=round(scores[i], 3)) for i in picked], "bm25"


def grounding_overlap(quote: str, source: str) -> float:
    """כמה מהמילים בציטוט מופיעות בקטע המקור (0..1). בדיקה דטרמיניסטית לאמינות."""
    q = set(tokenize(quote))
    if not q:
        return 0.0
    s = set(tokenize(source))
    return len(q & s) / len(q)


# ============================================================
# 3. פלט – תצוגה ושמירה
# ============================================================

LETTERS_HE = ["א", "ב", "ג", "ד", "ה", "ו"]


def render_quiz_markdown(quiz: dict, with_answers: bool = True) -> str:
    lines = [f"# {quiz.get('title', 'מבחן')}", ""]
    for i, q in enumerate(quiz.get("questions", []), 1):
        lines.append(f"**{i}. {q['question']}**")
        for j, opt in enumerate(q["options"]):
            lines.append(f"   {LETTERS_HE[j]}. {opt}")
        lines.append("")
    if with_answers:
        lines += ["---", "## מפתח תשובות", ""]
        for i, q in enumerate(quiz.get("questions", []), 1):
            letter = LETTERS_HE[q["answer_index"]]
            lines.append(f"{i}. **{letter}** – {q.get('explanation', '')}  _(מקור: {q.get('source_chunk_id', '?')})_")
    return "\n".join(lines).strip() + "\n"


def _slug(title: str) -> str:
    s = re.sub(r"[^\w\u05D0-\u05EA\- ]", "", title).strip().replace(" ", "_")
    return (s or "quiz")[:40]


def save_quiz(quiz: dict, out_dir: str | Path, fmt: str = "md") -> Path:
    """שומר את המבחן לקובץ. נקרא רק אחרי אישור משתמש (HITL)."""
    out = Path(out_dir).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out / f"{_slug(quiz.get('title', 'quiz'))}_{stamp}.{fmt}"
    if fmt == "docx":
        _save_docx(quiz, path)
    else:
        student = render_quiz_markdown(quiz, with_answers=False)
        key = render_quiz_markdown(quiz, with_answers=True).split("---", 1)[-1]
        path.write_text(student + "\n\n---\n" + key.strip() + "\n", encoding="utf-8")
    return path


def _save_docx(quiz: dict, path: Path) -> None:
    import docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    d = docx.Document()

    def rtl(par):
        """פסקה מימין לשמאל (w:bidi) + יישור לימין."""
        par.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        bidi = OxmlElement("w:bidi")
        bidi.set(qn("w:val"), "1")
        par._p.get_or_add_pPr().append(bidi)
        return par

    rtl(d.add_heading(quiz.get("title", "מבחן"), level=1))
    for i, q in enumerate(quiz["questions"], 1):
        rtl(d.add_paragraph()).add_run(f"{i}. {q['question']}").bold = True
        for j, opt in enumerate(q["options"]):
            rtl(d.add_paragraph(f"{LETTERS_HE[j]}. {opt}"))
    d.add_page_break()
    rtl(d.add_heading("מפתח תשובות", level=2))
    for i, q in enumerate(quiz["questions"], 1):
        rtl(d.add_paragraph(f"{i}. {LETTERS_HE[q['answer_index']]} – {q.get('explanation', '')}"))
    d.save(str(path))
