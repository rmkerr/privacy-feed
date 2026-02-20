from __future__ import annotations

from .base import HTMLAdapter


class CPPAAdapter(HTMLAdapter):
    name = "cppa"
    article_selectors = [
        ".newsroom-list article",
        ".wp-block-post",
        ".news-item",
        "article",
        "li",
    ]
