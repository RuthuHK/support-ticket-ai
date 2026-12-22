"""Step 4: a small client for any OpenAI-compatible LLM (Groq or Ollama)."""
import json
import time

import httpx

from app.config import Settings

MAX_WAIT_SECONDS = 20


class LLMError(RuntimeError):
    """The LLM is unreachable, misconfigured, or returned unusable output."""


class LLMClient:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        headers = {"Authorization": f"Bearer {settings.api_key}"} if settings.api_key else {}
        # Local models can be slow to load on the first call, hence the long timeout.
        self._http = httpx.Client(base_url=settings.base_url, headers=headers,
                                  timeout=120, transport=transport)

    @property
    def configured(self) -> bool:
        return self.settings.provider != "groq" or bool(self.settings.api_key)

    def complete_json(self, messages: list[dict]) -> dict:
        """Send a chat and return the reply parsed as a JSON object."""
        if not self.configured:
            raise LLMError("GROQ_API_KEY is not set. Add it to the .env file and restart.")
        body = {"model": self.settings.model, "messages": messages, "temperature": 0,
                "max_tokens": 1500, "response_format": {"type": "json_object"}}
        if self.settings.provider == "groq" and "gpt-oss" in self.settings.model:
            body["reasoning_effort"] = "low"  # saves free-tier tokens

        response = self._post(body)
        try:
            data = json.loads(response.json()["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise LLMError("The model did not return valid JSON. Try rephrasing.") from exc
        if not isinstance(data, dict):
            raise LLMError("The model did not return a JSON object. Try rephrasing.")
        return data

    def _post(self, body: dict) -> httpx.Response:
        """POST, retrying once if rate limited."""
        for attempt in range(2):
            try:
                response = self._http.post("/chat/completions", json=body)
            except httpx.HTTPError as exc:
                raise LLMError(f"Cannot reach {self.settings.provider}: {exc}") from exc
            if response.status_code == 429 and attempt == 0:
                wait = _retry_after(response)
                if wait <= MAX_WAIT_SECONDS:
                    time.sleep(wait)
                    continue
            break
        if response.status_code == 429:
            raise LLMError("The LLM rate limit is used up. Wait a while or switch to Ollama.")
        if response.is_error:
            raise LLMError(f"{self.settings.provider} returned {response.status_code}: "
                           f"{response.text[:200]}")
        return response


def _retry_after(response: httpx.Response) -> float:
    try:
        return float(response.headers.get("retry-after", 5))
    except ValueError:
        return 5.0
