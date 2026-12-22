"""Step 5: question -> LLM writes SQL -> SQL runs safely -> answer filled from the result."""
import json
import re
from pathlib import Path

from app.database import QueryError, run_select
from app.llm import LLMError
from app.prompts import build_system_prompt

PLACEHOLDER = re.compile(r"\{(\w+)\}")
NUMBER = re.compile(r"\d+(?:\.\d+)?")
# Recognize direct AVG/COUNT of this column, including a table qualifier.
RATING_COLUMN = r'(?:[\w]+\s*\.\s*)?["`\[]?customer_rating["`\]]?'
RATING_AVERAGE = re.compile(r"\bAVG\s*\(\s*" + RATING_COLUMN + r"\s*\)", re.I)
RATING_COUNT = re.compile(r"\bCOUNT\s*\(\s*" + RATING_COLUMN + r"\s*\)", re.I)


class QueryEngine:
    def __init__(self, llm, db_path: Path, as_of: str):
        self.llm = llm
        self.db_path = db_path
        self.system_prompt = build_system_prompt(as_of)

    def ask(self, question: str) -> dict:
        messages = [{"role": "system", "content": self.system_prompt},
                    {"role": "user", "content": f"Q: {question}"}]
        plan = self._plan(messages)
        if not plan["answerable"]:
            return self._response(question, plan)
        try:
            result = self._run(plan["sql"])
        except QueryError as exc:
            # One repair attempt: show the model its own SQL and the database error.
            messages += [{"role": "assistant", "content": json.dumps(plan)},
                         {"role": "user", "content": f"That SQL failed: {exc}. "
                                                     "Return the corrected JSON object."}]
            plan = self._plan(messages)
            if not plan["answerable"]:
                return self._response(question, plan)
            # Accept valid SQL here even without a count: some questions only compare with an average.
            result = run_select(self.db_path, plan["sql"])
        template = plan["answer"]
        plan["answer"] = render_answer(template, result, f"{question} {plan['sql']}")
        if (RATING_AVERAGE.search(plan["sql"]) and len(result["rows"]) == 1
                and "rating_count" in result["rows"][0]
                and "{rating_count}" not in template):
            plan["answer"] += f" Based on {result['rows'][0]['rating_count']} non-missing ratings."
        return self._response(question, plan, result)

    def _run(self, sql: str) -> dict:
        """Require a sample count for the common direct average-rating query."""
        result = run_select(self.db_path, sql)
        if RATING_AVERAGE.search(sql) and (
            "rating_count" not in result["columns"] or not RATING_COUNT.search(sql)
        ):
            raise QueryError("Average customer rating needs COUNT(customer_rating) AS rating_count "
                             "with the same filters and grouping.")
        return result

    def _plan(self, messages: list[dict]) -> dict:
        """Call the LLM and check the shape of its reply before trusting it."""
        raw = self.llm.complete_json(messages)
        plan = {"answerable": raw.get("answerable") is True,
                "sql": str(raw.get("sql") or "").strip(),
                "answer": str(raw.get("answer") or "").strip(),
                "assumption": str(raw.get("assumption") or "").strip()}
        if plan["answerable"] and not plan["sql"]:
            raise LLMError("The model returned no SQL. Try rephrasing the question.")
        if not plan["answerable"]:
            plan["sql"] = ""
            plan["answer"] = plan["answer"] or "I can't answer that from the ticket data."
        return plan

    @staticmethod
    def _response(question: str, plan: dict, result: dict | None = None) -> dict:
        result = result or {"columns": [], "rows": [], "truncated": False}
        return {"question": question, **plan, **result}


def render_answer(template: str, result: dict, context: str) -> str:
    """Fill placeholders with real values, so every figure comes from the database.

    If the template uses an unknown column, or contains a number that is in neither the
    question nor the SQL (so probably invented), fall back to a plain sentence.
    """
    rows = result["rows"]
    if not rows or all(v is None for v in rows[0].values()):
        return "No matching tickets were found."

    count = f"{len(rows)}+" if result["truncated"] else str(len(rows))
    values = {**rows[0], "row_count": count}
    literal = PLACEHOLDER.sub("", template)
    invented = set(NUMBER.findall(literal)) - set(NUMBER.findall(context))
    unknown = set(PLACEHOLDER.findall(template)) - set(values)
    if not template or invented or unknown:
        if len(rows) == 1:
            return ", ".join(f"{k.replace('_', ' ')}: {_show(v)}" for k, v in rows[0].items())
        return f"Found {count} results. See the table."
    return PLACEHOLDER.sub(lambda m: _show(values[m.group(1)]), template)


def _show(value) -> str:
    if value is None:
        return "n/a"
    return f"{value:.2f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)
