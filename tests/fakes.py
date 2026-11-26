import re

from pipeline.llm import CallStats, LLMResult, ModelSpec

EXT = ModelSpec(role="extract", provider="fake", id="fam-a-extractor", family="fam-a")
VER = ModelSpec(role="verify", provider="fake", id="fam-b-verifier", family="fam-b")
AUD = ModelSpec(role="audit", provider="fake", id="fam-c-auditor", family="fam-c")


def empty_for(schema: dict) -> dict:
    out = {}
    for k, v in schema.get("properties", {}).items():
        out[k] = [] if v.get("type") == "array" else None
    return out


class FakeLLM:
    """complete_json-level fake. `responses` is consumed in order; once exhausted the last one
    repeats (the verifier may try several windows). Every prompt is recorded."""

    def __init__(self, responses, served_model=None):
        self.responses = list(responses)
        self.prompts = []
        self.served_model = served_model

    def _next(self):
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        return r

    def complete_json(self, *, model, system, user, schema, max_tokens=8000, cached_context=None):
        self.prompts.append({"model": model, "system": system, "user": user, "cached_context": cached_context})
        r = self._next()
        if isinstance(r, Exception):
            raise r
        data = r(user) if callable(r) else r
        return LLMResult(data=data, served_model=self.served_model or model.id, raw_text=str(data), stats=CallStats(attempts=1))


class RoutedFakeLLM:
    """Routes by the section id in the prompt (`<section id="results/1" ...>`), or
    "funding_coi" for the provenance call. Unrouted sections get an empty, valid reply."""

    def __init__(self, routes: dict, served_model=None):
        self.routes = routes
        self.prompts = []
        self.served_model = served_model

    def complete_json(self, *, model, system, user, schema, max_tokens=8000, cached_context=None):
        m = re.search(r'<section (?:id="([^"]+)" )?kind="([^"]+)"', user)
        key = (m.group(1) or m.group(2)) if m else None
        self.prompts.append({"key": key, "system": system, "user": user})
        r = self.routes.get(key, empty_for(schema))
        if isinstance(r, Exception):
            raise r
        return LLMResult(data=r, served_model=self.served_model or model.id, raw_text=str(r), stats=CallStats(attempts=1))
