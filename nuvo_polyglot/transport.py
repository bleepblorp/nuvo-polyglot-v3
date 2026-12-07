"""Async TCP transport for a GC-100 raw serial passthrough.

The GC-100 firmware exposes each configured serial connector as its own TCP
port (lowest-numbered serial module → port 4999, next → 5000, ...). Bytes
written to the port are forwarded to the device; bytes received from the
device are forwarded back without any GC-100 framing.

This module:
- holds one persistent TCP connection per Nuvo Simplese
- enforces 50 ms inter-command spacing on outgoing writes
- reads lines asynchronously and dispatches them to a single asyncio.Queue
- request() pulls lines off the queue, applies a caller-supplied predicate,
  re-queues lines that don't match, and returns the first match (with timeout)
- events() iterates the same queue for unsolicited responses (keypad,
  external mute, etc.)
"""

from __future__ import annotations

import asyncio
import logging
from typing import AsyncIterator, Callable, Optional

from .exceptions import TransportError

log = logging.getLogger(__name__)


class GC100Transport:
    """One TCP connection to one GC-100 raw serial passthrough port."""

    MIN_CMD_SPACING = 0.050  # seconds, per protocol doc

    def __init__(
        self,
        host: str,
        port: int,
        *,
        connect_timeout: float = 5.0,
    ) -> None:
        self.host = host
        self.port = port
        self.connect_timeout = connect_timeout
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._send_lock = asyncio.Lock()
        self._last_send: float = 0.0
        # All incoming lines go onto _line_queue. Lines that request() pulls
        # but doesn't claim get moved to _events_queue so events() can yield
        # them. Keeping these as separate queues is essential: re-queueing
        # non-matches onto _line_queue deadlocks because get() returns the
        # re-queued item immediately without yielding, starving the reader.
        self._line_queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._events_queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._closed = False
        self._reader_task: Optional[asyncio.Task] = None

    @property
    def is_connected(self) -> bool:
        return self._reader is not None and self._writer is not None

    async def connect(self) -> None:
        if self.is_connected:
            return
        log.info("connecting to %s:%d", self.host, self.port)
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port),
                timeout=self.connect_timeout,
            )
        except (asyncio.TimeoutError, OSError) as e:
            raise TransportError(f"connect to {self.host}:{self.port} failed: {e}") from e
        self._reader_task = asyncio.create_task(
            self._read_loop(),
            name=f"gc100-{self.host}:{self.port}-reader",
        )
        log.info("connected to %s:%d", self.host, self.port)

    async def close(self) -> None:
        self._closed = True
        if self._reader_task and not self._reader_task.done():
            self._reader_task.cancel()
            try:
                await self._reader_task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        if self._writer is not None:
            try:
                self._writer.close()
                await self._writer.wait_closed()
            except Exception:
                pass
        self._reader = None
        self._writer = None
        self._reader_task = None
        log.info("closed %s:%d", self.host, self.port)

    async def __aenter__(self) -> "GC100Transport":
        await self.connect()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def send(self, cmd: bytes) -> None:
        """Write one command, honoring 50 ms inter-command spacing.

        Appends \\r if missing. Holds an internal lock so concurrent send()
        calls don't break the spacing invariant.
        """
        if self._writer is None:
            raise TransportError("not connected")
        if not cmd.endswith(b"\r"):
            cmd += b"\r"
        loop = asyncio.get_running_loop()
        async with self._send_lock:
            now = loop.time()
            wait = self.MIN_CMD_SPACING - (now - self._last_send)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                self._writer.write(cmd)
                await self._writer.drain()
            except (ConnectionResetError, BrokenPipeError) as e:
                raise TransportError(f"send failed: {e}") from e
            self._last_send = loop.time()

    async def request(
        self,
        cmd: bytes,
        *,
        expect: Callable[[bytes], bool],
        timeout: float = 5.0,
    ) -> bytes:
        """Send a command and return the first response line matching `expect`.

        Lines that don't match are moved to the events queue so they reach the
        events() iterator instead of being silently dropped.
        """
        await self.send(cmd)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise asyncio.TimeoutError(
                    f"timeout waiting for response to {cmd!r} after {timeout}s"
                )
            try:
                line = await asyncio.wait_for(
                    self._line_queue.get(), timeout=remaining
                )
            except asyncio.TimeoutError:
                raise asyncio.TimeoutError(
                    f"timeout waiting for response to {cmd!r} after {timeout}s"
                )
            if expect(line):
                return line
            # Not a match — hand it off to events() via the events queue.
            self._events_queue.put_nowait(line)

    async def events(self) -> AsyncIterator[bytes]:
        """Async iterator over response lines that haven't been claimed by
        request() — including unsolicited items that arrived when no
        request() was in flight.
        """
        while not self._closed:
            # Prefer items on _line_queue that request() hasn't touched yet.
            try:
                yield self._line_queue.get_nowait()
                continue
            except asyncio.QueueEmpty:
                pass
            # Both queues empty — wait on whichever produces first.
            line_task = asyncio.ensure_future(self._line_queue.get())
            events_task = asyncio.ensure_future(self._events_queue.get())
            try:
                done, pending = await asyncio.wait(
                    {line_task, events_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
            except asyncio.CancelledError:
                line_task.cancel()
                events_task.cancel()
                raise
            for t in pending:
                t.cancel()
            yield list(done)[0].result()

    async def _read_loop(self) -> None:
        assert self._reader is not None
        log.debug("reader task started for %s:%d", self.host, self.port)
        try:
            while not self._closed:
                line = await self._reader.readuntil(b"\r")
                stripped = line.rstrip(b"\r")
                # Responses always start with '#' per protocol; strip it so the
                # protocol layer sees clean response bodies.
                if stripped.startswith(b"#"):
                    stripped = stripped[1:]
                log.debug("recv: %r", stripped)
                self._line_queue.put_nowait(stripped)
        except asyncio.IncompleteReadError:
            log.warning("peer closed connection on %s:%d", self.host, self.port)
        except asyncio.CancelledError:
            return
        except ConnectionResetError:
            log.warning("connection reset on %s:%d", self.host, self.port)
        except Exception:
            log.exception("reader error on %s:%d", self.host, self.port)
        finally:
            self._reader = None
            self._writer = None
