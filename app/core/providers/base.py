"""What every AI system adapter shares: the errors a call can end in and the interface of a provider.

Loopsmith's own format for a model call is the OpenAI chat shape, used throughout the agents: a request body
{model, messages, tools, temperature, max_tokens} with messages {role, content, tool_calls, tool_call_id} and tools
{"type": "function", "function": {name, description, parameters}}; a response {"choices": [{"message"}], "usage":
{prompt_tokens, completion_tokens}}. An adapter translates that to and from its system's wire format.
"""
from typing import Protocol


class LLMError(Exception):
    pass


class Unreachable(LLMError):
    """The model server could not be reached (or dropped the connection): the call may go to another one."""


class Stalled(Exception):
    """The server stopped producing output: the call is aborted and may be sent again."""


class Endpoint(Protocol):
    """Where a call goes (a model server, app/core/workers.py)."""
    @property
    def url(self) -> str: ...

    @property
    def key(self) -> str: ...

    @property
    def think(self) -> bool: ...


class Provider(Protocol):
    name: str
    label: str

    def complete(self, body: dict, w: Endpoint, key: str, stall: int, timeout: int, live: int | None) -> dict:
        """One chat completion of `body` on `w` (OpenAI shape in and out). `stall`: seconds without output before
        Stalled (0 = wait for the whole reply); `timeout`: seconds for the whole call; `live`: the Debug page's live
        view of the call (app/core/livecalls.py), fed while the reply streams."""

    def models(self, w: Endpoint, key: str, timeout: float) -> list[str]:
        """The models the server offers."""

    def window(self, w: Endpoint, key: str, model: str, timeout: float) -> int | None:
        """The context window (tokens) the server gives `model`, None when it cannot tell."""

    def slots(self, w: Endpoint, key: str, model: str, timeout: float) -> int | None:
        """How many calls of `model` the server runs at once, None when it cannot tell (the worker's own slots
        count)."""
