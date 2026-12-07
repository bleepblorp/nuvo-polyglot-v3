# Nuvo Simplese Node Server Configuration

This node server controls one or more [Nuvo Simplese](https://www.legrand.us/nuvo) whole-house audio controllers through a [Global Caché GC-100](https://www.globalcache.com) network bridge. Two controllers (Downstairs and Upstairs) with four zones each are configured by default.

## Custom Parameters

### `gc100_host`

The IP address of the Global Caché GC-100 that bridges the Nuvo Simplese serial ports to Ethernet.

- Default: `192.168.1.72`
- Example: `192.168.1.72`

### `controllers`

A comma-separated list of `Name:Port` pairs. Each pair creates one controller node with four zone children. The port is the GC-100 raw serial passthrough port — `4999` for the lowest-numbered serial module, `5000` for the next, and so on.

- Default: `Downstairs:4999,Upstairs:5000`
- Format: `Name1:Port1,Name2:Port2,...`
- Example: `Living Room:4999,Bedroom:5000`

The number of zones per controller is fixed at four (the Simplese is a 4-zone unit). If you only have one Simplese, set this to a single entry: `Downstairs:4999`.

## Notes

- The protocol requires a 50 ms gap between commands. The node server enforces this automatically.
- After poweron, the Simplese emits about four seconds of non-control characters. The node server ignores them.
- The Simplese firmware < 1.02 (the Upstairs unit) uses `*Z0xG1`/`*Z0xG0` for source group on/off; firmware >= 1.02 uses `*Z0xGRPON`/`*Z0xGRPOFF`. The node server detects firmware at startup and routes correctly.
