"""Export the JSON Schemas consumed by the frontend and by external validators.

    uv run python -m schema.export          # write
    uv run python -m schema.export --check  # fail if committed files are stale
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from schema.models import SCHEMA_VERSION, AliasAssertion, ClaimRecord, RegistryEntity

OUT_DIR = Path(__file__).parent
TARGETS = {
    "evidence.schema.json": ClaimRecord,
    "registry_entity.schema.json": RegistryEntity,
    "alias_assertion.schema.json": AliasAssertion,
}


def render(model) -> str:
    schema = model.model_json_schema()
    schema["$id"] = f"ipfstudio/{model.__name__}/{SCHEMA_VERSION}"
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def main(check: bool = False) -> int:
    stale = []
    for name, model in TARGETS.items():
        path = OUT_DIR / name
        text = render(model)
        if check:
            if not path.exists() or path.read_text() != text:
                stale.append(name)
        else:
            path.write_text(text)
    if stale:
        print(f"stale JSON schema(s): {stale}; run `python -m schema.export`", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(check="--check" in sys.argv))
