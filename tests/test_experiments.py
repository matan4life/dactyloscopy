"""Declarations, cells and the description of a record.

What could be wrong: a cell lost or doubled in the expansion, an unknown
key accepted, a record of the first composition described apart from a
record of the second, or a record matched to a cell whose content it does
not carry. Each declaration and record below is written by the test. The
digests of the synthetic records are sha256 of stated text. Two tests read
the declarations and the manifests in the tree.
"""
import hashlib
import os

import pytest

from implementation.library import experiments as x

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DECL = """id = "EXP-900"
question = "A synthetic declaration."
procedure = "matching"
declared = 2026-11-10
declared_after_runs = false

[fixed]
protocol = "organisers-lists"
matcher = "bozorth3"
metrics = ["eer@1", "auc@1"]

[vary]
dataset = ["fvc2002/DB1_A", "fvc2002/DB1_B"]
extractor = ["mindtct", "iso-extract"]
"""
NAME = "EXP-900-synthetic.toml"


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- cells
def test_a_declaration_expands_into_every_combination_in_order():
    decl = x.parse(DECL.encode(), NAME)
    cells = x.expand(decl)
    assert [(c["dataset"], c["extractor"]) for c in cells] == [
        ("fvc2002/DB1_A", "mindtct"), ("fvc2002/DB1_A", "iso-extract"),
        ("fvc2002/DB1_B", "mindtct"), ("fvc2002/DB1_B", "iso-extract")]
    assert all(set(c) == set(x.VOCABULARY) for c in cells)
    assert [x.cell_id(decl, c) for c in cells] == [
        "dataset=fvc2002_DB1_A,extractor=mindtct",
        "dataset=fvc2002_DB1_A,extractor=iso-extract",
        "dataset=fvc2002_DB1_B,extractor=mindtct",
        "dataset=fvc2002_DB1_B,extractor=iso-extract"]


def test_the_fixed_metrics_list_is_a_copy_in_each_cell():
    decl = x.parse(DECL.encode(), NAME)
    cells = x.expand(decl)
    cells[0]["metrics"].append("changed")
    assert cells[1]["metrics"] == ["eer@1", "auc@1"]
    assert decl["fixed"]["metrics"] == ["eer@1", "auc@1"]


def test_the_parsed_declaration_carries_its_path_digest_and_date():
    decl = x.parse(DECL.encode(), NAME)
    assert decl["path"] == "experiments/" + NAME
    assert decl["sha256"] == hashlib.sha256(DECL.encode()).hexdigest()
    assert decl["declared"] == "2026-11-10"


# ----------------------------------------------------------- refusals
@pytest.mark.parametrize("text, word", [
    (DECL.replace("declared_after_runs = false\n",
                  'declared_after_runs = false\nseed = "synthetic"\n'), "seed"),
    (DECL.replace("[fixed]\n", '[fixed]\nsensor = "synthetic"\n'), "sensor"),
    (DECL + 'impostors = ["synthetic"]\n', "impostors"),
])
def test_an_unknown_key_is_refused(text, word):
    # at the top, under [fixed], and under [vary], the table open at the end
    with pytest.raises(ValueError, match="unknown key %s" % word):
        x.parse(text.encode(), NAME)


@pytest.mark.parametrize("old, new, words", [
    ('matcher = "bozorth3"\n', "", "does not give matcher"),
    ('matcher = "bozorth3"\n', 'matcher = "bozorth3"\nextractor = "mindtct"\n',
     "both fixed and varied"),
    ('extractor = ["mindtct", "iso-extract"]\n',
     'extractor = ["mindtct", "mindtct"]\n', "names a value twice"),
    ('procedure = "matching"', 'procedure = "warping"', "unknown procedure"),
    ('id = "EXP-900"', 'id = "EXP-9"', "EXP-nnn"),
    ('declared = 2026-11-10', 'declared = "2026-11-10"', "must be a date"),
])
def test_a_defective_declaration_is_refused(old, new, words):
    with pytest.raises(ValueError, match=words):
        x.parse(DECL.replace(old, new).encode(), NAME)


def test_metrics_cannot_vary():
    text = DECL.replace('metrics = ["eer@1", "auc@1"]\n', "") + \
        'metrics = ["eer@1", "auc@1"]\n'
    with pytest.raises(ValueError, match="metrics cannot vary"):
        x.parse(text.encode(), NAME)


def test_the_file_name_must_begin_with_the_id():
    with pytest.raises(ValueError, match="file name"):
        x.parse(DECL.encode(), "EXP-901-synthetic.toml")


# ------------------------------------------------- record compositions
def _tools():
    return {
        "bozorth3": {"binary": "/usr/local/bin/bozorth3", "flags": [],
                     "sha256_manifest": _sha("synthetic bozorth3"),
                     "sha256_measured": _sha("synthetic bozorth3")},
        "mindtct": {"binary": "/usr/local/bin/mindtct", "flags": [],
                    "sha256_manifest": _sha("synthetic mindtct"),
                    "sha256_measured": _sha("synthetic mindtct")},
    }


def _first_composition():
    """A record of the shape the two mindtct records of 2026-09-22 have:
    no extractor, matcher or conversion field."""
    return {
        "dataset": {"id": "fvc2002/DB1_B",
                    "set": {"sha256": _sha("synthetic checksum list")}},
        "protocol": {"genuine": {"sha256": _sha("synthetic genuine list")},
                     "impostor": {"sha256": _sha("synthetic impostor list")}},
        "tools": _tools(),
        "metrics": {"eer@1": {"version": 1, "definition": "synthetic eer"},
                    "auc@1": {"version": 1, "definition": "synthetic auc"}},
    }


def test_both_record_compositions_give_one_description():
    first = _first_composition()
    second = dict(first, extractor="mindtct", matcher="bozorth3",
                  conversion=None)
    a, b = x.describe(first), x.describe(second)
    assert a["composition"] == "from tools"
    assert b["composition"] == "named"
    assert a["names"] == b["names"] == {
        "dataset": "fvc2002/DB1_B", "extractor": "mindtct",
        "matcher": "bozorth3", "metrics": ["auc@1", "eer@1"]}
    assert a["content"] == b["content"]
    assert a["content"]["extractor"] == {
        "binary_sha256": _sha("synthetic mindtct"), "flags": []}


def test_a_record_whose_tools_give_no_single_extractor_is_refused():
    rec = _first_composition()
    rec["tools"]["iso-extract"] = dict(rec["tools"]["mindtct"])
    with pytest.raises(ValueError, match="one extractor and one matcher"):
        x.describe(rec)


def test_a_record_that_names_only_its_extractor_is_refused():
    rec = dict(_first_composition(), extractor="mindtct")
    with pytest.raises(ValueError, match="not the other"):
        x.describe(rec)


def test_the_conversion_belongs_to_the_extractor():
    rec = dict(_first_composition(), extractor="mindtct", matcher="bozorth3",
               conversion={"turn_deg": 180})
    assert x.describe(rec)["content"]["extractor"]["conversion"] == {
        "turn_deg": 180}


# ----------------------------------- matching by content, on the manifests
def _record_of(resolved, extractor):
    """A synthetic record that carries the content of a resolved cell."""
    tool = {k: v for k, v in resolved["extractor"].items()
            if k != "conversion"}
    tools = {
        "bozorth3": {"flags": resolved["matcher"]["flags"],
                     "sha256_measured": resolved["matcher"]["binary_sha256"]},
        extractor: {"flags": tool["flags"],
                    "sha256_measured": tool["binary_sha256"]},
    }
    if "library_sha256" in tool:
        tools[extractor]["library_sha256_measured"] = tool["library_sha256"]
    return {
        "dataset": {"id": "fvc2002/DB1_B", "set": {
            "sha256": resolved["dataset"]["checksum_list_sha256"]}},
        "protocol": {
            "genuine": {"sha256": resolved["protocol"]["genuine_sha256"]},
            "impostor": {"sha256": resolved["protocol"]["impostor_sha256"]}},
        "tools": tools, "extractor": extractor, "matcher": "bozorth3",
        "conversion": resolved["extractor"].get("conversion"),
        "metrics": {},
    }


def test_a_record_matches_the_cell_whose_content_it_carries():
    decl = x.find(REPO, "EXP-002")
    mindtct, iso = x.expand(decl)
    r_mindtct = x.resolve(REPO, mindtct)
    r_iso = x.resolve(REPO, iso)
    rec = _record_of(r_mindtct, "mindtct")
    # the metric content comes from the registration in MAN-metrics.v1
    from implementation.library import matching
    defs = matching.metric_definitions(REPO)["metrics"]
    rec["metrics"] = {m: {"version": defs[m]["version"],
                          "definition": defs[m]["definition"]}
                      for m in defs}
    described = x.describe(rec)
    assert x.matches(described, r_mindtct)
    assert not x.matches(described, r_iso)
    rec["tools"]["bozorth3"]["sha256_measured"] = _sha("another bozorth3")
    assert not x.matches(x.describe(rec), r_mindtct)


def test_the_declarations_in_the_tree_load_and_resolve():
    decls = x.load_all(REPO)
    assert [d["id"] for d in decls] == ["EXP-001", "EXP-002"]
    for decl in decls:
        cells = x.expand(decl)
        assert [x.cell_id(decl, c) for c in cells] == [
            "extractor=mindtct", "extractor=iso-extract"]
        resolved = [x.resolve(REPO, c) for c in cells]
        # the family digest covers the fixed keys, so both cells share it
        assert len({x.family(decl, r) for r in resolved}) == 1
        assert resolved[0]["extractor"] != resolved[1]["extractor"]
        assert "conversion" in resolved[1]["extractor"]
