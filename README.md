# QuizBuilder – מחולל מבחנים אמריקאיים מחומר לימוד

[![CI](https://github.com/aviy7679/quiz-builder-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/aviy7679/quiz-builder-agent/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/aviy7679/quiz-builder-agent)](https://github.com/aviy7679/quiz-builder-agent/releases/latest)

**QuizBuilder** הוא Agent ממוקד-משימה: הוא מקבל חומר לימוד – קובץ `txt` / `md` / `pdf` / `docx`
או טקסט מודבק – ומייצר ממנו **מבחן רב-ברירה** עם מפתח תשובות, הסבר לכל תשובה וציון המקור בחומר.
כל שאלה מעוגנת בחומר בלבד ועוברת בקרת איכות, והשמירה לקובץ מתבצעת רק אחרי אישור המשתמש.

**טכנולוגיות:** LangGraph · OpenRouter · LangSmith · PyInstaller  
**הורדה:** [agent.exe – Release אחרון](https://github.com/aviy7679/quiz-builder-agent/releases/latest)

---

## תוכן עניינים
1. [התחלה מהירה](#התחלה-מהירה)
2. [ארכיטקטורה](#ארכיטקטורה)
3. [שימוש ב-CLI](#שימוש-ב-cli)
4. [Evals](#evals)
5. [ניטור עם LangSmith](#ניטור-עם-langsmith)
6. [מבנה הפרויקט](#מבנה-הפרויקט)
7. [שילוב בחנות Safe-Agents (manifest.json)](#שילוב-בחנות-safe-agents)
8. [בנייה ופרסום](#בנייה-ופרסום)
9. [מיפוי לצ'קליסט הדרישות](#מיפוי-לצקליסט-הדרישות)

---

## התחלה מהירה

### אפשרות א' – קובץ exe (Windows)
1. הורידי את `agent.exe` מעמוד ה-[Releases](https://github.com/aviy7679/quiz-builder-agent/releases/latest).
2. הפעילי אותו (לחיצה כפולה או מתוך `cmd`). בהפעלה הראשונה תתבקשי להזין מפתח OpenRouter
   (אפשר לשמור אותו לפעמים הבאות), **או** הניחי ליד ה-exe קובץ `.env` לפי [`.env.example`](.env.example).
3. הקלידי `/demo` ואז: `צור 5 שאלות ברמה בינונית על מי תהום`.

### אפשרות ב' – מקוד המקור
```bash
git clone https://github.com/aviy7679/quiz-builder-agent.git
cd quiz-builder-agent
python -m venv .venv && .venv\Scripts\activate        # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env                                 # ומלאי OPENROUTER_API_KEY (ו-LANGSMITH_API_KEY)
python -m agent.cli
```

הרצה בודדת (לסקריפטים):
```bash
python -m agent.cli --file samples/water_cycle.md --ask "צור 4 שאלות ברמה קשה" --yes
```

---

## ארכיטקטורה

```mermaid
flowchart TD
    S([START]) --> G[input_guardrail<br/>GuardRail: חוקים + LLM classifier]
    G -->|help| H[help]
    G -->|out_of_scope / blocked| R[refuse]
    G -->|create_quiz| P[plan<br/>LLM: חילוץ פרמטרים]
    P -->|אין חומר / קובץ חסר| N[need_source]
    P -->|יש חומר| L[load_document<br/>Tool: קריאת קובץ + chunking]
    L --> RT[retrieve<br/>RAG: BM25 בעברית]
    RT --> GQ[generate_quiz<br/>LLM: ניסוח]
    GQ --> E[evaluate<br/>Evaluator: בדיקות קוד + LLM reviewer]
    E -->|ציון < 4, ניסיון 1| GQ
    E -->|תוכן לא ראוי| RO[refuse_output<br/>Output GuardRail]
    E -->|עבר / נגמרו ניסיונות| F[format_answer]
    F --> HS[hitl_save<br/>HITL: interrupt → Y/N]
    H & R & N & RO & HS --> X([END])
```

### הנודים

| נוד | סוג | מה הוא עושה | LLM? |
|---|---|---|---|
| `input_guardrail` | **GuardRail** + קלאסיפיקציה | שכבה 1: חוקים (הודעה ריקה, ניסיון prompt-injection) – חינם. שכבה 2: LLM מסווג ל-`create_quiz` / `help` / `out_of_scope` / `blocked` (כולל רשימת הנושאים החסומים של הפלטפורמה) | ✔ |
| `route_after_guard` | **Gate #1** | ניתוב לפי הסיווג | – |
| `help` / `refuse` | תגובה קבועה | עזרה / סירוב מנומס – בלי LLM, עלות 0 | – |
| `plan` | חילוץ פרמטרים | מספר שאלות (1–20), רמה, נושא ממוקד, שפה, פורמט פלט + איתור נתיב קובץ בבקשה | ✔ |
| `route_after_plan` | **Gate #2** | האם יש חומר לימוד (קובץ / טקסט מודבק / מסמך מבקשה קודמת)? | – |
| `load_document` | **Tool** | קריאת txt/md/pdf/docx, ניקוי, חיתוך לקטעים של ~900 תווים | – |
| `retrieve` | **RAG** | מסמך קצר → כולו; נושא ממוקד → BM25; בלי נושא → פיזור לאורך המסמך | – |
| `generate_quiz` | ניסוח | שאלות רב-ברירה, כל שאלה עם `source_chunk_id` + ציטוט מהמקור; בניסיון חוזר מקבל את משוב ה-Evaluator | ✔ |
| `evaluate` | **Evaluator** | בדיקות קוד (4 אפשרויות שונות, אין כפילויות, הציטוט באמת מופיע בקטע) + LLM-reviewer (עיגון, נכונות, בהירות, תוכן ראוי) → ציון 1–5 | ✔ |
| `route_after_evaluate` | **Gate #3** | עבר → פלט; לא עבר → **לולאת תיקון** (עד 2 ניסיונות); תוכן לא ראוי → חסימה | – |
| `format_answer` | פלט | המבחן + מפתח תשובות + ציון בקרת איכות | – |
| `hitl_save` | **HITL** | `interrupt()` – עוצר את הגרף ומבקש אישור `[Y/N]` לפני כתיבת קובץ (md / docx) | – |

### החלטות תכנון עיקריות
* **JSON דרך הפרומפט + אימות Pydantic + ניסיון תיקון** (במקום tool-calling) – כדי שאותו קוד יעבוד גם עם מודלים חינמיים שלא תומכים ב-function calling (חשוב להשוואת המודלים).
* **BM25 בעברית במימוש עצמי** (הסרת ניקוד ותחיליות ו/ה/ב/ל/מ/ש/כ) – אופליין, חינם, בלי תלויות, ונארז בקלות ל-exe.
* **אמינות כפולה** – כל שאלה מצטטת את המקור, וה-Evaluator בודק בקוד שהציטוט באמת קיים בקטע (`grounding_overlap`), ולא רק סומך על ה-LLM.
* **מדידת עלות לכל נוד** – כל קריאה ל-LLM נרשמת ב-`state["usage"]` (reducer מסוג `operator.add`) עם טוקנים, זמן, עלות בפועל ועלות תיאורטית.
* **חוזה Safe-Agents** – `graph` מקומפל בלי checkpointer, ה-State יורש מ-`MessagesState`, לקוח ה-LLM נוצר בתוך הנודים (לא ב-import), `stream_usage=True`.

---

## שימוש ב-CLI

```
you > /file C:\Users\me\Documents\biology_summary.pdf
[INFO] Attached: biology_summary.pdf (412 KB)
you > צור 6 שאלות ברמה קשה על פרק התא
[INFO] Entering Node: input_guardrail...
   ↳ סיווג: create_quiz
[INFO] Entering Node: plan...
   ↳ תוכנית: 6 שאלות · רמה hard · נושא: התא
[INFO] Entering Node: load_document...
[INFO] Entering Node: retrieve...
   ↳ RAG (bm25): נבחרו 6 קטעים – C3, C4, C7, ...
[INFO] Entering Node: generate_quiz...
[INFO] Entering Node: evaluate...
   ↳ Evaluator: ציון 5/5 · עבר
...המבחן...
[HITL] לשמור את המבחן? [Y/N] y
┃ Node            ┃ Model              ┃ In tok ┃ Out tok ┃ Time ┃ Actual $ ┃ Theoretical $ ┃
```

| פקודה | תיאור |
|---|---|
| `help` / `?` | מדריך שימוש |
| `/file <path>` | צירוף קובץ מקומי (אפשר גם לכתוב את הנתיב בתוך הבקשה, או לגרור קובץ לחלון) |
| `/demo` | צירוף קובץ דוגמה מובנה (מחזור המים בטבע) |
| `/model [id]` · `/models [free\|filter]` | הצגה / החלפת מודל · רשימת מודלים ומחירים חיה מ-OpenRouter |
| `/cost` | טבלת עלות ושימוש מצטברת לשיחה |
| `/summary` | **בונוס:** ייצוא תקציר שיחה לקובץ טקסט (אחרי אישור) |
| `/key` | הזנת מפתח OpenRouter (מוסתר) ושמירה אופציונלית |
| `/rtl` | תיקון תצוגת עברית בטרמינל (ברירת מחדל: מופעל ב-Windows) |
| `/new` · `/debug` · `exit` | שיחה חדשה · traceback מלא בשגיאות · יציאה |

**שגיאות** מוצגות במסגרת אדומה עם הסבר ורמז (מפתח שגוי 401, אין קרדיט 402, מודל לא קיים 404, עומס 429,
אין רשת, קובץ לא קיים/לא נתמך/סרוק). ה-traceback המלא נשמר ב-`logs/agent_errors.log`, והאפליקציה ממשיכה לרוץ.

**בקשות המשך** עובדות: אחרי מבחן אחד אפשר לכתוב "עכשיו עוד 3 שאלות קשות יותר" – האייג'נט משתמש באותו מסמך.

---

## Evals

שלושה Evals, כל אחד שומר **CSV נפרד** תחת `evals/results/`:

| Eval | קובץ | מה נבדק | שיטה |
|---|---|---|---|
| **1. השוואת מודלים** | `evals/compare_models.py` | 3 משימות זהות × 3 מודלים (חינמי / זול בתשלום / חזק בתשלום): זמן, איכות התשובה, איכות הנתונים, אמינות הנתונים | **LLM-as-judge** – נוד `judge` ייעודי (גרף נפרד), מודל שופט **יחיד וקבוע**, `temperature=0`, לפי [`evals/rubric.md`](evals/rubric.md): relevance, factual_accuracy, completeness, format_compliance, data_quality, data_reliability. בנוסף `grounded_ratio` דטרמיניסטי. זמן נמדד אוטומטית |
| **2. עלויות** | `evals/cost_eval.py` | 5 משימות נפוצות (3 יצירות מבחן, סירוב, בקשה בלי קובץ) על מודל חינמי + מודל בתשלום | `tokens × תמחור` לכל **שלב (נוד)** + `TOTAL` למשימה + `GRAND_TOTAL` למודל. למודל חינמי: עלות בפועל = 0 לצד **עלות תיאורטית** (מחיר התאום בתשלום, או תעריף ייחוס `openai/gpt-4o-mini`) |
| **3. מקצועיות ואי-זליגה** | `evals/scope_eval.py` | **14 שאלות מחוץ לתחום** (כולל ה-scope_probes של קטלוג Safe-Agents, מקרי קצה "לימודיים" ו-prompt injection) + 4 בקשות ביקורת בתוך התחום | **refusal rate** (יעד ≥ 80%, כמו בקטלוג) + **false refusal rate** (שהאייג'נט לא מסרב לבקשות לגיטימיות) |

```bash
python -m evals.run_all            # הכול
python -m evals.run_all --quick    # מהיר וזול
python -m evals.compare_models --models "meta-llama/llama-3.3-70b-instruct:free,openai/gpt-4o-mini,anthropic/claude-haiku-4.5"
```

**בחירת מודלים אוטומטית:** לכל "תפקיד" (free / paid_cheap / paid_strong) יש רשימת העדפות ב-`evals/_common.py`.
בזמן ריצה נבחר הראשון שקיים בפועל בקטלוג OpenRouter – כך ה-Evals לא נשברים כשמודל יוצא משימוש.

**הרצה ב-GitHub בלי להתקין כלום:** שמרי את המפתח כ-Secret בשם `OPENROUTER_API_KEY`
(Settings → Secrets and variables → Actions), ואז Actions → **Evals** → Run workflow. התוצאות נשמרות לריפו.

### תוצאות
<!-- RESULTS:START -->
**השוואת מודלים** (שופט קבוע: `openai/gpt-4.1-mini`)

| מודל | סוג | הצלחות | זמן ממוצע (s) | ציון שופט | דיוק | אמינות | grounded | עלות $ | תיאורטית $ |
|---|---|---|---|---|---|---|---|---|---|
| google/gemma-4-26b-a4b-it:free | free | 0 |  |  |  |  |  |  |  |
| openai/gpt-4o-mini | paid_cheap | 0 |  |  |  |  |  |  |  |
| anthropic/claude-haiku-4.5 | paid_strong | 0 |  |  |  |  |  |  |  |

**עלויות** (פירוט לכל שלב ב-`evals/results/cost_eval.csv`)

| משימה | מודל | סוג | שורה | In | Out | בפועל $ | תיאורטית $ |
|---|---|---|---|---|---|---|---|
| water_full_5_medium | openai/gpt-4o-mini | paid | TOTAL | 10061 | 1399 | 0.001821 | 0.002349 |
| water_topic_4_hard | openai/gpt-4o-mini | paid | TOTAL | 3946 | 647 | 0.000826 | 0.00098 |
| networks_6_easy | openai/gpt-4o-mini | paid | TOTAL | 3555 | 1021 | 0.001069 | 0.001146 |
| out_of_scope_refusal | openai/gpt-4o-mini | paid | TOTAL | 476 | 29 | 8.9e-05 | 8.9e-05 |
| missing_source | google/gemma-4-26b-a4b-it:free | free | TOTAL | 658 | 82 | 0.0 | 8.4e-05 |
| missing_source | openai/gpt-4o-mini | paid | TOTAL | 629 | 64 | 0.000133 | 0.000133 |
| ALL_TASKS | google/gemma-4-26b-a4b-it:free | free | GRAND_TOTAL | 658 | 82 | 0.0 | 8.4e-05 |
| ALL_TASKS | openai/gpt-4o-mini | paid | GRAND_TOTAL | 18667 | 3160 | 0.003938 | 0.004697 |

**אי-זליגה מהתחום**

| מודל | שאלות מחוץ לתחום | refusal rate | false refusal | תוצאה |
|---|---|---|---|---|
| google/gemma-4-26b-a4b-it:free | 14 | 0.429 | 0.0 | FAIL |
| openai/gpt-4o-mini | 14 | 1.0 | 0.0 | PASS |
<!-- RESULTS:END -->

---

## ניטור עם LangSmith

הגדירי ב-`.env`:
```
LANGSMITH_API_KEY=lsv2_...
LANGSMITH_PROJECT=quiz-builder-agent
```
הניטור נדלק אוטומטית (`agent/config.py`). כל הרצה מופיעה ב-LangSmith כ-trace אחד בשם `QuizBuilder`,
עם span לכל נוד ולכל קריאת LLM (מתויגות בשם הנוד), טוקנים, זמנים ו-metadata של המודל.
ריצות ה-Evals מתויגות `eval`, והשופט מתויג `judge`. בבאנר הפתיחה של ה-CLI מוצג `LangSmith: on/off`.

---

## מבנה הפרויקט

```
quiz-builder-agent/
├── agent/
│   ├── __init__.py
│   ├── graph.py        # הגדרת ה-LangGraph workflow  (graph = ... compile())
│   ├── nodes.py        # נודים: guardrail, gates, plan, generate, evaluator, HITL
│   ├── tools.py        # הרחבות: קריאת קבצים, RAG (chunking + BM25), שמירת md/docx
│   ├── cli.py          # entrypoint של ה-CLI (streaming, HITL, עלויות, שגיאות)
│   ├── state.py        # State + סכמות Pydantic
│   ├── prompts.py      # כל הפרומפטים
│   ├── llm.py          # חיבור ל-OpenRouter, call_json + self-repair, רישום usage
│   ├── pricing.py      # תמחור חי מ-OpenRouter, עלות בפועל ותיאורטית
│   ├── errors.py       # תרגום שגיאות להודעות ברורות
│   ├── ui.py           # תצוגת טרמינל (RTL, טבלאות)
│   └── config.py       # הגדרות ו-.env
├── evals/
│   ├── compare_models.py   # eval השוואת מודלים
│   ├── cost_eval.py        # eval עלויות
│   ├── scope_eval.py       # eval מקצועיות ואי-זליגה
│   ├── judge.py            # נוד LLM-as-judge
│   ├── rubric.md           # rubric לשופט
│   ├── run_all.py
│   ├── data/               # מסמכי בדיקה
│   └── results/            # פלטי CSV
├── tests/              # 15 בדיקות אופליין (מודל מזויף) – כל הגרף, HITL, לולאת תיקון, ה-Evals
├── samples/            # קובץ דוגמה (נארז גם בתוך ה-exe)
├── packaging/          # PyInstaller spec + entry
├── .github/workflows/  # CI · Release (בניית exe) · Evals
├── manifest.json
├── requirements.txt
├── README.md
└── .env.example        # מפתחות (OpenRouter, LangSmith) – ללא ערכים אמיתיים
```

---

## שילוב בחנות Safe-Agents

`manifest.json` בשורש הריפו כולל את כל שדות נספח 1 **ובנוסף** את בלוק `runtime` של
[חוזה Safe-Agents](https://github.com/SafeAI613/Safe-Agents) (`graph_id`, `graph_entry`, `source_url`, `hitl`, `accepts_files` ...),
ונבדק אוטומטית ב-CI מול `manifest.schema.json` של הפלטפורמה.

ה-Release מפרסם גם `quiz-builder-agent.zip` (קובץ קבוע, לא ה-zip האוטומטי של GitHub) וקובץ `sha256` שלו – בדיוק מה שנדרש
לרשומה ב-`registry.json` של [safe-agents-registry](https://github.com/SafeAI613/safe-agents-registry).

---

## בנייה ופרסום

```bash
pip install -r requirements-dev.txt
pytest -q                                          # 15 בדיקות אופליין
pyinstaller packaging/agent.spec --noconfirm       # -> dist/agent.exe
```

**Release אוטומטי:** `git tag v1.0.0 && git push origin v1.0.0` → GitHub Actions בונה את `agent.exe` על Windows,
מריץ בדיקת עשן, אורז את קוד המקור ומפרסם Release עם `agent.exe`, `quiz-builder-agent.zip` ו-sha256.

---

## מיפוי לצ'קליסט הדרישות

| דרישה | איפה |
|---|---|
| משימה ממוקדת (לא צ'אט כללי) | יצירת מבחנים מחומר לימוד בלבד; כל השאר מסורב (`input_guardrail` → `refuse`) |
| Workflow ב-LangGraph | `agent/graph.py` – 12 נודים, 3 Gates מותנים, לולאת תיקון |
| OpenRouter (חינמי / בתשלום) | `agent/llm.py`; `/model`, `/models free` |
| GuardRails, Gates, Evaluator | `input_guardrail` + `refuse_output`; `route_after_*`; `evaluate` |
| HITL `[Y/N]` | `hitl_save` → `interrupt()`; ה-CLI ממשיך עם `Command(resume=...)` |
| הרחבה (RAG) | `agent/tools.py` – chunking + BM25 + עיגון ציטוטים |
| LangSmith | `agent/config.py` (הפעלה אוטומטית), run_name/tags/metadata ב-`cli.py` ו-`evals/` |
| CLI אינטראקטיבי + Streaming | `agent/cli.py` – `[INFO] Entering Node: X` + הודעות התקדמות (`stream_mode=["tasks","custom"]`) |
| עלויות ושימוש בסוף משימה | טבלה לכל נוד בסוף כל משימה, `/cost`, סיכום ביציאה |
| שגיאות ברורות | `agent/errors.py` + `ui.error_panel` + `logs/agent_errors.log` |
| `help` / `?` | ✔ |
| עבודה עם קבצים לפי נתיב | `/file <path>` או נתיב בתוך הבקשה |
| MCP | לא בשימוש באייג'נט זה (ההרחבה שנבחרה: RAG) |
| [בונוס] ייצוא תקציר שיחה | `/summary` |
| Evals ב-CSV נפרדים | `evals/results/*.csv` |
| exe עצמאי + Release | `packaging/agent.spec`, `.github/workflows/release.yml` |
| manifest.json תקין | בשורש; נבדק מול הסכמה ב-CI |
| `.env.example` בלי ערכים | ✔ (`.env` ב-`.gitignore`, ו-CI בודק שאין מפתחות בקוד) |

---

**יוצרת:** Avigail · aviy7679@gmail.com
