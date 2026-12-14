"""What the exploiter attacks, with which methods, and the lanes that show how far it is."""
import pytest

from app.project import attack_plan, exploits

FINDING = {"title": "IDOR", "severity": "high", "script": "x", "method": "access"}


def test_without_a_choice_every_method_attacks_the_projects_app():
    p = {"plan": {"setup_command": "install", "run": {"start": "serve"}, "contract": "c"}}
    plan = attack_plan.of(p)
    assert plan == {"methods": list(attack_plan.METHODS), "target": {}}
    assert attack_plan.commands(p, {}) == {"setup": "install", "start": "serve", "ready": ""}
    assert attack_plan.contract(p, {}) == "c"


def test_a_choice_is_checked_and_starts_the_searches_over():
    p = {"attacks": {"main": {"hunts": 2}}}
    for methods, target in ((["magic"], {}), ([], {}), (["access"], {"name": "admin"})):
        with pytest.raises(ValueError):
            attack_plan.change(p, methods, target)
    assert "attack_plan" not in p
    before = attack_plan.stamp(p, "code")
    attack_plan.change(p, ["leaks", "access"], {"start": " admin "})
    assert attack_plan.of(p)["methods"] == ["access", "leaks"] and attack_plan.of(p)["target"]["start"] == "admin"
    assert p["attacks"]["main"]["hunts"] == 0 and attack_plan.stamp(p, "code") != before
    assert attack_plan.stamp(p, "") == ""


def test_the_lanes_follow_the_attack_and_the_fixes():
    p = {}
    attack_plan.change(p, ["access", "logic"], {})
    attack_plan.begin(p, "F1")
    attack_plan.move(p, "F1", "access", attack_plan.HUNT)
    lanes = attack_plan.progress(p)[0]
    assert [x["stage"] for x in lanes["lanes"]] == ["hunt", "waiting"] and lanes["done"] == 0
    exploits.add(p, FINDING, "F1", "medium")
    attack_plan.move(p, "F1", "access", "exploited", "ids")
    attack_plan.settle(p, "F1", "incomplete")
    exploits.record(p, "F1", "exploited")
    lanes = attack_plan.progress(p)[0]
    assert [x["stage"] for x in lanes["lanes"]] == ["exploited", "incomplete"] and lanes["done"] == 2
    assert lanes["lanes"][0]["exploits"][0]["id"] == "X-1"
    exploits.replayed(p, "X-1", False)
    assert attack_plan.progress(p)[0]["lanes"][0]["stage"] == "fixed"
