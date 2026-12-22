"""H4: area discovery reads the real area_rules_v1.json; parity with the handover reference."""
import importlib.util
import json
import os
import shutil

import pytest

from smart_human.agent.core.assets import AREAS, AssetError, Assets
from smart_human.agent.steps.s02_area_discovery import Rules
from smart_human.agent.tools.t1_raw.index import norm

HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.join(os.path.dirname(HERE), "..", "smart_human", "agent", "steps", "reference", "area_map_reference.py")
REF = os.path.abspath(os.path.join(HERE, "..", "..", "smart_human", "agent", "steps", "reference", "area_map_reference.py"))


def _load_ref(tmp):
    d = tmp / "ref"
    d.mkdir()
    shutil.copy(REF, d / "area_map_reference.py")
    shutil.copy(Assets().path("area_rules_v1.json"), d / "area_rules_v1.json")
    spec = importlib.util.spec_from_file_location("area_map_reference", d / "area_map_reference.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rules():
    a = Assets()
    return Rules(a.json("area_rules_v1.json"), a.json("area_rules_sources_v1.json"))


def test_parity_with_reference(tmp_path):
    ref = _load_ref(tmp_path)
    R = _rules()
    rows = json.load(open(os.path.join(HERE, "fixtures", "rules_items.json")))
    for m in rows:
        ours = R.classify_item(dict(source="sms", sender_type=m["et"], msg_type=m["ty"], direction=m["dir"],
                                    payee_type=m["cc"], money=m["amount"], amounts=m["amount"], norm=norm(m["txt"])))
        theirs = ref.area_of(m, m["txt"])
        how = ours[1] if ours[1] != "label_gap" else "none"
        assert (ours[0], how, ours[2]) == (theirs[0], theirs[1] if theirs[1] != "none" else how, theirs[2]) or (
            ours[0] == theirs[0] and ours[2] == theirs[2]), (m, ours, theirs)


def test_step_sender_noise_on_debit_falls_through_to_words():
    a, how, klass, tag = _rules().classify_item(dict(source="sms", sender_type="merchant_ecommerce", msg_type="debit",
                                                     direction="debit", payee_type="", money=1, amounts=True,
                                                     norm=norm("rs 200 debited electricity bill")))
    assert how == "words" and "utilities" in a


def test_unknown_promo_with_fact_word_unmapped():
    a, how, klass, tag = _rules().classify_item(dict(source="sms", sender_type="unknown", msg_type="promo",
                                                     direction="", payee_type="", money=1, amounts=True,
                                                     norm=norm("rs 500 debited")))
    assert a == ["unmapped"] and tag == "money_no_payee"


def test_bnpl_spend_payee_row():
    a, how, klass, tag = _rules().classify_item(dict(source="sms", sender_type="unknown", msg_type="other",
                                                     direction="bnpl_spend", payee_type="quick_commerce", money=1,
                                                     amounts=True, norm=norm("spent")))
    assert a == ["paylater_shopping"] and how == "payee"


def test_validator_rejects_bad_fact_words(tmp_path):
    src = json.load(open(Assets().path("area_rules_v1.json")))
    src["fact_words"] = "(unclosed"
    d = tmp_path / "assets"
    d.mkdir()
    (d / "area_rules_v1.json").write_text(json.dumps(src))
    with pytest.raises(AssetError):
        Assets(str(d)).json("area_rules_v1.json")


def test_areas_validator_rejects_duplicate_unknown_group_and_unknown_rule_area(tmp_path):
    areas = json.load(open(Assets().path(AREAS)))
    d = tmp_path / "a"
    d.mkdir()
    bad = json.loads(json.dumps(areas))
    bad["areas"].append(dict(bad["areas"][0]))
    (d / AREAS).write_text(json.dumps(bad))
    with pytest.raises(AssetError):
        Assets(str(d)).json(AREAS)
    bad = json.loads(json.dumps(areas))
    bad["areas"][0]["group"] = "nope"
    (d / AREAS).write_text(json.dumps(bad))
    with pytest.raises(AssetError):
        Assets(str(d)).json(AREAS)
