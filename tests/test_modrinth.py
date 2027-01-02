#!/usr/bin/python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Looking for mods on Modrinth. With MCOS_REAL_MODRINTH=1 also on the real one."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("MCOS_LOCAL_AI_HOME", tempfile.mkdtemp())
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from mcos_local_ai import assistant, modrinth  # noqa: E402


def mod(slug, about, versions=("1.21.11", "26.4"), loaders=("fabric",)):
    return {"slug": slug, "title": slug.replace("-", " ").title(), "description": about, "project_type": "mod", "downloads": 2_154_238,
            "categories": ["utility", *loaders], "versions": list(versions)}


MODS = [mod("fancy-toasts", "Changes the toast look"), mod("toast-control", "Removes toast notifications", ("1.20.1",), ("forge",)),
        mod("no-popup", "No popup for recipes")]


class Modrinth(unittest.TestCase):
    def setUp(self):
        self.asked = []
        p = mock.patch.object(modrinth, "_get", self.get)
        p.start()
        self.addCleanup(p.stop)
        self.a = assistant.Assistant(lambda req: None, auto=True)

    def get(self, path, **args):
        self.asked.append((path, args))
        if path == "search":
            need = [f[0].split(":", 1) for f in json.loads(args.get("facets", "[]"))]
            return {"hits": [m for m in MODS if all(w in f"{m['slug']} {m['description']}".lower() for w in args["query"].lower().split())
                             and all(v in m["versions"] if k == "versions" else v in m["categories"] if k == "categories" else True
                                     for k, v in need)]}
        if path == "project/toast-control":
            return {**MODS[1], "id": "AAA", "loaders": ["forge"], "game_versions": ["1.20.1"], "client_side": "required",
                    "server_side": "unsupported", "license": {"id": "MIT"},
                    "body": "<center>![x](https://a.org/x.png)</center>\n\n\n\nChoose which toasts to hide."}
        if path == "project/AAA/version":
            if "1.20.1" not in args.get("game_versions", "1.20.1"):
                return []
            return [{"version_number": n, "version_type": t, "date_published": "2026-01-02T03", "loaders": ["forge"], "game_versions": ["1.20.1"],
                     "files": [{"primary": True, "url": f"https://cdn.modrinth.com/{n}.jar"}],
                     "dependencies": [{"project_id": "P", "dependency_type": "required"}]} for n, t in (("2-beta", "beta"), ("1", "release"))]
        if path == "projects":
            return [{"title": "Placebo", "project_type": "mod", "slug": "placebo"}]
        return None

    def test_a_whole_question_still_finds_something(self):
        """Modrinth itself wants every word to be there."""
        text, bad = self.a.run("modrinth_search", {"words": "disable these toast popups"})
        self.assertFalse(bad)
        for slug in ("fancy-toasts", "toast-control", "no-popup"):
            self.assertIn(f"https://modrinth.com/mod/{slug}", text)
        self.assertIn("2.2 million downloads", text)

    def test_version_and_loader(self):
        text, _ = self.a.run("modrinth_search", {"words": "toast", "version": "Minecraft 1.21.11", "loader": "Fabric"})
        self.assertIn("fancy-toasts", text)
        self.assertNotIn("toast-control", text)
        self.assertIn("only for other versions", self.a.run("modrinth_search", {"words": "toast", "version": "1.8.9"})[0])
        self.assertIn("found nothing", self.a.run("modrinth_search", {"words": "zebra"})[0])

    def test_one_project(self):
        for name in ("Toast Control", "toast-control", "https://modrinth.com/mod/toast-control/versions"):
            text, bad = self.a.run("modrinth_project", {"name": name, "version": "1.20.1", "loader": "forge"})
            self.assertFalse(bad, text)
            for x in ("https://cdn.modrinth.com/1.jar", "Placebo (https://modrinth.com/mod/placebo)", "Choose which toasts to hide.",
                      "On a server: not for there"):
                self.assertIn(x, text)
            self.assertNotIn("center", text)
        self.assertIn("There is no file for Minecraft 26.4", self.a.run("modrinth_project", {"name": "toast-control", "version": "26.4"})[0])
        self.assertTrue(self.a.run("modrinth_project", {"name": "zebra"})[1])

    def test_no_internet(self):
        with mock.patch.object(modrinth, "_get", side_effect=modrinth.Problem("Modrinth can't be reached.")):
            self.assertEqual(self.a.run("modrinth_search", {"words": "toast"}), ("That didn't work: Modrinth can't be reached.", True))

    def test_a_private_chat_has_none_of_it(self):
        self.a.private = True
        self.assertTrue(self.a.run("modrinth_search", {"words": "toast"})[1])
        self.assertEqual(self.asked, [])


@unittest.skipUnless(os.environ.get("MCOS_REAL_MODRINTH"), "only when asked: needs the internet")
class Real(unittest.TestCase):
    def test_the_real_one(self):
        text = modrinth.search("disable these toast popups", version="1.21.11", loader="fabric")
        print(text)
        self.assertIn("toast", text.lower())
        facts, body = modrinth.project("sodium", "1.21.11", "fabric")
        print(facts)
        self.assertRegex(facts, r"https://cdn\.modrinth\.com/\S+\.jar")
        self.assertGreater(len(body), 200)


if __name__ == "__main__":
    unittest.main()
