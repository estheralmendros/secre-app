"""ChangeFeed: coalesced ``changed`` hints over the WebSocket hub (specs/mobile-app/prd.md S9)."""

from __future__ import annotations

import asyncio
import datetime as dt
import threading

import pytest

from app.changes import TOPICS, ChangeFeed, touch_from

NOW = dt.datetime(2026, 12, 16, 7, 12, 6, tzinfo=dt.UTC)
WINDOW = 0.05


class FakeHub:
    def __init__(self, fail: bool = False):
        self.messages: list[dict] = []
        self.fail = fail

    async def broadcast(self, message: dict) -> None:
        if self.fail:
            raise RuntimeError("boom")
        self.messages.append(message)


def run(coro):
    return asyncio.run(coro)


async def settle(multiple: float = 4.0) -> None:
    await asyncio.sleep(WINDOW * multiple)


def make(hub=None, window=WINDOW):
    hub = hub or FakeHub()
    feed = ChangeFeed(hub, lambda: NOW, window_s=window)
    return hub, feed


def test_topics_are_the_public_set():
    assert TOPICS == ("inbox", "calendar", "rules", "runs", "context", "lists")


def test_touches_within_one_window_make_one_sorted_message():
    async def main():
        hub, feed = make()
        feed.bind_loop(asyncio.get_running_loop())
        feed.touch("runs")
        feed.touch("inbox", "runs")
        await asyncio.sleep(0)
        feed.touch("lists")
        await settle()
        return hub

    hub = run(main())
    assert hub.messages == [
        {"type": "changed", "ts": "2026-12-16T07:12:06Z", "topics": ["inbox", "lists", "runs"]}
    ]


def test_touches_in_two_windows_make_two_messages():
    async def main():
        hub, feed = make()
        feed.bind_loop(asyncio.get_running_loop())
        feed.touch("inbox")
        await settle()
        feed.touch("rules")
        await settle()
        return hub

    hub = run(main())
    assert [m["topics"] for m in hub.messages] == [["inbox"], ["rules"]]


def test_the_message_waits_for_the_window():
    async def main():
        hub, feed = make(window=0.3)
        feed.bind_loop(asyncio.get_running_loop())
        feed.touch("inbox")
        await asyncio.sleep(0.05)
        early = list(hub.messages)
        await asyncio.sleep(0.5)
        return early, hub.messages

    early, late = run(main())
    assert early == [] and len(late) == 1


def test_touch_from_a_worker_thread():
    async def main():
        hub, feed = make()
        feed.bind_loop(asyncio.get_running_loop())
        t = threading.Thread(target=feed.touch, args=("calendar",))
        t.start()
        await asyncio.to_thread(t.join)
        await settle()
        return hub

    assert [m["topics"] for m in run(main()).messages] == [["calendar"]]


def test_without_a_loop_touch_is_a_no_op_but_still_validates():
    hub, feed = make()
    feed.touch("inbox")  # never bound: nothing happens
    with pytest.raises(ValueError):
        feed.touch("nope")
    assert hub.messages == []


def test_unbinding_the_loop_drops_pending_topics():
    async def main():
        hub, feed = make(window=0.1)
        feed.bind_loop(asyncio.get_running_loop())
        feed.touch("inbox")
        feed.bind_loop(None)
        await asyncio.sleep(0.3)
        return hub

    assert run(main()).messages == []


def test_unknown_topic_is_a_value_error_and_nothing_is_sent():
    async def main():
        hub, feed = make()
        feed.bind_loop(asyncio.get_running_loop())
        with pytest.raises(ValueError):
            feed.touch("inbox", "bogus")
        await settle()
        return hub

    assert run(main()).messages == []


def test_a_broadcast_failure_is_logged_and_later_windows_still_work(caplog):
    async def main():
        hub, feed = make(FakeHub(fail=True))
        feed.bind_loop(asyncio.get_running_loop())
        feed.touch("inbox")
        await settle()
        hub.fail = False
        feed.touch("runs")
        await settle()
        return hub

    hub = run(main())
    assert [m["topics"] for m in hub.messages] == [["runs"]]
    assert "changed" in caplog.text


def test_touch_from_looks_up_the_feed_and_tolerates_its_absence():
    touch_from({}, "inbox")  # nothing registered: no-op
    touch_from({"changes": None}, "inbox")
    seen = []

    class Spy:
        def touch(self, *topics):
            seen.append(topics)

    touch_from({"changes": Spy()}, "inbox", "runs")
    assert seen == [("inbox", "runs")]


def test_drain_waits_for_an_inflight_broadcast_and_cancels_stragglers():
    class SlowHub(FakeHub):
        async def broadcast(self, message: dict) -> None:
            await asyncio.sleep(0.1)
            await super().broadcast(message)

    class StuckHub(FakeHub):
        async def broadcast(self, message: dict) -> None:
            await asyncio.sleep(60)

    async def main():
        hub = SlowHub()
        feed = ChangeFeed(hub, lambda: NOW, window_s=0.01)
        feed.bind_loop(asyncio.get_running_loop())
        feed.touch("inbox")
        await asyncio.sleep(0.05)  # flushed, broadcast still running
        await feed.drain()
        assert [m["topics"] for m in hub.messages] == [["inbox"]]
        assert not feed._tasks

        stuck = ChangeFeed(StuckHub(), lambda: NOW, window_s=0.01)
        stuck.bind_loop(asyncio.get_running_loop())
        stuck.touch("lists")
        await asyncio.sleep(0.05)
        await stuck.drain(timeout=0.05)
        await asyncio.sleep(0)
        assert not stuck._tasks

    run(main())
