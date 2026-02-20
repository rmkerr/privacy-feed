from __future__ import annotations

from .base import HTMLAdapter
from .cppa import CPPAAdapter
from .ireland_dpc import IrelandDPCAdapter


ADAPTERS = {
    "base": HTMLAdapter,
    "cppa": CPPAAdapter,
    "ireland_dpc": IrelandDPCAdapter,
}


def get_adapter(name: str | None) -> HTMLAdapter:
    adapter_cls = ADAPTERS.get(name or "base", HTMLAdapter)
    return adapter_cls()
