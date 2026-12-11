import threading
import time

import pytest

from app.core import store
from app.workspace import leases, sandbox, shell


@pytest.fixture(autouse=True)
def fresh():
    leases._boxes.clear()
    yield
    leases._boxes.clear()


def holders(pid, name):
    return [h["label"] for r in leases.snapshot(pid) if r["name"] == name for h in r["holders"]]


def wait_until(cond, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_an_agent_requests_the_sandbox_with_its_first_command_and_keeps_it_until_its_run_ends():
    with leases.acting_as("p1", "builder"):
        assert leases.snapshot("p1") == []  # reading only: nothing leased
        with leases.use("sbx-a", "p1", "F1", "dev", "pytest -q\nmore"):
            leases.record_exit("sbx-a", 1)
        assert holders("p1", "sbx-a") == ["builder"] and leases.in_use() == 1
        row = leases.snapshot("p1")[0]
        assert row["box"] == "F1" and row["history"][0] == {**row["history"][0], "by": "builder", "cmd": "pytest -q",
                                                              "exit": 1}
    assert holders("p1", "sbx-a") == [] and leases.in_use() == 0
    assert leases.snapshot("p1")[0]["history"]  # the latest commands stay for the page


def test_the_page_shows_the_real_command_not_its_setup_lines():
    with leases.use("sbx-a", "p1", "", "dev", 'export PATH="$PATH":/x\ncd app\npytest -q'):
        pass
    assert leases.snapshot("p1")[0]["history"][0]["cmd"] == "pytest -q"


def test_a_command_outside_an_agent_run_holds_the_sandbox_for_that_command_only():
    with leases.use("sbx-gate", "p1", "", "prod", "./smoke.sh"):
        assert holders("p1", "sbx-gate") == ["run gate"]
    assert holders("p1", "sbx-gate") == []
    with leases.use("sbx-main", "p1", "", "dev", "make"):
        assert holders("p1", "sbx-main") == ["loop"]


def test_a_run_inside_a_run_of_the_same_project_keeps_the_outer_holder():
    with leases.acting_as("p1", "builder") as outer, leases.acting_as("p1", "reviewer") as inner:
        assert inner is outer


def test_beyond_the_limit_an_agent_waits_until_a_sandbox_is_given_back(monkeypatch):
    monkeypatch.setattr(leases, "limit", lambda: 1)
    got = threading.Event()
    release = threading.Event()

    def first():
        with leases.acting_as("p1", "builder:F1"):
            with leases.use("sbx-f1", "p1", "F1", "dev", "make"):
                pass
            release.wait(3)

    def second():
        with leases.acting_as("p1", "builder:F2"), leases.use("sbx-f2", "p1", "F2", "dev", "make"):
            got.set()

    a = threading.Thread(target=first)
    a.start()
    assert wait_until(lambda: leases.in_use() == 1)
    b = threading.Thread(target=second)
    b.start()
    assert wait_until(lambda: any(r["waiting"] == ["builder:F2"] for r in leases.snapshot("p1")))
    assert not got.is_set()
    release.set()
    assert got.wait(3)
    a.join(3)
    b.join(3)


def test_a_holder_with_a_sandbox_never_waits_for_a_second_one(monkeypatch):
    monkeypatch.setattr(leases, "limit", lambda: 1)
    with leases.acting_as("p1", "verifier"):
        with leases.use("sbx-f1", "p1", "F1", "dev", "make"):
            pass
        with leases.use("sbx-f1-prod", "p1", "F1", "prod", "./start.sh"):  # the run gate inside the run
            assert leases.in_use() == 2


def test_stopping_the_run_ends_the_wait(monkeypatch):
    monkeypatch.setattr(leases, "limit", lambda: 1)
    with leases.acting_as("p1", "builder:F1"), leases.use("sbx-f1", "p1", "F1", "dev", "make"):
        stopped = []

        def waiter():
            try:
                with leases.acting_as("p1", "builder:F2", lambda: True), leases.use("sbx-f2", "p1", "F2", "dev", "x"):
                    pass
            except leases.Stopped as e:
                stopped.append(str(e))

        t = threading.Thread(target=waiter)
        t.start()
        t.join(3)
        assert stopped and "sbx-f2" in stopped[0]


def test_without_sandboxes_nothing_waits_but_the_lease_is_still_recorded(monkeypatch):
    monkeypatch.setattr(leases, "limit", lambda: 1)
    with leases.acting_as("p1", "a"), leases.use("sbx-1", "p1", "", "dev", "x", capped=False), \
            leases.acting_as("p2", "b"), leases.use("sbx-2", "p2", "", "dev", "y", capped=False):
        assert leases.in_use() == 2


def test_forget_drops_only_unheld_sandboxes():
    with leases.use("sbx-1", "p1", "F1", "dev", "x"):
        pass
    with leases.acting_as("p1", "builder"):
        with leases.use("sbx-2", "p1", "F2", "dev", "y"):
            pass
        leases.forget("p1")
        assert [r["name"] for r in leases.snapshot("p1")] == ["sbx-2"]


def test_run_shell_leases_the_workspace_sandbox_of_the_command(monkeypatch, tmp_path):
    monkeypatch.setattr(store, "PROJECTS_DIR", tmp_path, raising=False)
    ws = tmp_path / "p1" / "features" / "F2" / "workspace"
    ws.mkdir(parents=True)
    with leases.acting_as("p1", "builder"):
        code, out = shell.run_shell("echo hi; exit 3", ws, 10)
        assert code == 3 and "hi" in out
        row = leases.snapshot("p1")[0]
        assert row["name"] == sandbox.name("p1", "F2") and row["box"] == "F2"
        assert row["holders"][0]["label"] == "builder"
        assert row["history"][0]["exit"] == 3
    code, _ = shell.run_shell("true", tmp_path, 10)  # outside any workspace: no lease
    assert code == 0 and len(leases.snapshot("p1")) == 1


def test_hold_keeps_a_sandbox_leased_for_the_whole_block_and_gives_it_back():
    with leases.hold("sbx-gate", "p1", "", "prod", "run gate"):
        with leases.use("sbx-gate", "p1", "", "prod", "./start.sh"):
            pass
        assert holders("p1", "sbx-gate") == ["run gate"]  # between commands too
    assert holders("p1", "sbx-gate") == []
    with leases.acting_as("p1", "builder"):
        with leases.use("sbx-dev", "p1", "F1", "dev", "pytest"), leases.hold("sbx-gate", "p1", "F1", "prod", "x"):
            assert holders("p1", "sbx-gate") == ["builder"]
        assert holders("p1", "sbx-gate") == [] and holders("p1", "sbx-dev") == ["builder"]


def test_an_idle_sandbox_is_claimed_only_when_nobody_used_it_for_long_enough():
    assert not leases.claim_idle("sbx-main", "p1", "", "dev", 600, now=1000)  # first seen: counts as used now
    assert not leases.claim_idle("sbx-main", "p1", "", "dev", 600, now=1500)
    with leases.acting_as("p1", "chat"), leases.use("sbx-main", "p1", "", "dev", "ls"):
        assert not leases.claim_idle("sbx-main", "p1", "", "dev", 0)  # held: never
    assert not leases.claim_idle("sbx-main", "p1", "", "dev", 600)  # just used
    assert leases.claim_idle("sbx-main", "p1", "", "dev", 600, now=time.time() + 601)
    assert not leases.claim_idle("sbx-main", "p1", "", "dev", 0)  # being removed already
    leases.removed("sbx-main")
    assert not leases._boxes["sbx-main"].removing


def test_a_holder_waits_while_its_sandbox_is_being_removed():
    leases.claim_idle("sbx-main", "p1", "", "dev", 0, now=0)
    assert leases.claim_idle("sbx-main", "p1", "", "dev", 0, now=1)
    got = threading.Event()

    def chat():
        with leases.acting_as("p1", "chat"), leases.use("sbx-main", "p1", "", "dev", "ls"):
            got.set()
    t = threading.Thread(target=chat)
    t.start()
    assert wait_until(lambda: leases.snapshot("p1")[0]["waiting"] == ["chat"]) and not got.is_set()
    leases.removed("sbx-main")
    assert got.wait(3)
    t.join()
