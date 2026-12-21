import threading
import time

import pytest

from app.core import config, swap

BIG, SMALL = "big-30b", "small-8b"


@pytest.fixture(autouse=True)
def one_model(monkeypatch):
    config.update({"LLM_SWAP": True, "SWAP_LINGER": 0, "SWAP_MAX_HOLD": 3600, "LLM_MODEL": BIG,
                   "MODEL_LEAF": SMALL, "LLM_WORKERS": ""})
    monkeypatch.setattr(swap, "arbiter", swap.Arbiter())


def in_thread(fn):
    out: dict = {}

    def run():
        try:
            out["value"] = fn()
        except Exception as e:  # the test reads it
            out["error"] = e
    th = threading.Thread(target=run, daemon=True)
    th.start()
    return th, out


def wait_until(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_with_swap_off_every_claim_is_free():
    config.update({"LLM_SWAP": False})
    with swap.claim("leaf:T1"), swap.claim("architect"):
        assert swap.loaded() is None


def test_claims_of_the_loaded_model_go_through_together():
    with swap.claim("leaf:T1") as a, swap.claim("leaf:T2") as b:
        assert a == b == SMALL and swap.loaded() == SMALL
        assert swap.state()["running"] == {SMALL: 1}  # the same thread: one claim, held again


def test_another_model_waits_until_the_loaded_one_is_done():
    held = threading.Event()
    go = threading.Event()

    def leaf():
        with swap.claim("leaf:T1"):
            held.set()
            go.wait(5)
    in_thread(leaf)
    held.wait(5)
    bt, out = in_thread(_plan)
    assert wait_until(lambda: swap.state()["waiting"] == {BIG: 1})
    assert "value" not in out and swap.loaded() == SMALL
    go.set()
    bt.join(5)
    assert out["value"] == BIG and swap.loaded() == BIG and swap.state()["swaps"] == 1


def _plan():
    with swap.claim("architect") as m:
        return m


def test_the_turn_goes_to_the_model_most_claims_wait_for():
    go = threading.Event()

    def leaf():
        with swap.claim("leaf:T1"):
            go.wait(5)
    in_thread(leaf)
    assert wait_until(lambda: swap.loaded() == SMALL)
    order: list[str] = []

    def take(role):
        with swap.claim(role) as m:
            order.append(m)
            time.sleep(0.1)
    config.update({"MODEL_REVIEW": "judge-14b"})
    threads = [in_thread(lambda: take("reviewer"))[0]]
    threads += [in_thread(lambda: take("architect"))[0] for _ in range(2)]
    assert wait_until(lambda: sum(swap.state()["waiting"].values()) == 3)
    go.set()
    for th in threads:
        th.join(5)
    assert order[:2] == [BIG, BIG] and order[2] == "judge-14b"


def test_a_worker_that_asks_another_model_gives_its_turn_up_while_it_waits():
    with swap.claim("leaf:T1"):
        with swap.claim("verifier") as m:  # the dispute: the verifier answers on the big model
            assert m == BIG and swap.loaded() == BIG
        assert swap.loaded() == SMALL  # back on its own model after the answer
    assert swap.state()["running"] == {}


def test_a_long_turn_takes_no_new_claims_while_another_model_waits():
    config.update({"SWAP_MAX_HOLD": 0})
    go = threading.Event()

    def leaf():
        with swap.claim("leaf:T1"):
            go.wait(5)
    in_thread(leaf)
    assert wait_until(lambda: swap.loaded() == SMALL)
    bt, big = in_thread(_plan)
    assert wait_until(lambda: swap.state()["waiting"] == {BIG: 1})
    in_thread(lambda: swap.claim("leaf:T2").__enter__())
    assert wait_until(lambda: swap.state()["waiting"] == {BIG: 1, SMALL: 1})  # closed: the new leaf waits too
    go.set()
    bt.join(5)
    assert big["value"] == BIG


def test_an_ask_chat_answers_with_the_loaded_model():
    with swap.claim("leaf:T1"):
        th, out = in_thread(lambda: swap.claim("chat-ask", meter={"session": "s1"}).__enter__())
        th.join(5)
        assert out["value"] == SMALL


def test_a_stopped_run_stops_waiting():
    go = threading.Event()

    def leaf():
        with swap.claim("leaf:T1"):
            go.wait(5)
    in_thread(leaf)
    assert wait_until(lambda: swap.loaded() == SMALL)
    stop = threading.Event()

    def plan():
        with swap.claim("architect", cancel=stop.is_set):
            return "ran"
    th, out = in_thread(plan)
    assert wait_until(lambda: swap.state()["waiting"] == {BIG: 1})
    stop.set()
    th.join(5)
    go.set()
    assert isinstance(out.get("error"), swap.Cancelled)


def test_a_role_an_extra_worker_serves_still_takes_turns():
    config.update({"LLM_WORKERS": f"http://mac.local:11434/v1 model={SMALL} roles=leaf"})
    assert swap.applies("leaf:T1") and swap.applies("architect")  # the Mac may be off: then it lands on the GPU


MAC = "http://mac.local:11434/v1"


def test_a_run_placed_on_the_mac_takes_no_turn_on_the_gpu():
    from app.core import workers
    config.update({"LLM_PARALLEL": 1, "LLM_WORKERS": f"{MAC} model={SMALL} roles=leaf"})
    go = threading.Event()

    def architect():
        with swap.claim("architect"):
            go.wait(5)
    in_thread(architect)
    assert wait_until(lambda: swap.loaded() == BIG)
    try:
        with workers.placed("leaf:T1") as gpu_run, workers.placed("leaf:T2") as mac_run:
            assert mac_run.worker.url == MAC
            assert swap.take_turn(mac_run) == SMALL and not mac_run.turn  # does not wait for the 30b's turn
            assert swap.state()["waiting"] == {} and swap.state()["running"] == {BIG: 1}
            th, out = in_thread(lambda: swap.take_turn(gpu_run))  # on the GPU it waits for its model's turn
            assert wait_until(lambda: swap.state()["waiting"] == {SMALL: 1})
            go.set()
            th.join(5)
            assert out["value"] == SMALL and gpu_run.turn
    finally:
        go.set()


def test_admits_says_whether_a_claim_would_go_through_now():
    config.update({"LLM_SWAP": False})
    assert swap.admits(SMALL)
    config.update({"LLM_SWAP": True})
    assert swap.admits(SMALL) and swap.loaded() is None  # nothing loaded: it would go through, and nothing changed
    go = threading.Event()

    def architect():
        with swap.claim("architect"):
            go.wait(5)
    th, _ = in_thread(architect)
    try:
        assert wait_until(lambda: swap.loaded() == BIG)
        assert swap.admits(BIG) and not swap.admits(SMALL)
        assert swap.state()["waiting"] == {}  # asking queued nothing
    finally:
        go.set()
        th.join(5)


def test_a_run_on_the_gpu_holds_its_turn_until_it_ends():
    from app.core import workers
    with workers.placed("leaf:T1") as p:
        assert swap.take_turn(p) == SMALL and swap.take_turn(p) == SMALL
        assert swap.state()["running"] == {SMALL: 1}
    assert swap.state()["running"] == {}
