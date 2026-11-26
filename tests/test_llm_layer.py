import pytest

from pipeline import llm as L
from pipeline import model_config as MC

SCHEMA = L.obj({"verdict": L.enum(["yes", "no"]), "n": L.nullable(L.INT)})
SPEC = L.ModelSpec(role="extract", provider="fake", id="fam-a-big", family="fam-a")


class FakeProvider:
    name, base_url = "fake", "https://fake.invalid/v1"

    def __init__(self, script, models=("fam-a-big", "fam-b-small", "fam-c-mid")):
        self.script = list(script)
        self.calls = []
        self._models = models

    def list_models(self):
        return [{"id": m, "owned_by": "x"} for m in self._models]

    def chat(self, *, model, messages, max_tokens, json_mode=False, extra_body=None):
        self.extra_bodies = getattr(self, "extra_bodies", []) + [extra_body]
        self.calls.append(messages)
        r = self.script.pop(0)
        if isinstance(r, Exception):
            raise r
        if isinstance(r, L.ChatResponse):
            return r
        return L.ChatResponse(text=r, finish_reason="stop", served_model=model)


def make(script, tmp_path, **kw):
    p = FakeProvider(script)
    waits = []
    j = L.JsonLLM(p, cache=L.ResponseCache(tmp_path / "cache"), sleeper=waits.append, log=lambda *_: None, **kw)
    return j, p, waits


# ---- tolerant parser ---------------------------------------------------------------
@pytest.mark.parametrize("text", [
    '{"verdict": "yes", "n": 3}',
    '```json\n{"verdict": "yes", "n": 3}\n```',
    'Sure! Here is the JSON:\n{"verdict": "yes", "n": 3}\nHope that helps.',
    '<think>let me reason {not json}</think>{"verdict": "yes", "n": 3}',
    '{"verdict": "yes", "n": 3,}',
    '{"verdict": "yes", "items": [1, 2,], "n": 3}',
])
def test_tolerant_parser_recovers(text):
    assert L.parse_json_tolerant(text)["verdict"] == "yes"


def test_tolerant_parser_handles_braces_in_strings():
    assert L.parse_json_tolerant('{"q": "a } tricky { quote", "verdict": "no"}')["q"] == "a } tricky { quote"


@pytest.mark.parametrize("text", ["", "no json here", "{broken", "[1, 2, 3]"])
def test_tolerant_parser_fails_cleanly(text):
    with pytest.raises(ValueError):
        L.parse_json_tolerant(text)


# ---- retries and counting ------------------------------------------------------------
def test_parse_then_schema_failure_then_success_is_counted(tmp_path):
    j, p, _ = make(["not json at all", '{"verdict": "maybe", "n": null}', '{"verdict": "no", "n": null}'], tmp_path)
    r = j.complete_json(model=SPEC, system="s", user="u", schema=SCHEMA)
    assert r.data["verdict"] == "no"
    assert (r.stats.attempts, r.stats.parse_failures, r.stats.schema_failures) == (3, 1, 1)
    # the correction turn tells the model what was wrong
    assert "contract" in p.calls[2][-1]["content"]


def test_bounded_retries_raise_parse_failure_with_stats(tmp_path):
    j, _, _ = make(["nope", "still nope", "nope again"], tmp_path, max_parse_retries=2)
    with pytest.raises(L.ParseFailure) as ei:
        j.complete_json(model=SPEC, system="s", user="u", schema=SCHEMA)
    assert ei.value.stats.parse_failures == 3 and len(ei.value.raw_texts) == 3


def test_refusal_text_and_content_filter(tmp_path):
    j, _, _ = make(["I can't help with that."] * 3, tmp_path)
    with pytest.raises(L.LLMRefusal):
        j.complete_json(model=SPEC, system="s", user="u", schema=SCHEMA)
    j2, _, _ = make([L.ChatResponse(text="", finish_reason="content_filter", served_model="x")], tmp_path / "b")
    with pytest.raises(L.LLMRefusal, match="content filter"):
        j2.complete_json(model=SPEC, system="s", user="u", schema=SCHEMA)


def test_contract_and_schema_in_system_prompt(tmp_path):
    j, p, _ = make(['{"verdict": "yes", "n": 1}'], tmp_path)
    j.complete_json(model=SPEC, system="INSTR", user="u", schema=SCHEMA, cached_context="<document>D</document>")
    sys_msg = p.calls[0][0]["content"]
    assert sys_msg.startswith("INSTR") and "OUTPUT CONTRACT" in sys_msg and '"verdict"' in sys_msg
    assert sys_msg.endswith("<document>D</document>")


# ---- backoff and cache (resumability) ------------------------------------------------------------
def test_rate_limit_backoff_respects_60s_floor_and_retry_after(tmp_path):
    j, _, waits = make([L.RateLimited("429"), L.RateLimited("429", retry_after=300),
                        L.TransientError("503"), '{"verdict": "yes", "n": 1}'], tmp_path)
    r = j.complete_json(model=SPEC, system="s", user="u", schema=SCHEMA)
    assert waits == [60, 300, 20]
    assert r.stats.rate_limit_waits == 2 and r.stats.waited_seconds == 380


def test_gives_up_after_max_backoff(tmp_path):
    j, _, _ = make([L.RateLimited("429")] * 3, tmp_path, max_backoff_attempts=3)
    with pytest.raises(L.LLMError, match="gave up"):
        j.complete_json(model=SPEC, system="s", user="u", schema=SCHEMA)


def test_cache_makes_rerun_free(tmp_path):
    j, p, _ = make(["garbage", '{"verdict": "yes", "n": 1}'], tmp_path)
    j.complete_json(model=SPEC, system="s", user="u", schema=SCHEMA)
    j2, p2, _ = make([], tmp_path)  # empty script: any real call would fail
    r = j2.complete_json(model=SPEC, system="s", user="u", schema=SCHEMA)
    assert r.data["verdict"] == "yes" and r.stats.cache_hits == 2 and p2.calls == []


# ---- model config and catalog ---------------------------------------------------------------------
def cfg(**over):
    c = {"provider": "fake", "extract": {"id": "fam-a-big", "family": "fam-a"},
         "verify": {"id": "fam-b-small", "family": "fam-b"}, "audit": {"id": "fam-c-mid", "family": "fam-c"}}
    c.update(over)
    return c


def test_startup_checks_catalog_and_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(MC, "RUNS", tmp_path)
    monkeypatch.setattr(MC, "ROOT", tmp_path)
    _, specs, info = MC.startup(MC.ROLES, provider=FakeProvider([]), cfg=cfg(), log=lambda *_: None)
    assert specs["verify"].id == "fam-b-small" and info["n_models"] == 3
    assert list(tmp_path.glob("catalog-fake-*.json"))


def test_missing_model_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.setattr(MC, "RUNS", tmp_path)
    monkeypatch.setattr(MC, "ROOT", tmp_path)
    with pytest.raises(L.LLMError, match="not in the fake catalog"):
        MC.startup(MC.ROLES, provider=FakeProvider([]), cfg=cfg(verify={"id": "gone-model", "family": "fam-b"}),
                   log=lambda *_: None)


@pytest.mark.parametrize("bad,match", [
    ({"verify": {"id": "fam-b-small", "family": "FAM-A"}}, "both family"),
    ({"verify": {"id": "fam-a-big", "family": "fam-b"}}, "same model"),
    ({"extract": {"id": "Llama-3.3-70B", "family": "x1"}, "verify": {"id": "llama-3.1-8b", "family": "x2"}}, "suggests|both look like"),
    ({"extract": {"id": "Qwen2.5-72B", "family": "llama"}}, "suggests"),
    ({"audit": {"id": "", "family": "fam-c"}}, "needs both"),
])
def test_family_rules(bad, match):
    with pytest.raises(L.LLMError, match=match):
        MC.check_families(MC.specs_from_config(cfg(**bad)))


def test_detected_families_no_substring_false_positive():
    assert MC.detected_families("dolphin-7b") == set()
    assert MC.detected_families("Mixtral-8x7B") == {"mistral"}


def test_extra_body_passed_and_part_of_cache_key(tmp_path):
    spec = L.ModelSpec(role="extract", provider="fake", id="fam-a-big", family="fam-a",
                       extra_body_json='{"chat_template_kwargs": {"thinking": false}}')
    j, p, _ = make(['{"verdict": "yes", "n": 1}', '{"verdict": "no", "n": 1}'], tmp_path)
    assert j.complete_json(model=spec, system="s", user="u", schema=SCHEMA).data["verdict"] == "yes"
    assert p.extra_bodies == [{"chat_template_kwargs": {"thinking": False}}]
    # same prompt without the option is a different request, not a cache hit
    assert j.complete_json(model=SPEC, system="s", user="u", schema=SCHEMA).data["verdict"] == "no"


def test_config_extra_body_parsed_and_validated():
    c = cfg(extract={"id": "fam-a-big", "family": "fam-a", "extra_body": {"chat_template_kwargs": {"thinking": False}}})
    assert MC.specs_from_config(c)["extract"].extra_body == {"chat_template_kwargs": {"thinking": False}}
    with pytest.raises(L.LLMError, match="extra_body"):
        MC.specs_from_config(cfg(extract={"id": "fam-a-big", "family": "fam-a", "extra_body": "nope"}))
