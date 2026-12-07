# nuvo-polyglot-v3

Nuvo Simplese (NV-A4D) Node Server for the UDI eisy hub, built on PG3x (Polyglot V3).

Step 1: protocol layer + GC-100 passthrough transport, with full pytest coverage.

## Layout

```
nuvo_polyglot/
    protocol.py     # pure: command builders + response parsers
    transport.py    # async TCP transport over a GC-100 raw passthrough port
tests/
    fakes.py        # FakeNuvo (stateful A4D simulator)
    conftest.py     # pytest fixtures
    test_protocol.py
    test_transport.py
```

## Running tests

```
uv run --with pytest --with pytest-asyncio python -m pytest tests/
```

## Hardware notes

- GC-100 at 192.168.1.72, firmware 3.2-12, legacy plain-text protocol.
- Two serial connectors: module 1 → port 4999 (Simplese v1.05),
  module 2 → port 5000 (Simplese v1.01).
- Port 4998 is the GC-100 control port (send_SERIAL framing); we use the raw
  passthrough ports 4999/5000 instead.
