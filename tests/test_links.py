from pipeline import links


def card(id, name, **kw):
    return {"id": id, "name": name, "markers": [], "atlas_labels": [], **kw}


def pages():
    return {
        "healthy-lung": {"sections": [{"id": "epi", "title": "Epithelial", "items": [
            card("at2", "Alveolar type 2 (AT2) cell"),
            card("basal", "Basal cell", markers=["KRT5"])]}]},
        "ipf-cell-states": {"sections": [{"id": "epi", "title": "Epithelial states", "items": [
            card("abc", "Aberrant basaloid cells (KRT5−/KRT17+ epithelial cells)",
                 atlas_labels=[{"pmid": "1", "label": "aberrant basaloid cells"}, {"pmid": "2", "label": "AT2 cells"}]),
        ]}]},
        "pathways": {"sections": [{"id": "tgfb", "title": "TGF-β", "items": [
            card("tgfb-epi", "Effects on epithelial cells", summary="TGF-β acts on AT2 cells and aberrant basaloid cells.",
                 key_genes=["SMAD3"])]}]},
        "drugs": {"sections": [{"id": "approved", "title": "Approved", "items": [
            card("pirf", "Pirfenidone", drug_class="antifibrotic", summary="Reported to suppress TGF-β1 expression.")]}]},
        "mechanisms": {"sections": [{"id": "x", "title": "X", "items": [
            card("m1", "Something", summary="Pirfenidone did little; notching up fibroblasts (lower-case word)."),
        ]}]},
    }


def labels(p, page, item):
    it = next(i for s in p[page]["sections"] for i in s["items"] if i["id"] == item)
    return {(l["kind"], l["id"]) for l in it["links"]}, it


def test_links_cells_drugs_pathways_with_backlinks():
    p = pages()
    links.add_links(p)
    out, _ = labels(p, "pathways", "tgfb-epi")
    assert ("cell", "at2") in out and ("cell", "abc") in out
    out, _ = labels(p, "drugs", "pirf")
    assert out == {("pathway", "tgfb")}
    out, _ = labels(p, "mechanisms", "m1")
    assert out == {("drug", "pirf")}  # lower-case 'notching' is not the Notch pathway
    _, abc = labels(p, "ipf-cell-states", "abc")
    assert [b["id"] for b in abc["mentioned_on"]] == ["tgfb-epi"]


def test_generic_names_go_to_the_healthy_card_not_the_disease_card():
    p = pages()
    p["mechanisms"]["sections"][0]["items"][0]["summary"] = "AT2 cells are injured."
    links.add_links(p)
    out, _ = labels(p, "mechanisms", "m1")
    assert ("cell", "at2") in out and ("cell", "abc") not in out


def test_no_same_page_links_and_gene_index_roles():
    p = pages()
    links.add_links(p)
    _, abc = labels(p, "ipf-cell-states", "abc")
    assert all(l["page"] != "ipf-cell-states" for l in abc["links"])
    g = links.gene_index(p)
    assert g["SMAD3"][0]["role"] == "key gene" and g["KRT5"][0]["role"] == "marker"
