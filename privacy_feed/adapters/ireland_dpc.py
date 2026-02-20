from __future__ import annotations

from .base import HTMLAdapter


class IrelandDPCAdapter(HTMLAdapter):
    name = "ireland_dpc"
    article_selectors = [
        ".view-content .views-row",
        ".news-item",
        ".press-release-item",
        "article",
        "li",
    ]
