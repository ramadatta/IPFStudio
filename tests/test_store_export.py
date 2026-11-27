import json
from datetime import date

from pipeline import store
from schema.models import SCHEMA_VERSION
from tests.test_verify import draft  # noqa: F401  (fixture)


def test_export_writes_every_status_and_meta(draft, tmp_path):  # noqa: F811
    unverified = draft.model_copy(update={"claim_id": draft.claim_id + "-u"})
    ev = tmp_path / "evidence.jsonl"
    ev.write_text(draft.model_dump_json() + "\n" + unverified.model_dump_json() + "\n")
    meta = store.export(out=tmp_path / "exports", path=ev)
    rows = json.loads((tmp_path / "exports" / "evidence.json").read_text())
    assert len(rows) == 2, "no record is dropped from the export, whatever its status"
    on_disk = json.loads((tmp_path / "exports" / "meta.json").read_text())
    assert on_disk == meta and meta["schema_version"] == SCHEMA_VERSION
    assert meta["n_claims"] == 2 and meta["sources"] == {"pmid:34666752": 2}
    assert meta["generated_on"] == date.today().isoformat()
