# nuvo-polyglot-v3

Nuvo Simplese (NV-A4D) Node Server for the UDI eisy hub, built on PG3x (Polyglot V3).

## What this is

A node server that runs inside eisy (via PG3x) and exposes each of your Nuvo Simplese audio controllers as a controller node in ISY, with one zone node per audio zone. ISY programs can then turn zones on/off, switch sources, adjust volume, mute, and adjust bass/treble — without compiling any code.

The transport is the GC-100 raw serial passthrough (TCP 4999/5000), not the GC-100 control port. Each port maps 1:1 to one Simplese.

## Hardware setup (on this LAN)

| Component | Address |
|---|---|
| eisy hub | 192.168.1.60 |
| GC-100 | 192.168.1.72 |
| Simplese unit 1 (Downstairs) | GC-100 port 4999, firmware v1.05 |
| Simplese unit 2 (Upstairs) | GC-100 port 5000, firmware v1.01 |

## Layout

```
nuvo-polyglot.py           # PG3x entry point
nuvo_polyglot/
    protocol.py            # pure: command builders + response parsers
    transport.py           # async TCP transport over a GC-100 raw passthrough
    nodes/
        controller.py      # NuvoController — one per Simplese
        zone.py            # NuvoZone — one per audio zone
profile/
    nodedef/nodedef.xml
    nls/nls.txt
    editor/editor.xml
POLYGLOT_CONFIG.md         # user-facing config docs
server.json                # PG3x package metadata
install.sh                 # no-op (no pip deps)
LICENSE
```

## Running tests

```
uv run --with pytest --with pytest-asyncio python -m pytest tests/
```

54 tests cover the protocol parser, GC-100 transport, and end-to-end interactions via a fake Nuvo. Node server classes (PG3x-bound) are tested on the eisy box itself; they require `udi_interface` from PG3x.

## Sideloading on eisy

1. Zip the project root (excluding `.git/`, `tests/`, `__pycache__/`, `uv.lock`, `*.egg-info/`, `build/`, `dist/`).
2. PG3x admin UI → "Add Node Server" → "Local" → upload the zip.
3. Configure custom parameters: `gc100_host`, `controllers`.
4. The node server should appear in PG3x with two controllers ("Downstairs", "Upstairs") and eight zone children.

## Roadmap

- [x] Step 1: protocol layer + GC-100 passthrough + tests
- [ ] Step 2: node server framework (controller + zone Node subclasses, profile XMLs, server.json)
- [ ] Step 3: eisy programs (Morning, Shutdown) replacing the BASIC-on-HALFLIFE2 hack
- [ ] Step 4: real-hardware validation against 192.168.1.72:4999 and :5000
- [ ] Step 5 (optional): UDI Node Server Store polish + submission

