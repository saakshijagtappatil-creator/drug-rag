"""Talks to a model that runs in Ollama on this computer."""

from typing import Any, Protocol

import httpx

# Room for the instructions, six long passages and the answer. Ollama cuts a longer prompt
# without saying so, which could remove a warning.
CONTEXT_TOKENS = 16_384


class ModelError(Exception):
    """The model could not answer. The message is safe to show.

    about_answer is true when only this answer failed, and false when Ollama itself has a problem.
    """

    def __init__(self, message: str, *, about_answer: bool = False) -> None:
        super().__init__(message)
        self.about_answer = about_answer


class ChatModel(Protocol):
    @property
    def name(self) -> str: ...

    def ask(self, system: str, user: str, schema: dict[str, Any]) -> str:
        """The reply, as JSON that should fit the schema."""
        ...


class Ollama:
    def __init__(
        self, name: str, url: str, *, max_tokens: int = 2048, client: httpx.Client | None = None
    ) -> None:
        self.name = name
        self._max_tokens = max_tokens
        # The first question also loads the model, which can take a minute or more.
        self._client = client or httpx.Client(base_url=url, timeout=httpx.Timeout(600, connect=5))

    def ask(self, system: str, user: str, schema: dict[str, Any]) -> str:
        reply = self._post(
            "/api/chat",
            {
                "model": self.name,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "format": schema,
                "stream": False,
                "think": False,
                "options": {
                    "temperature": 0,
                    "seed": 0,
                    "num_ctx": CONTEXT_TOKENS,
                    "num_predict": self._max_tokens,
                },
            },
        )
        if reply.get("done_reason") == "length":
            raise ModelError(f"{self.name} ran out of room before it finished.", about_answer=True)
        if reply.get("prompt_eval_count", 0) + self._max_tokens > CONTEXT_TOKENS:
            raise ModelError(
                f"The question and passages are too long for {self.name}.", about_answer=True
            )
        return str(reply["message"]["content"])

    def load(self) -> None:
        # The same size as in ask, or Ollama loads the model a second time.
        self._post(
            "/api/generate",
            {"model": self.name, "stream": False, "options": {"num_ctx": CONTEXT_TOKENS}},
        )

    def unload(self) -> None:
        """Frees the memory, so another model fits."""
        self._post("/api/generate", {"model": self.name, "stream": False, "keep_alive": 0})

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._client.post(path, json=body)
        except httpx.ConnectError as error:
            raise ModelError("Ollama is not running. Open the Ollama app and try again.") from error
        except httpx.HTTPError as error:
            raise ModelError(f"{self.name} did not reply ({type(error).__name__}).") from error
        if response.status_code == httpx.codes.NOT_FOUND:
            raise ModelError(f"{self.name} is not downloaded. Run: ollama pull {self.name}")
        if response.is_error:
            raise ModelError(f"Ollama returned error {response.status_code} for {self.name}.")
        result: dict[str, Any] = response.json()
        return result
