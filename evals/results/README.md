# תוצאות ה-Evals

הקבצים כאן נוצרים אוטומטית:

| קובץ | נוצר ע"י | תוכן |
|---|---|---|
| `compare_models.csv` | `python -m evals.compare_models` | שורה לכל משימה × מודל: זמן, טוקנים, עלות, ציוני השופט (6 קריטריונים), `grounded_ratio` |
| `compare_models_summary.csv` | אותו סקריפט | ממוצע לכל מודל |
| `cost_eval.csv` | `python -m evals.cost_eval` | עלות לכל שלב (נוד), `TOTAL` לכל משימה, `GRAND_TOTAL` לכל מודל; עלות בפועל + תיאורטית |
| `scope_eval.csv` | `python -m evals.scope_eval` | שורה לכל שאלה מחוץ לתחום / ביקורת + שורת `SUMMARY` עם `refusal_rate` |

להרצת הכול: `python -m evals.run_all` (או ב-GitHub: Actions → Evals → Run workflow).
