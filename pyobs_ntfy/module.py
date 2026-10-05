"""###############################################################################################

    Michael J Evan
    MS Computer Science | University of Massachusetts Dartmouth 2026
    AAVSO (American Association of Variable Star Observers)

    pyobs module that sends log messages from the bus to a phone through ntfy
    (https://ntfy.sh): iPhone and Android, no account, a topic name is all the
    phone subscribes to.

    It has no hardware. Every pyobs module already puts its log lines on the
    bus (LogEvent, INFO and up). This one listens, keeps the lines that are
    serious enough and come from the modules it was told to hear, and posts
    each one to an ntfy topic. It is built the way pyobs-core's own Matrix
    module is: the same listening, the same bounded queue, the same one-at-a-
    time sending. Only the place the message goes is different.

    It reports. It decides nothing and commands nothing.

###############################################################################################"""

from __future__ import annotations

import asyncio
import logging
import time
from asyncio import Queue
from typing import Any

import aiohttp
from pyobs.events import Event, LogEvent
from pyobs.modules import Module

log = logging.getLogger(__name__)

QUEUE_MAX = 50              # messages held while the phone side is slow; more are dropped, RAM stays bounded
SEND_INTERVAL = 0.5         # seconds between posts
POST_TIMEOUT = 10.0         # seconds one post may take
POST_TRIES = 3              # a message is tried this many times before it is given up
POST_RETRY_WAIT = 5.0       # seconds between the tries
REPEAT_WINDOW = 60.0        # the same line again within this many seconds is counted, not sent
ANNOUNCE_PRIORITY = 3       # the line at start: an ordinary notification, a banner on the phone (it was 1, silent,
                            # and had to be looked for in the app: "the app never popped up", 2026-10-05)

# ntfy's five priorities: 5 is urgent (breaks through Do Not Disturb if the
# phone is set so), 3 is an ordinary notification, 1 makes no sound.
PRIORITY = {"CRITICAL": 5, "ERROR": 4, "WARNING": 3, "INFO": 2, "DEBUG": 1}
LEVELS = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}


class Ntfy(Module):
    """Sends log messages from the bus to an ntfy topic."""

    def __init__(
        self,
        topic: str,
        server: str = "https://ntfy.sh",
        log_level: str = "ERROR",
        senders: list[str] | None = None,
        token: str | None = None,
        announce: bool = True,
        **kwargs: Any,
    ):
        """Initialize the module.

        Args:
            topic: The ntfy topic to post to. On a public server the topic name
                is the only lock: whoever knows it can read the messages.
            server: The ntfy server, e.g. "https://ntfy.sh" or your own.
            log_level: The least serious level that is sent: DEBUG, INFO,
                WARNING, ERROR or CRITICAL.
            senders: Send only what these modules log (their names on the
                bus). None: every module's.
            token: An ntfy access token, for a server that asks for one.
            announce: Post one line when the module starts, so a phone that
                hears nothing can be told apart from a module that is not
                running.
        """
        Module.__init__(self, **kwargs)

        topic = str(topic or "").strip()
        if not topic or any(c in topic for c in "/ \t?#"):
            raise ValueError("topic must be one word: no spaces, no '/', '?' or '#'")
        server = str(server or "").strip().rstrip("/")
        if not server.startswith(("http://", "https://")):
            raise ValueError("server must start with http:// or https://")
        level = str(log_level).upper()
        if level not in LEVELS:
            raise ValueError(f"log_level must be one of {', '.join(LEVELS)}, not {log_level!r}")
        if senders is not None and (not isinstance(senders, list) or not all(isinstance(s, str) and s for s in senders)):
            raise ValueError("senders must be a list of module names")

        self._topic, self._server, self._level = topic, server, level
        self._senders = set(senders) if senders else None
        self._token = token or None
        self._announce = bool(announce)
        self._session: aiohttp.ClientSession | None = None
        self._queue: Queue[tuple[str, str, int]] = Queue(maxsize=QUEUE_MAX)     # title, text, priority

        # the send loop is a background task, started with the module
        self.add_background_task(self._send_loop, restart=False)

    async def open(self) -> None:
        """Open module."""
        # the session first: Module.open starts the send loop
        self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=POST_TIMEOUT))
        await Module.open(self)
        await self.comm.register_event(LogEvent, self._process_log_entry)
        heard = "every module" if self._senders is None else ", ".join(sorted(self._senders))
        log.info("Sending %s and up from %s to ntfy.", self._level, heard)
        if self._announce:
            self._put(str(self.comm.name or "pyobs-ntfy"), f"Listening: {self._level} and up from {heard}.", ANNOUNCE_PRIORITY)

    async def close(self) -> None:
        """Close module."""
        await Module.close(self)
        if self._session is not None:
            await self._session.close()
            self._session = None

    # -- hearing ----------------------------------------------------------
    async def _process_log_entry(self, entry: Event, sender: str) -> bool:
        """A log line from the bus: keep it or drop it.

        Args:
            entry: The log event.
            sender: Name of the module that logged it.
        """
        if not isinstance(entry, LogEvent):
            return False
        if sender == self.comm.name:                    # never my own lines: a failed post must not post about itself
            return False
        if self._senders is not None and sender not in self._senders:
            return False
        level = str(entry.level).upper()
        if LEVELS.get(level, 0) < LEVELS[self._level]:
            return False
        return self._put(f"{sender}: {level}", entry.message, PRIORITY.get(level, 3))

    def _put(self, title: str, text: str, priority: int) -> bool:
        if self._queue.full():
            log.warning("ntfy queue full, dropping a message.")
            return False
        self._queue.put_nowait((title, text, priority))
        return True

    # -- sending ----------------------------------------------------------
    async def _send_loop(self) -> None:
        """Send the queued messages one at a time.

        The same line again within REPEAT_WINDOW seconds is counted, not sent;
        the count goes out before the next different line. After the window
        the same line is news again: a mount that fails the same way tomorrow
        must reach the phone tomorrow.
        """
        last: tuple[str, str] | None = None
        last_at = 0.0
        repeats = 0

        while True:
            title, text, priority = await self._queue.get()
            try:
                now = time.monotonic()
                if (title, text) == last and now - last_at < REPEAT_WINDOW:
                    repeats += 1
                    continue
                if repeats and last is not None:
                    await self._post(last[0], f"(last message repeated {repeats} more time{'s' if repeats > 1 else ''})", 2)
                repeats = 0
                await self._post(title, text, priority)
                last, last_at = (title, text), now
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Failed to send an ntfy message.")
            finally:
                self._queue.task_done()
            await asyncio.sleep(SEND_INTERVAL)

    async def _post(self, title: str, text: str, priority: int) -> bool:
        """One message to the topic, as ntfy's JSON form (any characters are
        safe in it; a header would not carry a degree sign). Tried POST_TRIES
        times; True when the server took it."""
        if self._session is None:
            return False
        payload = {"topic": self._topic, "title": title, "message": text, "priority": int(priority)}
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        why = ""
        for attempt in range(1, POST_TRIES + 1):
            try:
                async with self._session.post(self._server, json=payload, headers=headers) as resp:
                    if resp.status < 300:
                        return True
                    why = f"the server answered {resp.status}"
                    if 400 <= resp.status < 500 and resp.status != 429:
                        break                           # refused as sent: sending it again changes nothing
            except asyncio.CancelledError:
                raise
            except Exception as err:
                why = str(err) or type(err).__name__
            if attempt < POST_TRIES:
                await asyncio.sleep(POST_RETRY_WAIT)
        log.warning("ntfy did not take a message from %s (%s).", title, why)
        return False


__all__ = ["Ntfy"]
