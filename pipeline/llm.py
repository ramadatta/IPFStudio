"""LLM layer: providers behind an interface, plus a JSON layer that assumes weak
structured output.

    Provider        chat(model, messages) -> text      (OpenAI-compatible, or Anthropic)
    JsonLLM         complete_json(...)      -> validated dict + counters
                    JSON-only output contract, tolerant parsing, bounded retries,
                    a disk response cache (resume after a throttle), rate-limit backoff

Extraction and verification depend only on the `LLM` protocol (complete_json), so
switching backend means editing config/models.json, not the code.

Every parse failure is counted (`parse_failures`: not JSON; `schema_failures`: JSON
of the wrong shape; `refusal_texts`: prose refusals). A model that fails to parse is
reported separately from a model that extracts wrongly.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Protocol

import jsonschema

ROOT = Path(__file__).resolve().parent.parent
LLM_CACHE = ROOT / "data" / "llm_cache"

PROVIDERS = {
    # base_url and key env var as supplied by the user; model ids come from GET /v1/models
    "blablador": {"kind": "openai", "base_url": "https://api.blablador.fz-juelich.de/v1",
                  "key_env": "BLABLADOR_API_KEY"},
    "anthropic": {"kind": "anthropic", "base_url": None, "key_env": "ANTHROPIC_API_KEY"},
}


# --------------------------------------------------------------------------- #
# Errors and data
# --------------------------------------------------------------------------- #
class LLMError(RuntimeError):
    pass


class LLMRefusal(LLMError):
    pass


class RateLimited(LLMError):
    def __init__(self, msg: str, retry_after: float | None = None):
        super().__init__(msg)
        self.retry_after = retry_after


class TransientError(LLMError):
    pass


class ParseFailure(LLMError):
    """Raised after the bounded retries are exhausted. Carries the counters and raw texts."""

    def __init__(self, msg: str, stats: "CallStats", raw_texts: list[str]):
        super().__init__(msg)
        self.stats = stats
        self.raw_texts = raw_texts


@dataclass(frozen=True)
class ModelSpec:
    role: str           # extract | verify | audit
    provider: str
    id: str
    family: str
    extra_body_json: str = "{}"   # per-model request options from config (e.g. thinking off)

    def ref(self) -> dict:
        return {"provider": self.provider, "id": self.id, "family": self.family}

    @property
    def extra_body(self) -> dict:
        return json.loads(self.extra_body_json)


@dataclass
class ChatResponse:
    text: str
    finish_reason: str | None
    served_model: str | None
    usage: dict | None = None
    reasoning_chars: int = 0


@dataclass
class CallStats:
    attempts: int = 0
    parse_failures: int = 0      # output was not parseable JSON
    schema_failures: int = 0     # JSON, but did not match the output contract
    refusal_texts: int = 0       # prose that reads as a refusal
    cache_hits: int = 0
    rate_limit_waits: int = 0
    waited_seconds: float = 0.0
    reasoning_chars: int = 0     # hidden reasoning the model emitted (not used as output)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class LLMResult:
    data: dict
    served_model: str
    request_id: str | None = None
    raw_text: str = ""
    stats: CallStats = field(default_factory=CallStats)
    input_tokens: int | None = None
    output_tokens: int | None = None


class LLM(Protocol):
    def complete_json(self, *, model: ModelSpec, system: str, user: str, schema: dict,
                      max_tokens: int = 8000, cached_context: str | None = None) -> LLMResult: ...


class Provider(Protocol):
    name: str
    base_url: str | None

    def list_models(self) -> list[dict]: ...

    def chat(self, *, model: str, messages: list[dict], max_tokens: int, json_mode: bool = False,
             extra_body: dict | None = None) -> ChatResponse: ...


# --------------------------------------------------------------------------- #
# Providers
# --------------------------------------------------------------------------- #
class OpenAICompatProvider:
    def __init__(self, name: str, base_url: str, key_env: str, client=None, timeout: float = 120):
        import openai

        self._openai = openai
        self.name, self.base_url = name, base_url
        if client is None:
            key = os.environ.get(key_env)
            if not key:
                raise LLMError(f"{key_env} is not set (provider {name!r})")
            client = openai.OpenAI(base_url=base_url, api_key=key, timeout=timeout, max_retries=0)
        self.client = client

    def list_models(self) -> list[dict]:
        try:
            return [m.model_dump() for m in self.client.models.list()]
        except self._openai.APIError as e:
            raise LLMError(f"GET /models failed on {self.name}: {e}") from e

    def chat(self, *, model: str, messages: list[dict], max_tokens: int, json_mode: bool = False,
             extra_body: dict | None = None) -> ChatResponse:
        """Streams, so a slow-but-alive generation is not killed by a read timeout. A total
        wall-clock budget (IPF_CALL_BUDGET_S, default 600) ends runaway generations; that is
        a hard LLMError, never retried identically (the same request would run away again)."""
        o = self._openai
        budget = float(os.environ.get("IPF_CALL_BUDGET_S", 600))
        kw = {"response_format": {"type": "json_object"}} if json_mode else {}
        if extra_body:
            kw["extra_body"] = extra_body
        t0 = time.monotonic()
        text, reasoning, finish, served, usage = [], 0, None, None, None
        try:
            stream = self.client.chat.completions.create(model=model, messages=messages, max_tokens=max_tokens,
                                                         temperature=0, stream=True,
                                                         stream_options={"include_usage": True}, **kw)
            for ev in stream:
                served = getattr(ev, "model", None) or served
                if getattr(ev, "usage", None):
                    usage = ev.usage.model_dump()
                if ev.choices:
                    ch = ev.choices[0]
                    d = ch.delta
                    r = getattr(d, "reasoning_content", None) or getattr(d, "reasoning", None)
                    if r:
                        reasoning += len(r)
                    if d.content:
                        text.append(d.content)
                    finish = ch.finish_reason or finish
                if time.monotonic() - t0 > budget:
                    stream.close()
                    raise LLMError(f"generation exceeded {budget:.0f}s budget ({reasoning} reasoning chars, "
                                   f"{sum(map(len, text))} output chars); not retried")
        except o.RateLimitError as e:
            ra = e.response.headers.get("retry-after") if getattr(e, "response", None) is not None else None
            raise RateLimited(f"429 from {self.name}", float(ra) if ra and ra.replace(".", "", 1).isdigit() else None) from e
        except (o.APITimeoutError, o.APIConnectionError, o.InternalServerError) as e:
            raise TransientError(f"{type(e).__name__}: {e}") from e
        except o.APIStatusError as e:
            if e.status_code in (502, 503, 504):
                raise TransientError(f"HTTP {e.status_code}") from e
            raise LLMError(f"HTTP {e.status_code} from {self.name}: {e.message}") from e
        return ChatResponse(text="".join(text), finish_reason=finish, served_model=served, usage=usage,
                            reasoning_chars=reasoning)


class AnthropicProvider:
    """Kept so the backend stays a config choice. Not exercised in the current setup."""

    def __init__(self, name: str = "anthropic", client=None):
        import anthropic

        self._anthropic = anthropic
        self.name, self.base_url = name, None
        self.client = client or anthropic.Anthropic()

    def list_models(self) -> list[dict]:
        return [m.model_dump() for m in self.client.models.list()]

    def chat(self, *, model: str, messages: list[dict], max_tokens: int, json_mode: bool = False,
             extra_body: dict | None = None) -> ChatResponse:
        a = self._anthropic
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        rest = [m for m in messages if m["role"] != "system"]
        try:
            r = self.client.messages.create(model=model, max_tokens=max_tokens, system=system, messages=rest)
        except a.RateLimitError as e:
            raise RateLimited("429 from anthropic") from e
        except (a.APIConnectionError, a.InternalServerError) as e:
            raise TransientError(str(e)) from e
        except a.APIStatusError as e:
            raise LLMError(f"HTTP {e.status_code}: {e.message}") from e
        if r.stop_reason == "refusal":
            return ChatResponse(text="", finish_reason="content_filter", served_model=r.model)
        text = "".join(b.text for b in r.content if b.type == "text")
        return ChatResponse(text=text, finish_reason=r.stop_reason, served_model=r.model)


def make_provider(name: str) -> Provider:
    cfg = PROVIDERS.get(name)
    if not cfg:
        raise LLMError(f"unknown provider {name!r}; known: {sorted(PROVIDERS)}")
    base_url = os.environ.get("IPF_LLM_BASE_URL", cfg["base_url"])
    if cfg["kind"] == "openai":
        return OpenAICompatProvider(name, base_url, cfg["key_env"])
    return AnthropicProvider(name)


# --------------------------------------------------------------------------- #
# Tolerant JSON parsing
# --------------------------------------------------------------------------- #
_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE = re.compile(r"```(?:json|JSON)?\s*(.*?)```", re.S)
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")
_REFUSAL = re.compile(r"\b(I can(?:not|'t)|I am unable|I'm unable|I won't|cannot (?:help|assist|comply))\b", re.I)


def _balanced_object(s: str) -> str | None:
    start = s.find("{")
    if start < 0:
        return None
    depth, in_str, esc = 0, False, False
    for i in range(start, len(s)):
        c = s[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[start:i + 1]
    return None


def parse_json_tolerant(text: str) -> dict:
    """Strip reasoning tags and code fences, take the first balanced object, and recover
    from trailing commas. Raises ValueError when nothing parseable remains."""
    s = _THINK.sub("", text or "").strip()
    fenced = _FENCE.findall(s)
    candidates = [f.strip() for f in fenced] + [s]
    for cand in candidates:
        obj = _balanced_object(cand)
        if obj is None:
            continue
        for attempt in (obj, _TRAILING_COMMA.sub(r"\1", obj)):
            try:
                v = json.loads(attempt)
            except json.JSONDecodeError:
                continue
            if isinstance(v, dict):
                return v
    raise ValueError("no parseable JSON object in model output")


def looks_like_refusal(text: str) -> bool:
    return bool(_REFUSAL.search(_THINK.sub("", text or "")[:400]))


# --------------------------------------------------------------------------- #
# Disk cache: makes every stage resumable after a throttle or crash
# --------------------------------------------------------------------------- #
class ResponseCache:
    def __init__(self, root: Path | None = None, enabled: bool = True):
        self.root = root or LLM_CACHE
        self.enabled = enabled

    @staticmethod
    def key(provider: str, base_url: str | None, model: str, messages: list[dict], max_tokens: int,
            json_mode: bool, extra_body: dict | None = None) -> str:
        blob = json.dumps({"p": provider, "u": base_url, "m": model, "msgs": messages, "mt": max_tokens,
                           "j": json_mode, "t": 0, "x": extra_body or {}}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode()).hexdigest()

    def _path(self, k: str) -> Path:
        return self.root / k[:2] / f"{k}.json"

    def get(self, k: str) -> ChatResponse | None:
        p = self._path(k)
        if self.enabled and p.exists():
            d = json.loads(p.read_text())
            return ChatResponse(**d["response"])
        return None

    def put(self, k: str, resp: ChatResponse, meta: dict) -> None:
        if not self.enabled:
            return
        p = self._path(k)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"meta": meta, "response": asdict(resp)}, ensure_ascii=False, indent=1))
        tmp.replace(p)  # atomic: a crash never leaves a half-written cache entry


# --------------------------------------------------------------------------- #
# JSON layer
# --------------------------------------------------------------------------- #
CONTRACT = """
OUTPUT CONTRACT (strict):
- Reply with exactly ONE JSON object and nothing else: no prose, no markdown, no code fences.
- It must validate against this JSON Schema. Use null where a value is unknown; never invent one.
{schema}
"""


class JsonLLM:
    def __init__(self, provider: Provider, cache: ResponseCache | None = None,
                 sleeper: Callable[[float], None] = time.sleep, max_parse_retries: int = 2,
                 max_backoff_attempts: int = 8, min_throttle_wait: float = 60.0,
                 max_wait: float = 900.0, json_mode: bool | None = None, log: Callable[[str], None] = print):
        self.provider = provider
        self.cache = cache or ResponseCache()
        self.sleep = sleeper
        self.max_parse_retries = max_parse_retries
        self.max_backoff_attempts = max_backoff_attempts
        self.min_throttle_wait = min_throttle_wait
        self.max_wait = max_wait
        self.json_mode = (os.environ.get("IPF_JSON_MODE") == "1") if json_mode is None else json_mode
        self.log = log

    def _call(self, model: str, messages: list[dict], max_tokens: int, stats: CallStats,
              extra_body: dict | None = None) -> ChatResponse:
        k = ResponseCache.key(self.provider.name, self.provider.base_url, model, messages, max_tokens, self.json_mode,
                              extra_body)
        if (hit := self.cache.get(k)) is not None:
            stats.cache_hits += 1
            return hit
        for attempt in range(self.max_backoff_attempts):
            try:
                resp = self.provider.chat(model=model, messages=messages, max_tokens=max_tokens,
                                          json_mode=self.json_mode, extra_body=extra_body)
                break
            except RateLimited as e:
                wait = min(self.max_wait, max(e.retry_after or 0, self.min_throttle_wait * 2 ** attempt))
                stats.rate_limit_waits += 1
            except TransientError as e:
                wait = min(self.max_wait, 5 * 2 ** attempt)
            stats.waited_seconds += wait
            self.log(f"  backoff {wait:.0f}s (attempt {attempt + 1}/{self.max_backoff_attempts})")
            self.sleep(wait)
        else:
            raise LLMError(f"gave up after {self.max_backoff_attempts} throttled/transient attempts")
        self.cache.put(k, resp, {"provider": self.provider.name, "model": model, "extra_body": extra_body or {},
                                 "created": time.strftime("%Y-%m-%dT%H:%M:%S")})
        return resp

    def complete_json(self, *, model: ModelSpec, system: str, user: str, schema: dict,
                      max_tokens: int = 8000, cached_context: str | None = None) -> LLMResult:
        sys_text = system + CONTRACT.format(schema=json.dumps(schema, ensure_ascii=False))
        if cached_context:
            sys_text += "\n\n" + cached_context
        messages = [{"role": "system", "content": sys_text}, {"role": "user", "content": user}]
        stats, raws = CallStats(), []
        validator = jsonschema.Draft202012Validator(schema)
        for _ in range(self.max_parse_retries + 1):
            stats.attempts += 1
            resp = self._call(model.id, messages, max_tokens, stats, model.extra_body)
            stats.reasoning_chars += resp.reasoning_chars
            raws.append(resp.text)
            if resp.finish_reason == "content_filter":
                raise LLMRefusal(f"content filter (finish_reason=content_filter) on {model.id}")
            try:
                data = parse_json_tolerant(resp.text)
            except ValueError as e:
                if looks_like_refusal(resp.text):
                    stats.refusal_texts += 1
                stats.parse_failures += 1
                problem = f"Your reply was not a JSON object ({e})."
            else:
                errors = sorted(validator.iter_errors(data), key=lambda er: list(er.path))
                if not errors:
                    u = resp.usage or {}
                    return LLMResult(data=data, served_model=resp.served_model or model.id, raw_text=resp.text,
                                     stats=stats, input_tokens=u.get("prompt_tokens"),
                                     output_tokens=u.get("completion_tokens"))
                stats.schema_failures += 1
                first = errors[0]
                problem = (f"Your JSON did not match the contract at {'/'.join(map(str, first.path)) or '<root>'}: "
                           f"{first.message[:300]}")
            if resp.finish_reason == "length":
                problem += " Your reply was cut off by the length limit: be more concise."
            messages = messages + [
                {"role": "assistant", "content": resp.text[:8000]},
                {"role": "user", "content": problem + " Reply again with ONLY the corrected JSON object."},
            ]
        if stats.refusal_texts and stats.refusal_texts == stats.attempts:
            raise LLMRefusal(f"model {model.id} replied with refusal text on every attempt")
        raise ParseFailure(f"no valid JSON from {model.id} after {stats.attempts} attempts", stats, raws)


# --------------------------------------------------------------------------- #
# Run-level parse metrics
# --------------------------------------------------------------------------- #
def summarise_calls(calls: list[dict]) -> dict:
    """First-class parse metrics: a model that cannot produce valid JSON is not the same
    as a model that extracts wrongly."""
    n = len(calls)
    st = [c.get("stats") or {} for c in calls]
    with_fail = sum(1 for s in st if s.get("parse_failures", 0) + s.get("schema_failures", 0) > 0)
    final_fail = sum(1 for c in calls if c.get("error_kind") == "parse_failure")
    return {
        "calls": n,
        "calls_with_any_parse_or_schema_failure": with_fail,
        "calls_failed_after_retries": final_fail,
        "parse_failures": sum(s.get("parse_failures", 0) for s in st),
        "schema_failures": sum(s.get("schema_failures", 0) for s in st),
        "refusals": sum(1 for c in calls if c.get("error_kind") == "refusal"),
        "refusal_texts": sum(s.get("refusal_texts", 0) for s in st),
        "other_errors": sum(1 for c in calls if c.get("error_kind") == "llm_error"),
        "attempts": sum(s.get("attempts", 0) for s in st),
        "cache_hits": sum(s.get("cache_hits", 0) for s in st),
        "rate_limit_waits": sum(s.get("rate_limit_waits", 0) for s in st),
        "waited_seconds": round(sum(s.get("waited_seconds", 0) for s in st), 1),
        "parse_failure_rate": round(with_fail / n, 4) if n else None,
        "final_parse_failure_rate": round(final_fail / n, 4) if n else None,
    }



# --------------------------------------------------------------------------- #
# Hand-written strict schema helpers
# --------------------------------------------------------------------------- #
def obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props,
            "required": list(props) if required is None else required, "additionalProperties": False}


def nullable(schema: dict) -> dict:
    return {"anyOf": [schema, {"type": "null"}]}


STR = {"type": "string"}
INT = {"type": "integer"}
BOOL = {"type": "boolean"}


def enum(values) -> dict:
    return {"type": "string", "enum": list(values)}


def arr(items: dict) -> dict:
    return {"type": "array", "items": items}
