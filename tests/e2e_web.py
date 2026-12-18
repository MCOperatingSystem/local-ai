#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The coding helpers' web tools against the real web (CI): a search finds Python's docs and
the page reads as text."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import web  # noqa: E402

out = web.run("web_search", {"query": "python json module documentation"})
print(out[:1500])
assert "docs.python.org" in out, out
page = web.run("open_page", {"url": "https://docs.python.org/3/library/json.html"})
print(page[:600])
assert "json.dumps" in page and "<div" not in page, page[:600]
print("web ok")
