from __future__ import annotations

from .base import HTMLAdapter
from .cppa import CPPAAdapter
from .fpf_blog import FPFBlogAdapter
from .ireland_dpc import IrelandDPCAdapter
from .pipc_korea import PIPCKoreaAdapter


ADAPTERS = {
    "base": HTMLAdapter,
    "cppa": CPPAAdapter,
    "fpf_blog": FPFBlogAdapter,
    "ireland_dpc": IrelandDPCAdapter,
    "pipc_korea": PIPCKoreaAdapter,
}


def get_adapter(name: str | None) -> HTMLAdapter:
    adapter_cls = ADAPTERS.get(name or "base", HTMLAdapter)
    return adapter_cls()
