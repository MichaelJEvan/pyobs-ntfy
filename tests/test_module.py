"""###############################################################################################

    Michael J Evan
    MS Computer Science | University of Massachusetts Dartmouth 2026
    AAVSO (American Association of Variable Star Observers)

    The module against a stand-in bus and a stand-in ntfy server on this
    machine: nothing leaves the computer and no phone rings. The waits
    (between posts, between tries, the repeat window) are shortened so the
    tests take seconds.

    pisim's refused flip under the pole (2026-10-04 06:08) is here by name:
    three lines from the flip module, three messages on the phone, in order.

###############################################################################################"""

import asyncio
import contextlib

import pytest
from aiohttp import web
from pyobs.events import LogEvent, ModuleOpenedEvent

from pyobs_ntfy import Ntfy
from pyobs_ntfy import module as mod


class FakeBus:
    """The bus as the module sees it: a name, and a place to register for events."""

    def __init__(self, name: str = "ntfy") -> None:
        self.name = name
        self.handlers: dict[type, list] = {}

    async def open(self) -> None:
        pass

    async def close(self) -> None:
        pass

    async def set_capabilities(self, interface, caps) -> None:
        pass

    async def register_event(self, cls, handler=None) -> None:
        if handler is not None:
            self.handlers.setdefault(cls, []).append(handler)

    async def log(self, sender: str, level: str, message: str) -> list:
        """A module logs a line: every handler registered for it hears it."""
        entry = LogEvent(time="2026-10-04T10:08:43", level=level, filename="module.py", function="f", line=1,
                         message=message, sender=sender)
        return [await h(entry, sender) for h in self.handlers.get(LogEvent, [])]


class FakeNtfy:
    """An ntfy server: keeps what is posted to it, and can be told to refuse."""

    def __init__(self) -> None:
        self.got: list[dict] = []
        self.headers: list[dict] = []
        self.answers: list[int] = []            # statuses to give first; then 200
        self.url = ""
        self._runner: web.AppRunner | None = None

    async def _take(self, request: web.Request) -> web.Response:
        status = self.answers.pop(0) if self.answers else 200
        if status < 300:
            self.got.append(await request.json())
            self.headers.append(dict(request.headers))
        return web.Response(status=status, text="{}")

    async def start(self) -> None:
        app = web.Application()
        app.router.add_post("/", self._take)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        self.url = "http://127.0.0.1:%d" % site._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()


@contextlib.asynccontextmanager
async def running(**settings):
    """The module opened on a stand-in bus, posting to a stand-in ntfy. Yields (module, bus, ntfy)."""
    held = mod.SEND_INTERVAL, mod.POST_RETRY_WAIT, mod.REPEAT_WINDOW
    mod.SEND_INTERVAL, mod.POST_RETRY_WAIT, mod.REPEAT_WINDOW = 0.01, 0.05, 0.4
    ntfy = FakeNtfy()
    await ntfy.start()
    bus = FakeBus()
    settings.setdefault("announce", False)
    m = Ntfy(topic="observatory-test", server=ntfy.url, **settings)
    m._comm = bus
    await m.open()                              # starts the send loop, as on the real bus
    try:
        yield m, bus, ntfy
    finally:
        await m.close()
        await ntfy.stop()
        mod.SEND_INTERVAL, mod.POST_RETRY_WAIT, mod.REPEAT_WINDOW = held


async def until(check, seconds: float) -> bool:
    deadline = asyncio.get_running_loop().time() + seconds
    while asyncio.get_running_loop().time() < deadline:
        if check():
            return True
        await asyncio.sleep(0.01)
    return check()


# -- what reaches the phone -------------------------------------------------
@pytest.mark.asyncio
async def test_an_error_from_a_module_reaches_the_phone() -> None:
    async with running() as (m, bus, ntfy):
        assert await bus.log("meridianflip", "ERROR", "pisim: flip failed: the goto failed") == [True]
        assert await until(lambda: ntfy.got, 2.0), "nothing was posted"
        assert ntfy.got == [{"topic": "observatory-test", "title": "meridianflip: ERROR",
                             "message": "pisim: flip failed: the goto failed", "priority": 4}]


@pytest.mark.asyncio
async def test_pisims_night_is_three_messages_in_order() -> None:
    lines = ["pisim: flip failed: the goto failed: <UnclassifiedError> Destination altitude below limit: alt=2.71° az=0.03° (min=10.00°)",
             "pisim: parking after the failed flip",
             "pisim: parked after the failed flip"]
    async with running(senders=["meridianflip"]) as (m, bus, ntfy):
        for line in lines:
            await bus.log("meridianflip", "ERROR", line)
        assert await until(lambda: len(ntfy.got) == 3, 3.0), ntfy.got
        assert [g["message"] for g in ntfy.got] == lines            # the degree signs arrive as written
        assert {g["priority"] for g in ntfy.got} == {4}


@pytest.mark.asyncio
async def test_the_level_decides_what_is_sent_and_how_loud() -> None:
    async with running(log_level="WARNING") as (m, bus, ntfy):
        assert await bus.log("indi", "DEBUG", "a") == [False]
        assert await bus.log("indi", "INFO", "b") == [False]
        assert await bus.log("indi", "WARNING", "c") == [True]
        assert await bus.log("indi", "ERROR", "d") == [True]
        assert await bus.log("indi", "CRITICAL", "e") == [True]
        assert await until(lambda: len(ntfy.got) == 3, 3.0), ntfy.got
        assert [(g["message"], g["priority"]) for g in ntfy.got] == [("c", 3), ("d", 4), ("e", 5)]


@pytest.mark.asyncio
async def test_the_default_is_errors_and_up() -> None:
    async with running() as (m, bus, ntfy):
        assert await bus.log("indi", "WARNING", "not this") == [False]
        assert await bus.log("indi", "ERROR", "this") == [True]
        assert await until(lambda: ntfy.got, 2.0)
        assert [g["message"] for g in ntfy.got] == ["this"]


@pytest.mark.asyncio
async def test_only_the_named_modules_are_heard() -> None:
    async with running(senders=["meridianflip"]) as (m, bus, ntfy):
        assert await bus.log("indi", "ERROR", "the driver's own trouble") == [False]
        assert await bus.log("meridianflip", "ERROR", "flip failed") == [True]
        assert await until(lambda: ntfy.got, 2.0)
        await asyncio.sleep(0.1)
        assert [g["title"] for g in ntfy.got] == ["meridianflip: ERROR"]


@pytest.mark.asyncio
async def test_with_no_list_every_module_is_heard() -> None:
    async with running() as (m, bus, ntfy):
        await bus.log("indi", "ERROR", "one")
        await bus.log("pisim", "ERROR", "two")
        assert await until(lambda: len(ntfy.got) == 2, 2.0)
        assert [g["title"] for g in ntfy.got] == ["indi: ERROR", "pisim: ERROR"]


@pytest.mark.asyncio
async def test_its_own_lines_are_never_sent() -> None:
    # a failed post logs a warning, on the bus like every line: sending that would never end
    async with running(log_level="DEBUG") as (m, bus, ntfy):
        assert await bus.log("ntfy", "ERROR", "ntfy did not take a message") == [False]
        await asyncio.sleep(0.1)
        assert ntfy.got == []


@pytest.mark.asyncio
async def test_other_events_are_ignored() -> None:
    async with running() as (m, bus, ntfy):
        assert await m._process_log_entry(ModuleOpenedEvent(), "indi") is False
        await asyncio.sleep(0.05)
        assert ntfy.got == []


# -- repeats, bursts, a server that will not answer -----------------------------
@pytest.mark.asyncio
async def test_the_same_line_at_once_is_counted_not_sent_and_later_is_news_again() -> None:
    async with running() as (m, bus, ntfy):
        for _ in range(4):
            await bus.log("indi", "ERROR", "no answer from the mount")
        await bus.log("indi", "ERROR", "the mount answered")
        assert await until(lambda: len(ntfy.got) == 3, 3.0), ntfy.got
        assert [g["message"] for g in ntfy.got] == ["no answer from the mount",
                                                    "(last message repeated 3 more times)", "the mount answered"]
        # the same failure again after the window (tomorrow's night) must ring again
        await asyncio.sleep(mod.REPEAT_WINDOW + 0.1)
        await bus.log("indi", "ERROR", "the mount answered")
        assert await until(lambda: len(ntfy.got) == 4, 2.0), "the same line a window later was swallowed"


@pytest.mark.asyncio
async def test_a_burst_fills_the_queue_and_the_rest_is_dropped_without_waiting() -> None:
    async with running() as (m, bus, ntfy):
        ntfy.answers = [500] * 400                       # the server is down: nothing drains
        took = [(await bus.log("indi", "ERROR", f"line {n}"))[0] for n in range(mod.QUEUE_MAX + 20)]
        assert took.count(True) >= mod.QUEUE_MAX and took.count(False) >= 10
        assert m._queue.qsize() <= mod.QUEUE_MAX


@pytest.mark.asyncio
async def test_a_refusing_server_is_tried_again_and_the_message_arrives() -> None:
    async with running() as (m, bus, ntfy):
        ntfy.answers = [500, 503]
        await bus.log("meridianflip", "ERROR", "flip failed")
        assert await until(lambda: ntfy.got, 3.0), "the message was not tried again"
        assert ntfy.got[0]["message"] == "flip failed"


@pytest.mark.asyncio
async def test_a_message_given_up_does_not_stop_the_next_one() -> None:
    async with running() as (m, bus, ntfy):
        ntfy.answers = [500] * mod.POST_TRIES
        await bus.log("meridianflip", "ERROR", "lost")
        await bus.log("meridianflip", "ERROR", "kept")
        assert await until(lambda: ntfy.got, 4.0), "the loop stopped after a lost message"
        assert [g["message"] for g in ntfy.got] == ["kept"]


@pytest.mark.asyncio
async def test_a_message_the_server_refuses_as_sent_is_not_tried_again() -> None:
    async with running() as (m, bus, ntfy):
        ntfy.answers = [403, 200]                        # wrong token, say: the 200 must stay unused
        await bus.log("meridianflip", "ERROR", "refused")
        await asyncio.sleep(0.4)
        assert ntfy.got == [] and ntfy.answers == [200]


@pytest.mark.asyncio
async def test_a_server_that_is_not_there_does_not_crash_the_module() -> None:
    held = mod.SEND_INTERVAL, mod.POST_RETRY_WAIT
    mod.SEND_INTERVAL, mod.POST_RETRY_WAIT = 0.01, 0.02
    m = Ntfy(topic="t", server="http://127.0.0.1:1", announce=False)
    ntfy = FakeNtfy()
    await ntfy.start()
    m = Ntfy(topic="t", server="http://127.0.0.1:1", announce=False)
    m._comm = FakeBus()
    await m.open()
    try:
        await m._comm.log("indi", "ERROR", "nobody home")
        assert await until(lambda: m._queue.qsize() == 0, 3.0)
        await asyncio.sleep(0.3)
        # the loop is still alive: point it at a server that is there and the next line arrives
        m._server = ntfy.url
        await m._comm.log("indi", "ERROR", "somebody home")
        assert await until(lambda: ntfy.got, 3.0), "the send loop died"
    finally:
        await m.close()
        await ntfy.stop()
        mod.SEND_INTERVAL, mod.POST_RETRY_WAIT = held


# -- the settings ---------------------------------------------------------------
@pytest.mark.asyncio
async def test_the_token_is_sent_when_there_is_one() -> None:
    async with running(token="tk_secret") as (m, bus, ntfy):
        await bus.log("indi", "ERROR", "x")
        assert await until(lambda: ntfy.headers, 2.0)
        assert ntfy.headers[0].get("Authorization") == "Bearer tk_secret"
    async with running() as (m, bus, ntfy):
        await bus.log("indi", "ERROR", "x")
        assert await until(lambda: ntfy.headers, 2.0)
        assert "Authorization" not in ntfy.headers[0]


@pytest.mark.asyncio
async def test_the_start_is_announced_with_a_banner_and_can_be_switched_off() -> None:
    async with running(announce=True, senders=["meridianflip"]) as (m, bus, ntfy):
        assert await until(lambda: ntfy.got, 2.0), "no line at the start"
        assert ntfy.got[0] == {"topic": "observatory-test", "title": "ntfy", "priority": 3,     # a banner, not silent
                               "message": "Listening: ERROR and up from meridianflip."}
    async with running(announce=False) as (m, bus, ntfy):
        await asyncio.sleep(0.15)
        assert ntfy.got == []


@pytest.mark.parametrize("bad", [
    dict(topic=""), dict(topic="two words"), dict(topic="a/b"), dict(topic="a?b"),
    dict(topic="t", server="ntfy.sh"), dict(topic="t", server=""),
    dict(topic="t", log_level="LOUD"),
    dict(topic="t", senders="meridianflip"), dict(topic="t", senders=["ok", ""]),
])
def test_settings_that_make_no_sense_are_refused(bad) -> None:
    with pytest.raises(ValueError):
        Ntfy(**bad)


def test_settings_are_taken_as_written() -> None:
    m = Ntfy(topic=" my-topic ", server="https://ntfy.example.org/", log_level="warning", senders=["a", "b"])
    assert (m._topic, m._server, m._level, m._senders) == ("my-topic", "https://ntfy.example.org", "WARNING", {"a", "b"})
    assert Ntfy(topic="t")._server == "https://ntfy.sh" and Ntfy(topic="t")._level == "ERROR"
