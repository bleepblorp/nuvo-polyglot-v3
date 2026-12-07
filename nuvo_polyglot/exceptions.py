"""Project-level exceptions."""


class NuvoError(Exception):
    """Base for all nuvo-polyglot errors."""


class TransportError(NuvoError):
    """Unrecoverable transport problem (socket closed, connect failed)."""
