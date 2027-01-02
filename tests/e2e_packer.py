# SPDX-License-Identifier: GPL-3.0-or-later
"""packer.py for real, on the system this runs on: a small Java game with a window next to a broken Gradle project, like
the one a person's AI left behind, becomes a package, and the program in the package is started."""

import glob
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
from mcos_local_ai import intact  # noqa: E402

PACKER = os.path.join(HERE, "..", "src", "mcos_local_ai", "packer.py")
GAME = """import javax.swing.*;
import java.nio.file.*;
public class Game {
    public static void main(String[] args) {
        SwingUtilities.invokeLater(() -> {
            JFrame f = new JFrame("Game");
            f.add(new Field());
            f.setSize(400, 300);
            f.setVisible(true);
            new Timer(1500, e -> {
                try { Files.writeString(Path.of(System.getenv("STARTED")), f.isShowing() ? "showing" : "hidden"); } catch (Exception x) { x.printStackTrace(); }
                System.exit(0);
            }).start();
        });
    }
}
"""


def put(name, text):
    os.makedirs(os.path.dirname(name) or ".", exist_ok=True)
    with open(name, "w") as f:
        f.write(text)


def start(program):
    """Whether its window came up."""
    sign = os.path.abspath("started.txt")
    subprocess.run([program], env={**os.environ, "STARTED": sign}, timeout=120)
    time.sleep(1)
    with open(sign) as f:
        assert f.read() == "showing", "no window"
    print("It starts:", program)


def main(target):
    os.chdir(tempfile.mkdtemp())
    os.mkdir("game")
    os.chdir("game")
    put("src/Game.java", GAME)
    put("src/Field.java", "class Field extends javax.swing.JPanel {}")
    put("core/src/main/java/a/Big.java", "package a; import com.badlogic.gdx.Game; public class Big extends Game {}")
    put("settings.gradle", 'rootProject.name = "tiny-game"\n')
    put("build.gradle", "buildscript { dependencies { classpath 'no.such:thing:1' } }\n")
    subprocess.run([sys.executable, PACKER, target], check=True)
    print(os.listdir("made"))
    assert not (bad := intact.problems(glob.glob("made/*"))), bad
    if target == "windows":
        subprocess.run(["tar", "-xf", "made/tiny-game-windows.zip"], check=True)
        start(os.path.abspath("tiny-game/tiny-game.exe"))
    elif target == "mac":
        subprocess.run(["hdiutil", "attach", "-mountpoint", "/tmp/tiny", *glob.glob("made/*.dmg")], check=True)
        start("/tmp/tiny/tiny-game.app/Contents/MacOS/tiny-game")
    else:
        assert glob.glob("made/*.rpm")
        arch = glob.glob("made/*.pkg.tar.zst")
        assert subprocess.run(["tar", "-tf", *arch], capture_output=True, text=True).stdout.startswith(".PKGINFO\n")
        if shutil.which("docker"):
            # pacman itself takes it, and the program is where it should be
            subprocess.run(["docker", "run", "--rm", "-v", f"{os.path.abspath('made')}:/made:ro", "archlinux", "sh", "-c",
                            "pacman -Syu --noconfirm && pacman -U --noconfirm /made/*.pkg.tar.zst && test -x /usr/bin/tiny-game && pacman -Qk tiny-game"], check=True)
        subprocess.run(["sudo", "apt-get", "install", "-y", "-q", *(os.path.abspath(p) for p in glob.glob("made/*.deb"))], check=True)
        start("/usr/bin/tiny-game")
    # another language, with the packages made by packer.py itself
    os.makedirs("../hello")
    os.chdir("../hello")
    put("main.py", 'if __name__ == "__main__":\n    print("hello")\n')
    subprocess.run([sys.executable, PACKER, target], check=True)
    print(os.listdir("made"))
    assert not (bad := intact.problems(glob.glob("made/*"))), bad
    if target == "linux":
        subprocess.run(["sudo", "apt-get", "install", "-y", "-q", *(os.path.abspath(p) for p in glob.glob("made/*.deb"))], check=True)
        assert subprocess.run(["hello"], capture_output=True, text=True).stdout == "hello\n"
        subprocess.run(["rpm", "-qpl", *glob.glob("made/*.rpm")], check=True)


if __name__ == "__main__":
    main(sys.argv[1])
