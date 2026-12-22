"""Step 5: question -> LLM writes SQL -> SQL runs safely -> answer filled from the result."""
import json
import re
from pathlib import Path

from app.database import QueryError, run_select
from app.llm import LLMError
from app.prompts import build_system_prompt

PLACEHOLDER = re.compile(r"\{(\w+)\}")
NUMBER = re.compile(r"\d+(?:\.\d+)?")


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
            result = run_select(self.db_path, plan["sql"])
        except QueryError as exc:
            # One repair attempt: show the model its own SQL and the database error.
            messages += [{"role": "assistant", "content": json.dumps(plan)},
                         {"role": "user", "content": f"That SQL failed: {exc}. "
                                                     "Return the corrected JSON object."}]
            plan = self._plan(messages)
            if not plan["answerable"]:
                return self._response(question, plan)
            result = run_select(self.db_path, plan["sql"])
        plan["answer"] = render_answer(plan["answer"], result, f"{question} {plan['sql']}")
        return self._response(question, plan, result)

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
