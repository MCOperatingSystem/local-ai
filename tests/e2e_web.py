#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Searching and reading on the real web (CI), in the AI's own browser: a search finds Python's docs and
the page reads as text. Needs a screen: xvfb-run python3 tests/e2e_web.py"""

import os
import sys
import tempfile
import time

os.environ["MCOS_LOCAL_AI_HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from mcos_local_ai import own_browser, web  # noqa: E402

web.through = own_browser.fetch

for url, key, post in web.ENGINES:        # which engines answer from here (for the log)
    one = list(web.ENGINES)
    web.ENGINES[:] = [(url, key, post)]
    try:
        print(url, "->", web.search("python json module documentation")[:2])
    except Exception as e:  # noqa: BLE001
        print(url, "-> failed:", e)
    web.ENGINES[:] = one
out = web.run("web_search", {"query": "python json module documentation"})
print(out[:1500])
assert "docs.python.org" in out, out
page = web.run("open_page", {"url": "https://docs.python.org/3/library/json.html"})
print(page[:600])
assert "json.dumps" in page and "<div" not in page, page[:600]
read = web.read_results(web.search("python json module documentation"), "python json dumps", 1500)
print([(u, len(t)) for u, t in read])
assert read and all(200 < len(t) < 1700 for _, t in read), read
for i in range(4):                        # (a search engine sometimes refuses the second of two quick searches)
    found = web.search("number of refugees worldwide", un=True)
    print([u for _, u, _ in found], flush=True)
    assert web.is_un(found[0][1]), found
    if any("un.org" in u for _, u, _ in found):
        break
    time.sleep(20)
else:
    raise AssertionError("nothing from un.org")
print("web ok")
