"""SingleFlight：同键并发只执行一次，异键各自执行，异常原样传播。"""

from __future__ import annotations

import threading

from dramaclip.infra.single_flight import SingleFlight


def test_same_key_concurrent_runs_once() -> None:
    """10 个线程同时打同一个 key：底层只执行一次，10 份结果一致。"""
    flight: SingleFlight[int] = SingleFlight()
    gate = threading.Event()
    calls = 0
    calls_lock = threading.Lock()

    def slow() -> int:
        nonlocal calls
        with calls_lock:
            calls += 1
        gate.wait(2.0)
        return 42

    results: list[int] = []
    leaders: list[bool] = []
    results_lock = threading.Lock()

    def worker() -> None:
        value, leader = flight.run("k", slow)
        with results_lock:
            results.append(value)
            leaders.append(leader)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for thread in threads:
        thread.start()
    # 等所有线程都进了 run（要么当领导者、要么已登记为跟随者），再放行。
    for _ in range(200):
        if len(leaders) + flight.joined_count >= 9:
            break
        threading.Event().wait(0.01)
    gate.set()
    for thread in threads:
        thread.join(5.0)

    assert calls == 1, "同键并发必须只执行一次"
    assert results == [42] * 10
    assert leaders.count(True) == 1
    assert flight.joined_count == 9


def test_different_keys_run_independently() -> None:
    flight: SingleFlight[str] = SingleFlight()
    assert flight.run("a", lambda: "A") == ("A", True)
    assert flight.run("b", lambda: "B") == ("B", True)
    assert flight.joined_count == 0


def test_sequential_calls_reexecute() -> None:
    """领导者结束后同 key 再进来必须重新执行，不能吃旧结果。"""
    flight: SingleFlight[int] = SingleFlight()
    counter = {"n": 0}

    def bump() -> int:
        counter["n"] += 1
        return counter["n"]

    assert flight.run("k", bump) == (1, True)
    assert flight.run("k", bump) == (2, True)


def test_exception_propagates_to_waiters() -> None:
    flight: SingleFlight[int] = SingleFlight()
    gate = threading.Event()
    started = threading.Event()

    def boom() -> int:
        started.set()
        gate.wait(2.0)
        raise RuntimeError("探测失败")

    errors: list[str] = []

    def follower() -> None:
        try:
            flight.run("k", boom)
        except RuntimeError as exc:
            errors.append(str(exc))

    leader_thread = threading.Thread(target=lambda: _swallow(flight, boom))
    waiter = threading.Thread(target=follower)
    leader_thread.start()
    started.wait(2.0)
    waiter.start()
    for _ in range(200):
        if flight.joined_count >= 1:
            break
        threading.Event().wait(0.01)
    gate.set()
    leader_thread.join(5.0)
    waiter.join(5.0)

    assert errors == ["探测失败"], "等待者必须收到领导者的异常"
    # future 已摘除：同 key 再进来是新的一轮。
    assert flight.run("k", lambda: 7) == (7, True)


def _swallow(flight: SingleFlight[int], boom: object) -> None:
    from contextlib import suppress

    with suppress(RuntimeError):
        flight.run("k", boom)  # type: ignore[arg-type]
