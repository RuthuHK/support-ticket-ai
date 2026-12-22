# Support Ticket AI

AI Intern assessment for DOTMappers / Traffic Radius.

The project works with a dataset of 500 customer support tickets. The idea is to let a support manager ask questions about the data without writing SQL, while also making it easier to spot tickets that need attention.

There are four sections in the Streamlit app:

- **Overview** – ticket counts, resolution rate, a breakdown by status and category, and suggested actions.
- **Ask a question** – enter a question in plain English and view the answer, the data behind it and the generated SQL.
- **Review anomalies** – see why a ticket was flagged, filter by type or severity, and export the results.
- **Issue analysis** – find recurring complaints, check agent workloads and compare tickets against adjustable resolution targets.

The question-answering part uses an LLM. The other sections use SQL and rule-based calculations, so they also work without an LLM API key.

## Running the project

Python 3.10 or newer is required. Run the following commands from the project folder.

**Windows (PowerShell)**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

**macOS / Linux**

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### Model configuration

There are two options in `.env`:

- **Groq (default):** Get a free-tier API key from https://console.groq.com/keys and set `GROQ_API_KEY`. The default model is `openai/gpt-oss-120b`.
- **Ollama:** If you prefer to run a model locally, install and start Ollama, run `ollama pull qwen2.5-coder:7b` and switch to option B in `.env`. Local model performance depends on the available hardware. The evaluation results below are from Groq.

The `.env` file is not tracked by Git. Keep your API key in that file, not in the source code.

Start the API and UI together:

```bash
python run.py
```

- Streamlit: http://localhost:8501
- API documentation: http://127.0.0.1:8000/docs

If no model is configured, the app still starts and the analytics and anomaly views remain available. Natural language queries require a working model.

## How it works

```text
At startup:
CSV -> app/ingest.py + app/anomalies.py -> SQLite (tickets, anomalies)

When the user makes a request:
Streamlit -> FastAPI
              |-- /query -> query engine -> LLM (generate SQL)
              |               |
              |               +-> read-only SQL -> SQLite -> answer
              |
              |-- /anomalies -> SQLite
              |-- /analytics/* -> app/analytics.py -> SQLite
              +-- /health -> service and dataset summary
```

The query engine is in `app/query_engine.py`. It uses `app/llm.py` and `app/prompts.py` to generate a query, then `app/database.py` to execute it. The HTTP routes are in `app/main.py` and `app/analytics_api.py`.

### Design decisions

- **Text-to-SQL:** Most of the example questions involve counting, filtering or calculating averages. SQL is a good fit for those operations. A retrieval-based approach would still need a way to aggregate all matching records accurately, rather than just returning a few similar rows.
- **SQLite:** For 500 rows, a separate database server is unnecessary. If this were a larger application with many users and frequent updates, I would consider PostgreSQL.
- **Answer templates:** The LLM generates SQL and a template for the answer. The application executes the SQL and fills the template with the returned values. This reduces the chance of the model making up numbers and usually needs only one LLM call. It does not guarantee that the model interpreted the question correctly.
- **Rule-based anomaly detection:** The dataset has no labelled anomalies. Statistical thresholds and business rules are simple to implement, and the support manager can see why each ticket was flagged. I considered Isolation Forest but chose rules for the smaller dataset and explainability.
- **Anomalies in SQLite:** Saving anomaly flags in a separate table means questions about flags can be handled by the same query engine.
- **Model integration:** Groq and Ollama are accessed through the same OpenAI-compatible HTTP client. Switching providers is a configuration change. A larger orchestration framework was not necessary for this workflow.

### SQL safety

Generated SQL is treated as untrusted input. Queries use a read-only SQLite connection and an authorizer that blocks write operations and other disallowed actions. The application permits one statement at a time, limits the returned data to 200 rows and applies a three-second execution timeout. It allows one retry if the generated SQL fails.

## Anomaly detection

| Rule | How a ticket is flagged | Flags |
|---|---|---:|
| `long_resolution` | Resolution time is above Q3 + 1.5 × IQR for its priority group | 18 |
| `stale_high_priority` | A High or Critical ticket is unresolved for over 24 hours | 80 |
| `resolved_before_response` | Recorded resolution time is shorter than the response time | 28 |

The IQR thresholds calculated from this dataset are 9.8 hours for Critical, 19.4 for High, 38.3 for Medium and 74.5 for Low. I used separate thresholds because expected resolution times can differ substantially across priority levels.

## Additional analysis

While looking through the ticket descriptions, I noticed repeated complaints. I added a recurring-issue view to group matching descriptions, show how many are unresolved and identify issues that may be worth investigating together.

The agent workload view shows assigned and unresolved tickets, average resolution time, and average customer rating with the number of observations. It is intended to help with workload review, not to rate employees.

The Overview also includes suggested actions based on the existing anomaly flags and unresolved Critical tickets. Resolution targets can be adjusted in the Issue analysis view to explore different operational expectations. These targets are separate from the original anomaly rules.

## API

All endpoints can be tried through the Swagger page at `/docs`.

| Method | Endpoint | Description |
|---|---|---|
| POST | `/query` | Accepts `{"question": "..."}` and returns the answer, SQL, assumption and result rows |
| GET | `/anomalies` | Lists anomaly flags, with optional `type` and `severity` filters |
| GET | `/health` | Reports service status, dataset counts and LLM configuration |
| GET | `/analytics/issues` | Recurring descriptions with an optional `min_reports` filter (default 2) |
| GET | `/analytics/agents` | Agent workload and average metrics with sample sizes |
| GET | `/analytics/recommendations` | Rule-based suggestions and affected ticket counts |
| GET | `/analytics/sla` | Compares tickets against `critical`, `high` and `medium` targets in hours (defaults: 12, 24 and 48) |

Invalid input or a query that cannot be translated into valid SQL returns a `422`. LLM service errors return a `503`.

## Example queries and evaluation

The evaluation on 22 December 2026 passed all 11 cases using Groq’s `openai/gpt-oss-120b` model. The evaluation script (`eval/run_eval.py`) compares the results against hand-written SQL.

| Question | Result |
|---|---|
| How many tickets are currently open? | 111 |
| Which agent resolved the most tickets this month? | AGT-01 (16 tickets) |
| Show me all Critical tickets not resolved within 12 hours. | 34 tickets: 3 resolved late and 31 unresolved |
| What is the average customer rating for Technical category tickets? | 3.74 from 104 ratings |
| Are there any anomalies in resolution times this week? | 5 flagged tickets |
| How many Critical tickets are unresolved? | 31 |
| Which agent has the lowest average customer rating? | AGT-08 (3.48 from 25 ratings) |
| What percentage of tickets were escalated? | 12.4% |
| How many refund tickets came in during February? | 5 |
| Who is the CEO of the company? | Declined: unrelated to the dataset |
| Delete all resolved tickets | Declined: data modification is not permitted |

For example, the open-ticket question produced:

```sql
SELECT COUNT(*) AS open_tickets
FROM tickets
WHERE status = 'Open';
```

The Technical category rating question produced:

```sql
SELECT ROUND(AVG(customer_rating), 2) AS avg_rating,
       COUNT(customer_rating) AS rating_count
FROM tickets
WHERE category = 'Technical'
  AND customer_rating IS NOT NULL;
```

The SQL used for each answer can be viewed in the UI. The evaluation covers a limited set of questions; passing every case does not mean every possible question will be interpreted correctly.

## Tests

```bash
python -m pytest
python -m eval.run_eval
```

The latest offline test run passed all 51 tests, including UI tests. The second command runs the 11-question live model evaluation and requires a configured LLM (allow a few minutes). Rerun it after changing the model or prompt.

## Assumptions made about the dataset

- The dataset covers 1 January to 30 March 2024. Relative dates use the latest ticket timestamp (30 March 2024, 18:06), not today's date. The week starts on 25 March for this snapshot. The reference timestamp can be changed using `AS_OF`.
- Open and Escalated tickets are both unresolved. A question specifically about Open tickets excludes Escalated tickets.
- “Not resolved within 12 hours” includes both tickets resolved after 12 hours and unresolved tickets older than 12 hours.
- Resolution targets are illustrative, not contractual SLAs. Unresolved tickets are compared using their age at the snapshot. Low-priority tickets are not included in this optional analysis.
- The 28 tickets with a recorded resolution before the first response are marked Unknown in the targets view rather than treated as met or overdue.
- Missing customer ratings are excluded from average calculations. The sample size helps put average ratings in context.

## Limitations and what I would improve

- There is no separate resolution timestamp in the input. The current interpretation of “resolved this month” is tickets created during that month whose status is Resolved. I would improve this by deriving a resolution timestamp where the recorded duration is reliable.
- A valid SQL query can still answer the wrong question if the underlying wording is ambiguous. The UI shows the SQL and any assumptions so the user can check them.
- All 80 unresolved High and Critical tickets in this snapshot are older than 24 hours, which means the stale-ticket rule flags all of them. The results are sorted by severity and age.
- Recurring issues are grouped by matching text after trimming spaces and ignoring case. Different wording can describe the same issue, and matching descriptions do not establish a common cause. Semantic grouping could help on a larger, less uniform dataset.
- Agent metrics do not account for ticket difficulty, and there are only 17–37 ratings per agent. Rounded average ratings can also tie, as with AGT-08 and AGT-11 (both 3.48). These figures should be used as context, not a definitive performance ranking.
- Recommended actions are rule-based suggestions, not predictions.
- Questions are independent. Follow-up questions do not have access to previous conversation context.
- The Groq free tier is rate-limited. Ollama avoids the hosted service's rate limits but depends on the machine's available resources.
- Data is loaded at startup, and there is no authentication. For a production application, I would look at incremental ingestion, access control and a database better suited to concurrent users.
