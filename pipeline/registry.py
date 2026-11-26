"""Entity normalisation against data/entities.jsonl.

Claims keep the source's own wording in Entity.source_label and point at a
canonical id. Drugs, protein complexes and cell states resolve through registry
labels and aliases. Genes resolve deterministically to a species-scoped id, so
human and mouse genes never share an id (Rule 7). Anything that does not
resolve gets an `unresolved:` id, which stays visible rather than being guessed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from schema.models import Entity, RegistryEntity

ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = ROOT / "data" / "entities.jsonl"

_GREEK = {"α": "a", "β": "b", "γ": "g", "δ": "d", "κ": "k"}


def norm_label(s: str) -> str:
    s = s.strip().lower()
    for g, r in _GREEK.items():
        s = s.replace(g, r)
    s = re.sub(r"\balpha[- ]?", "a", s)
    s = re.sub(r"\bbeta[- ]?", "b", s)
    s = re.sub(r"\bintegrins?\b", "", s)
    s = re.sub(r"\bcells?\b", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "x"


class Registry:
    def __init__(self, entities: list[RegistryEntity]):
        self.entities = {e.id: e for e in entities}
        self._index: dict[tuple[str, str], str] = {}
        for e in entities:
            for name in [e.label, *(a.alias for a in e.aliases)]:
                key = (e.type, norm_label(name))
                if key in self._index and self._index[key] != e.id:
                    raise ValueError(f"ambiguous registry name {name!r}: {self._index[key]} vs {e.id}")
                self._index[key] = e.id

    @classmethod
    def load(cls, path: Path = REGISTRY_PATH) -> "Registry":
        if not path.exists():
            return cls([])
        rows = [RegistryEntity.model_validate_json(l) for l in path.read_text().splitlines() if l.strip()]
        return cls(rows)

    def resolve(self, type_: str, source_label: str, species: str) -> Entity:
        label = source_label.strip()
        if type_ == "gene":
            sp = "human" if species in ("human", "in_vitro_human") else species
            return Entity(type="gene", id=f"gene:{sp}:{label}", label=label, source_label=label)
        hit = self._index.get((type_, norm_label(label)))
        if hit:
            e = self.entities[hit]
            return Entity(type=type_, id=e.id, label=e.label, source_label=label)
        return Entity(type=type_, id=f"unresolved:{type_}:{slug(label)}", label=label, source_label=label)

    def provisional_aliases_used(self, entity: Entity) -> list[str]:
        """Aliases that resolved this entity but are still provisional: show these in the UI."""
        e = self.entities.get(entity.id)
        if not e or not entity.source_label:
            return []
        n = norm_label(entity.source_label)
        return [a.alias for a in e.aliases if a.provisional and norm_label(a.alias) == n]
