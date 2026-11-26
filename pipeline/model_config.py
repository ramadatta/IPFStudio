"""Model configuration, checked against the provider's live catalog.

No model id lives in code. config/models.json names the provider and, per role
(extract / verify / audit), an exact model id and the family it belongs to:

    {"provider": "blablador",
     "extract": {"id": "<id from GET /v1/models>", "family": "<family>"},
     "verify":  {"id": "...", "family": "..."},
     "audit":   {"id": "...", "family": "..."}}

At the start of every stage: GET /v1/models, log the list to data/runs/, and fail
loudly if a configured id is missing. Families must all differ. The declared family
is also cross-checked against family names that appear in the id strings, so two
roles whose ids both say e.g. "llama" are refused even if declared differently.

    uv run python -m pipeline.model_config list     # print + log the live catalog
    uv run python -m pipeline.model_config check    # validate config/models.json
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from pipeline.llm import LLMError, ModelSpec, Provider, make_provider

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "models.json"
RUNS = ROOT / "data" / "runs"
ROLES = ("extract", "verify", "audit")

# Family-name tokens used ONLY to cross-check declared families against id strings.
# Not a list of model ids. Fine-tunes inherit the family of their base model, which
# id strings often hide, so this check can miss sharing; it can't create a false pass.
FAMILY_TOKENS = {
    "llama": "llama", "mistral": "mistral", "mixtral": "mistral", "ministral": "mistral",
    "qwen": "qwen", "qwq": "qwen", "gemma": "gemma", "deepseek": "deepseek", "phi": "phi",
    "falcon": "falcon", "olmo": "olmo", "command": "cohere", "aya": "cohere", "granite": "granite",
    "gpt-oss": "gpt-oss", "nemotron": "nemotron", "glm": "glm", "teuken": "teuken", "internlm": "internlm",
    "yi-": "yi", "smollm": "smollm", "kimi": "kimi", "minimax": "minimax",
}


def detected_families(model_id: str) -> set[str]:
    s = model_id.lower()
    return {fam for tok, fam in FAMILY_TOKENS.items() if re.search(rf"(?<![a-z]){re.escape(tok)}", s)}


def load_config(path: Path | None = None) -> dict:
    path = path or CONFIG
    if not path.exists():
        raise LLMError(f"{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path} not found. "
                       "Run `python -m pipeline.model_config list`, then fill in ids and families.")
    return json.loads(path.read_text())


def specs_from_config(cfg: dict, roles: tuple[str, ...] = ROLES) -> dict[str, ModelSpec]:
    provider = cfg.get("provider")
    if not provider:
        raise LLMError("config/models.json: 'provider' is required")
    out = {}
    for role in roles:
        r = cfg.get(role) or {}
        if not r.get("id") or not r.get("family"):
            raise LLMError(f"config/models.json: role {role!r} needs both 'id' and 'family'")
        extra = r.get("extra_body") or {}
        if not isinstance(extra, dict):
            raise LLMError(f"config/models.json: {role}.extra_body must be an object")
        out[role] = ModelSpec(role=role, provider=provider, id=r["id"], family=r["family"].strip().lower(),
                              extra_body_json=json.dumps(extra, sort_keys=True))
    return out


def check_families(specs: dict[str, ModelSpec]) -> list[str]:
    """Raise on any family conflict between roles; return warnings."""
    warnings = []
    items = list(specs.values())
    for i, a in enumerate(items):
        da = detected_families(a.id)
        if da and a.family not in da:
            raise LLMError(f"{a.role}: declared family {a.family!r} but id {a.id!r} suggests {sorted(da)}")
        if not da:
            warnings.append(f"{a.role}: family of {a.id!r} cannot be cross-checked from its id; "
                            f"relying on declared {a.family!r}")
        if "alias" in a.id.lower():
            warnings.append(f"{a.role}: {a.id!r} looks like an alias; the model behind it may change between runs")
        for b in items[i + 1:]:
            if a.id == b.id:
                raise LLMError(f"{a.role} and {b.role} use the same model {a.id!r}")
            if a.family == b.family:
                raise LLMError(f"{a.role} and {b.role} are both family {a.family!r}; families must differ")
            shared = da & detected_families(b.id)
            if shared:
                raise LLMError(f"{a.role} ({a.id}) and {b.role} ({b.id}) both look like {sorted(shared)}")
    return warnings


def log_catalog(provider: Provider, models: list[dict]) -> Path:
    RUNS.mkdir(parents=True, exist_ok=True)
    p = RUNS / f"catalog-{provider.name}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.json"
    p.write_text(json.dumps({"provider": provider.name, "base_url": provider.base_url,
                             "ids": sorted(m.get("id") for m in models), "models": models}, indent=1) + "\n")
    return p


def check_catalog(provider: Provider, specs: dict[str, ModelSpec], log=print) -> dict:
    models = provider.list_models()
    ids = sorted(m.get("id") for m in models if m.get("id"))
    path = log_catalog(provider, models)
    log(f"catalog: {len(ids)} models on {provider.name} (logged to {path.relative_to(ROOT)})")
    for i in ids:
        log(f"  - {i}")
    missing = {r: s.id for r, s in specs.items() if s.id not in ids}
    if missing:
        raise LLMError(f"configured model(s) not in the {provider.name} catalog: {missing}. Available: {ids}")
    return {"catalog_log": str(path.relative_to(ROOT)), "n_models": len(ids)}


def startup(roles: tuple[str, ...], provider: Provider | None = None, cfg: dict | None = None,
            log=print) -> tuple[Provider, dict[str, ModelSpec], dict]:
    """Load config, check families and the live catalog. Call at the start of every stage."""
    cfg = cfg or load_config()
    specs = specs_from_config(cfg, roles)
    for w in check_families(specs):
        log(f"WARNING: {w}")
    provider = provider or make_provider(cfg["provider"])
    info = check_catalog(provider, specs, log)
    return provider, specs, info


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    cmd = argv[0] if argv else "check"
    try:
        if cmd == "list":
            cfg = load_config() if CONFIG.exists() else {"provider": "blablador"}
            provider = make_provider(cfg["provider"])
            models = provider.list_models()
            path = log_catalog(provider, models)
            for m in sorted(models, key=lambda m: m.get("id", "")):
                fams = sorted(detected_families(m.get("id", "")))
                print(f"{m.get('id')}\t{m.get('owned_by', '')}\tfamily-hint={','.join(fams) or '?'}")
            print(f"\nlogged to {path.relative_to(ROOT)}")
            if not CONFIG.exists():
                CONFIG.parent.mkdir(parents=True, exist_ok=True)
                CONFIG.write_text(json.dumps({"provider": cfg["provider"], **{r: {"id": "", "family": ""} for r in ROLES}},
                                             indent=2) + "\n")
                print(f"wrote template {CONFIG.relative_to(ROOT)}: fill in ids (from the list above) and families")
        else:
            _, specs, _ = startup(ROLES)
            for s in specs.values():
                print(f"{s.role:8} {s.id}  [family: {s.family}]" + (f"  options: {s.extra_body}" if s.extra_body else ""))
            print("OK")
    except LLMError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
