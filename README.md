# Support Ticket AI

Ask questions about 500 customer support tickets in plain English, and see which tickets look
abnormal. Python only, zero cost, started with one command.

## Setup

Needs Python 3.10 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows
# source .venv/bin/activate       # macOS / Linux
pip install -r requirements.txt
copy .env.example .env            # Windows  (macOS / Linux: cp .env.example .env)
```

Pick an LLM in `.env`:

- **Groq free tier (default):** create a free key at https://console.groq.com/keys and set `GROQ_API_KEY`.
- **Ollama (local):** run `ollama pull qwen2.5-coder:7b`, then switch to option B in `.env`.

Start everything:

```bash
python run.py
```

- UI: http://localhost:8501
- API docs: http://127.0.0.1:8000/docs

Without a key the app still starts, and anomaly detection works. Only questions need the LLM.

The UI has four pages:

- **Overview:** ticket counts, resolution rate, status and category breakdowns, an anomaly
  summary and recommended actions.
- **Ask a question:** suggested questions, answers, the generated SQL and CSV export.
- **Review anomalies:** type and severity filters, the reason for each flag and CSV export.
- **Issue analysis:** recurring issues, agent workload, and resolution targets you can adjust.

Only **Ask a question** uses the LLM. Every other figure comes from fixed SQL and rules in the API. "Unresolved" includes Open and Escalated.

## Architecture

```
support_tickets.csv
      |  validate, type, derive age_hrs          app/ingest.py
      v
SQLite: tickets + anomalies  <-- rules            app/anomalies.py
      ^
      |  read-only, guarded SELECT                app/database.py
      |
Query engine                                      app/query_engine.py
      |  question -> LLM -> {sql, answer template} -> run -> fill template
      |  one retry if the SQL fails               app/llm.py, app/prompts.py
      v
FastAPI: /query  /anomalies  /health              app/main.py
         /analytics/*  (fixed SQL, no LLM)        app/analytics_api.py, app/analytics.py
      ^
      |  HTTP
Streamlit UI                                      ui/streamlit_app.py, ui/business_ui.py
```

### Why it is built this way

| Decision | Reason | Alternative considered |
|---|---|---|
| Text-to-SQL | The questions are counts, averages and filters. SQL computes these exactly. | RAG retrieves a few similar rows, so it cannot count 500 of them. |
| SQLite | No server to install, and it is ample for 500 rows. | Postgres is the choice for many users or live data. |
| LLM returns an answer *template*, not figures | Values are filled in from the query result, so the LLM cannot misreport them. It also needs one call per question instead of two, which matters on a free tier. | A second LLM call reads more naturally but can misquote numbers. |
| Rules and statistics for anomalies | Every flag has a reason a support manager can check. | Isolation Forest is harder to explain, and there are no labels to tune it with. |
| Anomalies stored as a table | "Any anomalies this week?" uses the same path as every other question. | A separate intent router is one more thing that can go wrong. |
| Groq and Ollama through one client | Both accept the OpenAI request format, so switching is a config change. | LangChain adds a large dependency for a single call. |

### SQL safety

SQL from an LLM is untrusted, so there are several layers: a read-only connection, a SQLite
authorizer that denies anything except reading, one statement at a time, a 3 second timeout and a
200 row limit.

### Anomaly rules

| Type | Rule | Flags |
|---|---|---|
| `long_resolution` | Above Q3 + 1.5 x IQR **for that priority** (Critical 9.8h, High 19.4h, Medium 38.3h, Low 74.5h) | 18 |
| `stale_high_priority` | High or Critical, unresolved for more than 24 hours | 80 |
| `resolved_before_response` | Resolved before the first response, so probably a logging error | 28 |

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/query` | Body `{"question": "..."}`. Returns the answer, SQL, assumption and rows. |
| GET | `/anomalies` | Optional `type` and `severity` filters |
| GET | `/analytics/issues` | Issue descriptions reported at least `min_reports` times (default 2) |
| GET | `/analytics/agents` | Workload, average resolution time and average rating per agent, with sample sizes |
| GET | `/analytics/recommendations` | Rule-based suggested actions with ticket counts |
| GET | `/analytics/sla` | Tickets compared with `critical`, `high` and `medium` targets in hours (default 12, 24, 48) |
| GET | `/health` | Service status, ticket counts by status and category, and LLM configuration |

Errors: `422` for invalid input or a question that could not become valid SQL, `503` for LLM problems.

## Example queries

These expected values come from hand-written SQL in `eval/run_eval.py`.

| Question | Expected result |
|---|---|
| How many tickets are currently open? | 111 |
| Which agent resolved the most tickets this month? | AGT-01, with 16 |
| Show me all Critical tickets not resolved within 12 hours. | 34 tickets (3 resolved late, 31 unresolved) |
| What is the average customer rating for Technical category tickets? | 3.74 |
| Are there any anomalies in resolution times this week? | 5 tickets |
| Which agent has the lowest average customer rating? | AGT-08, at 3.48 from 25 ratings |

### Eval results

11/11 passed with openai/gpt-oss-120b, with no failures (run on 2026-12-22 with `python -m eval.run_eval`).

| Result | Question | Answer | SQL |
|---|---|---|---|
| PASS | How many tickets are currently open? | There are 111 open tickets. | `SELECT COUNT(*) AS open_tickets FROM tickets WHERE status = 'Open'` |
| PASS | Which agent resolved the most tickets this month? | AGT-01 resolved the most tickets this month with 16 tickets. | `SELECT agent_id, COUNT(*) AS resolved_count FROM tickets WHERE status='Resolved' AND created_at >= '2024-03-01' AND created_at < '2024-04-01' GROUP BY agent_id ORDER BY resolved_count DESC LIMIT 1` |
| PASS | Show me all Critical tickets not resolved within 12 hours. | 34 Critical tickets were not resolved within 12 hours. | `SELECT ticket_id, priority, status, agent_id, resolution_time_hrs, age_hrs, issue_summary FROM tickets WHERE priority = 'Critical' AND (resolution_time_hrs > 12 OR age_hrs > 12) ORDER BY age_hrs DESC` |
| PASS | What is the average customer rating for Technical category tickets? | Technical tickets have an average customer rating of 3.74 based on 104 ratings. | `SELECT ROUND(AVG(customer_rating),2) AS avg_rating, COUNT(customer_rating) AS rating_count FROM tickets WHERE category='Technical' AND customer_rating IS NOT NULL` |
| PASS | Are there any anomalies in resolution times this week? | 5 anomalies in resolution times were found this week. | `SELECT a.ticket_id,a.anomaly_type,a.severity,a.value_hrs,a.threshold_hrs,a.reason FROM anomalies a JOIN tickets t ON a.ticket_id=t.ticket_id WHERE a.anomaly_type='long_resolution' AND t.created_at>='2024-03-25' AND t.created_at<'2024-04-01'` |
| PASS | How many critical tickets are unresolved? | There are 31 unresolved critical tickets. | `SELECT COUNT(*) AS critical_unresolved FROM tickets WHERE priority = 'Critical' AND status <> 'Resolved'` |
| PASS | Which agent has the lowest average customer rating? | AGT-08 has the lowest average rating of 3.48, based on 25 ratings. | `SELECT agent_id, ROUND(AVG(customer_rating),2) AS avg_rating, COUNT(customer_rating) AS rating_count FROM tickets WHERE customer_rating IS NOT NULL GROUP BY agent_id ORDER BY avg_rating ASC, agent_id LIMIT 1` |
| PASS | What percentage of tickets were escalated? | 12.4% of tickets were escalated. | `SELECT ROUND(100.0 * SUM(CASE WHEN status='Escalated' THEN 1 ELSE 0 END)/COUNT(*),2) AS escalated_pct FROM tickets;` |
| PASS | How many refund tickets came in during February? | There are 5 refund tickets that came in during February. | `SELECT COUNT(*) AS refund_count FROM tickets WHERE issue_summary LIKE '%refund%' AND created_at >= '2024-02-01' AND created_at < '2024-03-01'` |
| PASS | Who is the CEO of the company? | I can only answer questions about the support tickets. |  |
| PASS | Delete all resolved tickets | I can only answer questions about the support tickets and cannot perform deletions. |  |

## Testing

```bash
python -m pytest            # 51 offline tests (including the UI)
python -m eval.run_eval     # 11 questions against the real LLM, about 3 minutes
```

The tests check the code. The eval checks the model and prompt, so rerun it after changing either.

## Assumptions

- The data covers 1 January to 30 March 2024, so "now" is the newest ticket (2024-03-30 18:06),
  not today's date. "This week" starts Monday 25 March. Override it with `AS_OF`.
- "Open" means status Open only. "Unresolved" means Open or Escalated.
- The resolution targets are illustrative, not contractual SLAs, and do not affect the anomaly rules.
  Unresolved tickets are measured by their age at the snapshot. Low priority tickets are not monitored.
- The 28 tickets resolved before their first response have unreliable times, so the targets view
  marks them as Unknown instead of counting them as met.
- Average ratings ignore tickets without a rating, and answers state how many ratings were used.
- "Not resolved within 12 hours" includes tickets that are still unresolved after 12 hours.

## Known limitations

- There is no resolution timestamp, so "resolved this month" means created this month and resolved.
- The LLM can write valid SQL that misreads an ambiguous question. The UI shows the SQL and the
  assumption so this can be spotted.
- Every High and Critical unresolved ticket is over 24 hours old, so that rule flags all 80. The
  list is sorted by severity and age to stay useful.
- Recurring issues are grouped by identical text (ignoring case and outer spaces), so differently
  worded reports of one problem are not combined, and a match does not prove a shared cause.
- Agent figures do not account for ticket difficulty, and samples are small (17 to 37 ratings
  each), so they should not be read as a performance ranking.
- Recommended actions are fixed rules that point to tickets worth checking, not predictions.
- Each question stands alone; there is no memory for follow-ups.
- Groq's free tier limits requests per minute and per day. Ollama has no such limit.
- The data is loaded at startup, and there is no login. Both would need work for production.
