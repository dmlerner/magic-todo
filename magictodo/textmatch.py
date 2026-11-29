"""Regex search mode (todo z83k), the Python half of web2/src/lib/regex.ts.

A query that starts with "/" is one regular expression, not words: `/clean (toilet|sink)s?/`. The
closing slash is optional; case is ignored; a pattern that doesn't compile matches nothing. Used by
the filter language (query.py `/re/` terms, so `todo list --filter`) and the chat search (chatsearch.py,
`todo chat --search`). Python's `re` and JavaScript's RegExp agree on everything ordinary.
"""
from __future__ import annotations

import functools
import re


def is_regex_query(q: str) -> bool:
    return (q or "").lstrip().startswith("/")


def regex_source(q: str) -> str:
    """The pattern inside the slashes: without the leading "/" and one closing "/"."""
    s = (q or "").strip()[1:]
    return s[:-1] if s.endswith("/") and not s.endswith("\\/") else s


@functools.lru_cache(maxsize=256)
def compile_regex(src: str) -> re.Pattern | str:
    """The compiled pattern (case-insensitive), or the error message when it doesn't compile."""
    try:
        return re.compile(src, re.I)
    except re.error as e:
        return str(e)


def query_regex(q: str) -> re.Pattern | str | None:
    """Regex mode for `q`: None for plain words, else the pattern, or the error string when it's bad.
    An empty pattern ("/" or "//") compiles to one that matches everything."""
    if not is_regex_query(q):
        return None
    return compile_regex(regex_source(q))
