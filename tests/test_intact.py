# SPDX-License-Identifier: GPL-3.0-or-later
"""Packages and programs that can't be opened are found: what an AI made on Jan 2, and good ones next to it."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from mcos_local_ai import assistant, finished, intact, vm  # noqa: E402

INFO = "pkgname = game\npkgver = 1.0-1\narch = any\n"
GAME = """import javax.swing.*;
public class Game {
    static class Inner { int n = 3; }
    public static void main(String[] a) throws Exception {
        Runnable r = new Runnable() { public void run() { System.out.println(new Inner().n); } };
        r.run();
        LINE
    }
}"""


class Intact(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.d = d.name
        crashed = mock.patch.object(intact, "CRASHED", os.path.join(self.d, "crashed.json"))
        crashed.start()
        self.addCleanup(crashed.stop)

    def put(self, name, text):
        p = os.path.join(self.d, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode())
        return p

    def arch(self, name, *what):
        out = os.path.join(self.d, name + ".pkg.tar.gz")
        subprocess.run(["tar", "-C", os.path.join(self.d, name), "-czf", out, *what], check=True)
        return intact.problem(out)

    @unittest.skipUnless(sys.platform == "linux", "the safe computer is a Linux one")
    def test_arch(self):
        self.put("a/usr/bin/game", "#!/bin/sh\nexec java -jar /usr/share/game/game.jar\n")
        self.assertIn("no .PKGINFO", self.arch("a", "."))
        self.put("a/.PKGINFO", INFO)
        self.assertIn("no .PKGINFO", self.arch("a", "."), "pacman doesn't know ./.PKGINFO")
        self.assertIn("starts /usr/share/game/game.jar, but", self.arch("a", ".PKGINFO", "usr"))
        self.put("a/usr/bin/game", '#!/bin/sh\nexec java -jar "$HOME/x/usr/a.jar"\n')
        self.assertEqual(self.arch("a", ".PKGINFO", "usr"), "")
        self.put("a/.PKGINFO", "pkgname = game\n")
        self.assertIn("no pkgver and no arch", self.arch("a", ".PKGINFO", "usr"))
        self.assertIn("damaged", intact.problem(self.put("b.pkg.tar.gz", "nothing")))

    def test_others(self):
        for name in ("a.rpm", "a.exe", "a.msi", "a.deb", "a.dmg", "a.apk", "a.AppImage", "a.jar", "a.zip"):
            self.assertTrue(intact.problem(self.put(name, "a text, nothing else")), name)
        self.assertEqual(intact.problem(self.put("good.exe", b"MZ and more")), "")
        self.assertEqual(intact.problem(self.put("notes.txt", "x")), "")
        self.assertEqual(intact.problem(os.path.join(self.d, "gone.deb")), "")

    @unittest.skipUnless(shutil.which("dpkg-deb"), "no dpkg")
    def test_deb(self):
        self.put("d/DEBIAN/control", "Package: game\nVersion: 1\nArchitecture: all\nMaintainer: a <a@b>\nDescription: x\n")
        subprocess.run(["dpkg-deb", "-b", "d", "d.deb"], cwd=self.d, check=True, capture_output=True)
        self.assertEqual(intact.problem(os.path.join(self.d, "d.deb")), "")

    def jar(self, line, *classes):
        self.put("Game.java", GAME.replace("LINE", line))
        subprocess.run(["javac", "-d", "classes", "Game.java"], cwd=self.d, check=True, capture_output=True)
        subprocess.run(["jar", "cfe", "game.jar", "Game", "-C", "classes", *(classes or ["."])], cwd=self.d, check=True, capture_output=True)
        return os.path.join(self.d, "game.jar")

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("javac"), "no Java")
    def test_jar(self):
        self.assertIn("aren't in it: Game$1, Game$Inner.", intact.problem(self.jar("", "Game.class")))
        good = self.jar("")
        self.assertEqual(intact.main(["--start", good]), {})
        self.assertIn("crashed:\nException in thread", intact.main(["--start", self.jar("Object o = null; o.hashCode();")])[good])
        self.assertIn("crashed", intact.main([good])[good], "it's still known later, without starting it again")
        with mock.patch.object(vm, "WORK", self.d), mock.patch.object(finished, "_look", lambda which: intact.main([good])):
            self.assertEqual(list(finished.broken([good, "/home/me/Desktop/game.jar", "/home/me/Desktop/other.jar"])), ["/home/me/Desktop/game.jar", good])
        older = shutil.copy2(good, os.path.join(self.d, "older.jar"))
        self.assertIn("crashed", intact.main(["--start", older])[older])
        self.assertEqual(intact.main(["--start", older, self.jar("")]), {}, "only the one that was started now")
        self.assertEqual(list(intact.main([older, good])), [older])
        self.assertEqual(intact.main([self.jar("Object o = null; o.hashCode();")]), {}, "it's only started when asked to")
        if shutil.which("xvfb-run") and shutil.which("xdotool"):
            # one that only crashes when a key is pressed
            self.assertIn("IllegalStateException", str(intact.main(["--start", self.jar("""JFrame f = new JFrame(); f.setSize(1200, 700);
                f.addKeyListener(new java.awt.event.KeyAdapter() { public void keyPressed(java.awt.event.KeyEvent e) { throw new IllegalStateException(); } });
                f.setVisible(true);""")])))
        # a program that only wants something typed in, or a word behind it, isn't broken
        self.assertEqual(intact.main(["--start", self.jar("new java.util.Scanner(System.in).nextLine();")]), {})
        self.assertEqual(intact.main(["--start", self.jar("System.out.println(a[0]);")]), {})
        # mods and libraries have nothing to start
        with zipfile.ZipFile(os.path.join(self.d, "mod.jar"), "w") as z:
            z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")
        self.assertEqual(intact.main(["--start", os.path.join(self.d, "mod.jar")]), {})

    @unittest.skipUnless(sys.platform == "linux", "the safe computer is a Linux one")
    def test_the_ai_is_told_at_once(self):
        """The script really runs, the way the safe computer gets it."""
        self.put("trex/usr/bin/trex", "x")
        a = assistant.Assistant(lambda r: None, auto=True)
        a.safe = True

        def command(c, *more):
            subprocess.run(["bash", "-c", c], cwd=self.d, check=True)
            return 0, ""

        def quick(script, most=15):
            return subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout
        with mock.patch.object(a, "start_safe", lambda: None), mock.patch.object(vm, "run", command), \
                mock.patch.object(vm, "WORK", self.d), mock.patch.object(vm, "_quick", quick):
            text, bad = a.do_safe_computer({"command": "tar -C trex -czf 'my trex-1-1-any.pkg.tar.gz' ."})
            self.assertTrue(bad)
            self.assertIn("no .PKGINFO", text)
            self.assertIn("call make_package", text)
            p = os.path.join(self.d, "my trex-1-1-any.pkg.tar.gz")
            self.assertEqual(list(finished.broken([p])), [p])
            os.remove(p)
            self.assertEqual(a.do_safe_computer({"command": "ls >/dev/null # a.jar"}), ("exit code 0\n", False))


if __name__ == "__main__":
    unittest.main()
