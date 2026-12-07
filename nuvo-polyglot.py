#!/usr/bin/env python3
"""PG3x entry point for the Nuvo Simplese node server.

Creates two NuvoController nodes (one per Simplese unit), each with four
NuvoZone children. Controllers talk to the Nuvo Simplese over a Global
Caché GC-100 raw serial passthrough (TCP 4999/5000 by default).

Lifecycle:
    1. Create udi_interface.Interface, subscribe to events.
    2. setCustomParamsDoc() and updateProfile() push the docs and profile to PG3x.
    3. parameterHandler() receives user config and creates controllers + zones.
    4. Each controller connects to its GC-100 port and starts an event dispatcher.
    5. runForever() drives the asyncio loop until STOP.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Optional

import udi_interface

from nuvo_polyglot.nodes import NuvoController, NuvoZone

LOGGER = udi_interface.LOGGER
Custom = udi_interface.Custom

DEFAULT_GC100_HOST = "192.168.1.72"
DEFAULT_CONTROLLERS = "Downstairs:4999,Upstairs:5000"

polyglot: Optional[udi_interface.Interface] = None
Parameters: Optional[Custom] = None
n_queue: list[str] = []
controllers: list[NuvoController] = []


def parameterHandler(params: dict) -> None:
    """Receive customparams from PG3x and (re)build the controllers."""
    global Parameters
    assert Parameters is not None
    LOGGER.info(f"customparams received: {params}")
    Parameters.load(params)
    rebuild_controllers()


def rebuild_controllers() -> None:
    """Stop existing controllers and create new ones from customparams."""
    asyncio.run_coroutine_threadsafe(_rebuild_controllers_async(), polyglot.loop)


async def _rebuild_controllers_async() -> None:
    # Stop and remove existing
    for c in list(controllers):
        await c.stop_async()
        polyglot.removeNode(c.address)
        for z in c.zones:
            polyglot.removeNode(z.address)
    controllers.clear()
    # Read config
    assert Parameters is not None
    gc100_host = Parameters.get("gc100_host", DEFAULT_GC100_HOST)
    raw = Parameters.get("controllers", DEFAULT_CONTROLLERS)
    if isinstance(raw, str):
        specs = parse_controller_specs(raw)
    else:
        specs = parse_controller_specs(DEFAULT_CONTROLLERS)
    # Create new
    for idx, (name, port) in enumerate(specs, start=1):
        address = f"ctrl{idx}"
        ctrl = NuvoController(polyglot, address, address, name, gc100_host, int(port))
        polyglot.addNode(ctrl)
        wait_for_node_event()
        for z in range(1, 5):
            zname = f"{name} Zone {z}"
            zone = ctrl.add_zone(z, zname)
            polyglot.addNode(zone)
            wait_for_node_event()
        controllers.append(ctrl)
        await ctrl.start_async()


def parse_controller_specs(raw: str) -> list[tuple[str, int]]:
    """Parse 'Downstairs:4999,Upstairs:5000' -> [('Downstairs', 4999), ...]"""
    out: list[tuple[str, int]] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if ":" not in part:
            LOGGER.warning(f"skipping malformed controller spec: {part!r}")
            continue
        name, port_s = part.rsplit(":", 1)
        try:
            port = int(port_s)
        except ValueError:
            LOGGER.warning(f"skipping controller with invalid port: {part!r}")
            continue
        out.append((name.strip(), port))
    return out


def node_queue(data: dict) -> None:
    n_queue.append(data["address"])


def wait_for_node_event() -> None:
    while not n_queue:
        polyglot.wait_for_event(0.1)
    n_queue.pop()


def stop() -> None:
    LOGGER.info("STOP received — closing controllers")
    for c in controllers:
        asyncio.run_coroutine_threadsafe(c.stop_async(), polyglot.loop)


def poll(polltype: str) -> None:
    """Periodic poll: query each zone's status and settings.

    Updates state on every shortPoll cycle so ISY reflects the real device
    state even after a missed unsolicited event.
    """
    if "shortPoll" not in polltype:
        return
    for c in controllers:
        if c.transport is None or c.firmware is None:
            continue
        for z in c.zones:
            asyncio.run_coroutine_threadsafe(
                z.query_async(), polyglot.loop
            )


if __name__ == "__main__":
    try:
        polyglot = udi_interface.Interface([])
        polyglot.start()

        Parameters = Custom(polyglot, "customparams")

        polyglot.subscribe(polyglot.CUSTOMPARAMS, parameterHandler)
        polyglot.subscribe(polyglot.ADDNODEDONE, node_queue)
        polyglot.subscribe(polyglot.STOP, stop)
        polyglot.subscribe(polyglot.POLL, poll)

        polyglot.ready()
        polyglot.setCustomParamsDoc()
        polyglot.updateProfile()

        # Build default controllers now; user can reconfigure via customparams.
        # parameterHandler will be called by PG3x if customparams already exist,
        # but we seed with defaults so the node server is usable immediately.
        rebuild_controllers()

        polyglot.runForever()
    except (KeyboardInterrupt, SystemExit):
        sys.exit(0)
    except Exception:
        LOGGER.exception("fatal error in main")
        sys.exit(1)
