"""Thin LLM layer. Extraction and verification depend on the `LLM` protocol, never
on the SDK directly, so tests run offline with a fake and the run manifests can
record which model actually answered.

Models are configured by environment variables and MUST differ:
    IPF_EXTRACT_MODEL  (default claude-opus-5-5)
    IPF_VERIFY_MODEL   (default claude-sonnet-5-5)

Server-side refusal fallbacks are deliberately NOT enabled. A fallback silently
swaps the serving model, which could make the verifier and the extractor the
same model and break the separation the pipeline exists to guarantee. A
refusal is surfaced as LLMRefusal, and the claim stays `unverified` with that
reason.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Protocol

DEFAULT_EXTRACT_MODEL = "claude-opus-5-5"
DEFAULT_VERIFY_MODEL = "claude-sonnet-5-5"


class LLMError(RuntimeError):
    pass


class LLMRefusal(LLMError):
    pass


@dataclass
class LLMResult:
    data: dict
    served_model: str
    request_id: str | None
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLM(Protocol):
    def complete_json(self, *, model: str, system: str, user: str, schema: dict,
                      max_tokens: int = 32000, cached_context: str | None = None) -> LLMResult: ...


def extract_model() -> str:
    return os.environ.get("IPF_EXTRACT_MODEL", DEFAULT_EXTRACT_MODEL)


def verify_model() -> str:
    return os.environ.get("IPF_VERIFY_MODEL", DEFAULT_VERIFY_MODEL)


def assert_models_differ(extract: str, verify: str) -> None:
    if extract == verify:
        raise LLMError(
            f"extraction and verification models are both {extract!r}; they must differ "
            "(same-model agreement inflates precision)"
        )


class AnthropicLLM:
    def __init__(self, client=None, effort: str = "high"):
        import anthropic

        self._anthropic = anthropic
        self.client = client or anthropic.Anthropic()
        self.effort = effort

    def complete_json(self, *, model: str, system: str, user: str, schema: dict,
                      max_tokens: int = 32000, cached_context: str | None = None) -> LLMResult:
        """`cached_context` (e.g. the source document) goes after the instructions in the
        system prompt behind a cache breakpoint, so repeated calls on one source reuse it."""
        a = self._anthropic
        system_blocks = [{"type": "text", "text": system}]
        if cached_context:
            system_blocks.append(
                {"type": "text", "text": cached_context, "cache_control": {"type": "ephemeral"}}
            )
        try:
            with self.client.messages.stream(
                model=model,
                max_tokens=max_tokens,
                system=system_blocks,
                thinking={"type": "adaptive"},
                output_config={
                    "effort": self.effort,
                    "format": {"type": "json_schema", "schema": schema},
                },
                messages=[{"role": "user", "content": user}],
            ) as stream:
                msg = stream.get_final_message()
        except a.RateLimitError as e:
            raise LLMError(f"rate limited: {e}") from e
        except a.APIStatusError as e:
            raise LLMError(f"API error {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            raise LLMError(f"connection error: {e}") from e

        if msg.stop_reason == "refusal":
            cat = getattr(getattr(msg, "stop_details", None), "category", None)
            raise LLMRefusal(f"model refused (category={cat})")
        if msg.stop_reason == "max_tokens":
            raise LLMError("hit max_tokens; output truncated")
        text = next((b.text for b in msg.content if b.type == "text"), None)
        if text is None:
            raise LLMError("no text block in response")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise LLMError(f"invalid JSON from model: {e}") from e
        usage = getattr(msg, "usage", None)
        return LLMResult(
            data=data,
            served_model=msg.model,
            request_id=getattr(msg, "_request_id", None),
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
        )


# --------------------------------------------------------------------------- #
# Helpers for writing strict JSON schemas by hand
# --------------------------------------------------------------------------- #
def obj(props: dict, required: list[str] | None = None) -> dict:
    return {
        "type": "object",
        "properties": props,
        "required": list(props) if required is None else required,
        "additionalProperties": False,
    }


def nullable(schema: dict) -> dict:
    return {"anyOf": [schema, {"type": "null"}]}


STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}


def enum(values) -> dict:
    return {"type": "string", "enum": list(values)}


def arr(items: dict) -> dict:
    return {"type": "array", "items": items}
