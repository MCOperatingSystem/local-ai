# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes the finished packages of a project for the system it runs on. builds.py sends this file to GitHub's
computers, so it needs nothing else: python3 packer.py linux|arch|deb|windows|mac|android [file with bash commands]

Java, Python, Rust, Go, CMake and Electron projects are found out by themselves, for anything else there are the
commands. Everything ends up in the folder "made": .deb, .rpm and an Arch package for Linux, a .zip with the .exe for Windows, a
.dmg for Mac, an .apk for Android. arch and deb make only that one: the AI's safe computer has no tools for the others."""

import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import zipfile

OUT, TMP = os.path.abspath("made"), os.path.abspath(".mcos-pack")
SKIP = {".git", "node_modules", "target", "build", ".gradle", "dist", "out", "bin", ".venv", "venv", "made", ".mcos-pack", "test", "tests"}
KEEP = (".deb", ".rpm", ".exe", ".msi", ".dmg", ".pkg", ".apk", ".aab", ".appimage", ".zip", ".jar", ".whl", ".pkg.tar.zst")
EXE = ".exe" if os.name == "nt" else ""


class No(Exception):
    """Why it doesn't work, for the AI."""


def run(*argv, cwd=None, env=None):
    print("+ " + " ".join(argv), flush=True)
    tool = shutil.which(argv[0]) or argv[0]       # (npm and gradle are .cmd files on Windows)
    if subprocess.run([tool, *argv[1:]], cwd=cwd, env={**os.environ, **(env or {})}).returncode:
        raise No(f"{os.path.basename(argv[0])} failed, see above")


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def files(*endings):
    for top, dirs, names in os.walk("."):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        for n in sorted(names):
            if n.endswith(endings):
                yield os.path.relpath(os.path.join(top, n), ".")


def title():
    """A name for the program that every system takes."""
    said = re.search(r"rootProject\.name\s*=\s*[\"']([^\"']+)", read("settings.gradle") + read("settings.gradle.kts"))
    name = os.environ.get("MCOS_NAME") or said and said[1] or os.path.basename(os.getcwd())
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-") or "program"


def version():
    for f in ("build.gradle", "build.gradle.kts", "gradle.properties", "pyproject.toml", "Cargo.toml", "package.json"):
        if m := re.search(r"^\s*\"?version\"?\s*[=:]?\s*[\"']?(\d+(?:\.\d+){0,2})\b", read(f), re.M):
            v = (m[1].split(".") + ["0", "0"])[:3]
            return ".".join(v) if v[0] != "0" else "1." + ".".join(v[1:])      # (a Mac wants more than 0 in front)
    return "1.0.0"


WINDOW = ("libxtst", "libxi", "libxrender", "alsa-lib", "freetype2", "harfbuzz", "fontconfig", "ttf-font")      # what Java needs on Arch to open one


# --- a program that's a folder with something to start in it ------------------------------------------------

def zipped(folder, name):
    with zipfile.ZipFile(os.path.join(OUT, name + ".zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for top, _, names in os.walk(folder):
            for n in names:
                p = os.path.join(top, n)
                z.write(p, os.path.relpath(p, os.path.dirname(folder)))


def pack(target, folder, start, window):
    """folder: all of the program. start: the file in it that's started. window: it has one."""
    name = title()
    low, v = name.lower(), version()
    if target == "windows":
        return zipped(folder, name + "-windows")
    if target == "mac":
        run("ditto", "-c", "-k", "--keepParent", folder, os.path.join(OUT, name + "-mac.zip"))
        return None
    root = os.path.join(TMP, "root")
    shutil.copytree(folder, f"{root}/opt/{low}", symlinks=True)
    os.makedirs(f"{root}/usr/bin")
    os.makedirs(f"{root}/usr/share/applications")
    os.symlink(f"/opt/{low}/{start}", f"{root}/usr/bin/{low}")
    with open(f"{root}/usr/share/applications/{low}.desktop", "w") as f:
        f.write(f"[Desktop Entry]\nType=Application\nName={name}\nExec=/usr/bin/{low}\nTerminal={'false' if window else 'true'}\nCategories=Utility;\n")
    arm = os.uname().machine == "aarch64"
    if target in ("linux", "arch"):
        arch_package(root, low, v, name, window)
    if target in ("linux", "deb"):
        os.makedirs(f"{root}/DEBIAN")
        with open(f"{root}/DEBIAN/control", "w") as f:
            f.write(f"Package: {low}\nVersion: {v}\nArchitecture: {'arm64' if arm else 'amd64'}\nMaintainer: {low} <nobody@localhost>\nDescription: {name}\n")
        run("dpkg-deb", "--root-owner-group", "-b", root, f"{OUT}/{low}_{v}.deb")
        shutil.rmtree(f"{root}/DEBIAN")
    if target != "linux":
        return None
    spec = os.path.join(TMP, "it.spec")
    with open(spec, "w") as f:
        f.write(f"Name: {low}\nVersion: {v}\nRelease: 1\nSummary: {name}\nLicense: Unknown\nAutoReqProv: no\n%global __os_install_post %{{nil}}\n"
                f"%global debug_package %{{nil}}\n%description\n{name}\n%install\ncp -a {shlex.quote(root)}/. %{{buildroot}}/\n"
                f"%files\n/opt/{low}\n/usr/bin/{low}\n/usr/share/applications/{low}.desktop\n")
    run("rpmbuild", "-bb", "--define", f"_rpmdir {OUT}", "--define", f"_topdir {TMP}/rpm", "--define", "_build_name_fmt %%{NAME}-%%{VERSION}.%%{ARCH}.rpm", spec)
    return None


def arch_package(root, low, v, name, window):
    """(pacman only reads what's called ".PKGINFO", not "./.PKGINFO", and it has to be the first)"""
    size = sum(os.lstat(os.path.join(top, n)).st_size for top, _, names in os.walk(root) for n in names)
    cpu = os.uname().machine
    with open(f"{root}/.PKGINFO", "w") as f:
        f.write(f"pkgname = {low}\npkgbase = {low}\npkgver = {v}-1\npkgdesc = {name}\nbuilddate = {int(time.time())}\npackager = {low}\n"
                f"size = {size}\narch = {cpu}\n" + "".join(f"depend = {d}\n" for d in WINDOW if window))
    run("tar", "--zstd", "--owner=0", "--group=0", "--numeric-owner", "-C", root, "-cf", f"{OUT}/{low}-{v}-1-{cpu}.pkg.tar.zst", ".PKGINFO", "opt", "usr")
    os.remove(f"{root}/.PKGINFO")


def binaries(target, found, window=False):
    """Programs a compiler made: the biggest is the one that's started."""
    found = [f for f in found if os.path.isfile(f)]
    if not found:
        raise No("the build made no program to start")
    folder = os.path.join(TMP, title())
    os.makedirs(folder, exist_ok=True)
    for f in found:
        shutil.copy2(f, folder)
    pack(target, folder, os.path.basename(max(found, key=os.path.getsize)), window)


# --- Java ------------------------------------------------------------------------------------------------------

MAIN = re.compile(r"\bstatic\s+(?:final\s+)?void\s+main\s*\(")


def mains():
    """[(folder of the sources, its class, the file)] of what could be started, the likeliest first."""
    out = []
    for f in files(".java"):
        text = read(f)
        if not MAIN.search(text) or "import android." in text:
            continue
        package = m[1] if (m := re.search(r"^\s*package\s+([\w.]+)\s*;", text, re.M)) else ""
        root = os.path.dirname(f)
        for part in reversed(package.split(".") if package else []):
            root = os.path.dirname(root) if os.path.basename(root) == part else root
        out.append((root or ".", (package + "." if package else "") + os.path.basename(f)[:-5], f))
    return sorted(out, key=lambda x: (bool(re.search(r"test|demo|example", x[1], re.I)), x[2].count(os.sep), x[2]))


def jar_main(jar):
    try:
        with zipfile.ZipFile(jar) as z:
            m = re.search(rb"^Main-Class:\s*(\S+)", z.read("META-INF/MANIFEST.MF"), re.M)
            return m and m[1].decode()
    except (KeyError, OSError, zipfile.BadZipFile):
        return None


def compiled():
    """(jar, its main class) from the plain sources."""
    why = "there's no class with a main method"
    for root, name, f in mains():
        classes = os.path.join(TMP, "classes")
        shutil.rmtree(classes, ignore_errors=True)
        os.makedirs(classes)
        try:
            run("javac", "-encoding", "UTF-8", "-sourcepath", root, "-d", classes, f)
        except No:
            why = f"{f} doesn't compile, see above"
            continue
        for extra in (root, "resources", "assets", "res", "src/main/resources"):
            for top, dirs, names in os.walk(extra):
                dirs[:] = [d for d in dirs if d not in SKIP]
                for n in names:
                    if n.lower().endswith((".png", ".jpg", ".gif", ".wav", ".ogg", ".txt", ".json", ".ttf", ".properties", ".css", ".fxml")):
                        to = os.path.join(classes, os.path.relpath(os.path.join(top, n), extra))
                        os.makedirs(os.path.dirname(to), exist_ok=True)
                        shutil.copy2(os.path.join(top, n), to)
        jar = os.path.join(TMP, "app.jar")
        run("jar", "--create", "--file", jar, "--main-class", name, "-C", classes, ".")
        return jar, name
    raise No(why)


def java(target):
    jar = None
    built = os.path.exists("pom.xml") or any(os.path.exists(f) for f in ("build.gradle", "build.gradle.kts"))
    if built:
        try:
            if os.path.exists("pom.xml"):
                run("mvn", "-B", "-q", "package")
            else:
                gradle("build")
            jars = [j for f in ("target", "build/libs", "*/build/libs", "*/target") for j in glob.glob(f + "/*.jar") if jar_main(j)]
            jar = max(jars, key=os.path.getsize, default=None)
            if not jar:
                print("Its build makes no .jar that can be started (Main-Class is missing). Trying the plain sources.", flush=True)
        except No as e:
            print(f"The project's own build doesn't work ({e}). Trying the plain sources.", flush=True)
    jar, main = (jar, jar_main(jar)) if jar else compiled()
    folder = os.path.join(TMP, "input")
    os.makedirs(folder)
    shutil.copy2(jar, os.path.join(folder, "app.jar"))
    name = title()
    shutil.copy2(jar, os.path.join(OUT, name + ".jar"))

    def jpackage(kind, *more, to=OUT):
        run("jpackage", "--type", kind, "--input", folder, "--main-jar", "app.jar", "--main-class", main, "--name", name,
            "--app-version", version(), "--dest", to, *more)
    if target == "windows":
        jpackage("app-image", to=TMP)
        zipped(os.path.join(TMP, name), name + "-windows")
    elif target == "mac":
        jpackage("dmg")
    else:
        # (jpackage's own .deb and .rpm only install where the menus and libraries are like on the computer that made them)
        jpackage("app-image", to=TMP)
        pack(target, os.path.join(TMP, name), f"bin/{name}", bool(re.search(r"\b(javax\.swing|java\.awt|javafx|lwjgl)\b", "".join(read(f) for f in files(".java")))))


def gradle(what):
    own = "gradlew.bat" if os.name == "nt" else "gradlew"
    if os.path.exists(own) and os.path.exists("gradle/wrapper/gradle-wrapper.jar"):
        if os.name != "nt":
            os.chmod(own, 0o755)
        run(os.path.abspath(own), what)
    else:
        run("gradle", what)


def android(target):
    if not any("com.android.application" in read(f) or "android-application" in read(f) for f in files(".gradle", ".kts", ".toml")):
        raise No("this project has no Android app in it. Android can't run a Java program with Swing or AWT windows: it needs an app of its own, "
                 "a Gradle project with the plugin com.android.application, an AndroidManifest.xml and an Activity that draws the game on a View")
    gradle("assembleDebug")
    found = glob.glob("**/build/outputs/apk/**/*.apk", recursive=True)
    if not found:
        raise No("the build made no .apk")
    for f in found:
        shutil.copy2(f, os.path.join(OUT, title() + ("" if len(found) == 1 else "-" + os.path.basename(f)[:-4]) + ".apk"))


# --- everything else --------------------------------------------------------------------------------------------

def python(target):
    here = [f for f in files(".py") if not re.search(r"(^|/|\\)(setup|conftest|test_\w*)\.py$", f)]
    here.sort(key=lambda f: (os.path.basename(f) not in ("main.py", "__main__.py", "app.py", "game.py"), f.count(os.sep), "__main__" not in read(f), f))
    if not here:
        raise No("there's no Python program in it")
    text = "".join(read(f) for f in here)
    window = bool(re.search(r"^\s*(?:import|from)\s+(tkinter|pygame|PyQt|PySide|kivy|arcade|pyglet|wx)", text, re.M))
    run(sys.executable, "-m", "venv", os.path.join(TMP, "venv"))
    py = os.path.join(TMP, "venv", "Scripts" if os.name == "nt" else "bin", "python" + EXE)
    run(py, "-m", "pip", "install", "-q", "pyinstaller", *(["-r", "requirements.txt"] if os.path.exists("requirements.txt") else []))
    run(py, "-m", "PyInstaller", "--noconfirm", "--name", title(), *(["--windowed"] if window else []), "--distpath", os.path.join(TMP, "dist"),
        "--workpath", os.path.join(TMP, "work"), "--specpath", TMP, os.path.abspath(here[0]))
    app = os.path.join(TMP, "dist", title() + ".app")
    pack(target, app if target == "mac" and os.path.isdir(app) else os.path.join(TMP, "dist", title()), title(), window)


def rust(target):
    run("cargo", "build", "--release")
    binaries(target, programs("target/release"))


def go(target):
    os.makedirs(os.path.join(TMP, "go"), exist_ok=True)
    run("go", "build", "-o", os.path.join(TMP, "go") + os.sep, "./...")
    binaries(target, programs(os.path.join(TMP, "go")))


def cmake(target):
    run("cmake", "-S", ".", "-B", "build-mcos", "-DCMAKE_BUILD_TYPE=Release")
    run("cmake", "--build", "build-mcos", "--config", "Release")
    binaries(target, [p for f in ("build-mcos", "build-mcos/Release", "build-mcos/bin", "build-mcos/bin/Release", "build-mcos/src", "build-mcos/src/Release")
                      for p in programs(f)])


def programs(folder):
    """What can be started right in a folder."""
    if not os.path.isdir(folder):
        return []
    found = [os.path.join(folder, n) for n in sorted(os.listdir(folder))]
    return [p for p in found if os.path.isfile(p) and (p.endswith(".exe") if EXE else os.access(p, os.X_OK) and "." not in os.path.basename(p))]


def electron(target):
    run("npm", "install")
    if "build" in (json.loads(read("package.json")).get("scripts") or {}):
        run("npm", "run", "build")
    how = {"linux": ["--linux", "deb", "rpm"], "arch": ["--linux", "dir"], "deb": ["--linux", "deb"], "windows": ["--win"], "mac": ["--mac", "dmg"]}[target]
    run("npx", "--yes", "electron-builder", *how, "--publish", "never", env={"CSC_IDENTITY_AUTO_DISCOVERY": "false"})
    if target == "arch":
        folder = next(iter(glob.glob("dist/linux*-unpacked")), "")
        names = [os.path.basename(p) for p in sorted(programs(folder), key=os.path.getsize) if "chrome" not in p]
        if not names:
            raise No("the build made no program to start")
        return pack(target, folder, names[-1], True)
    collect(0)


def collect(since):
    """Copies the packages that commands made to "made"."""
    for top, dirs, names in os.walk("."):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "made", ".mcos-pack", ".gradle", "win-unpacked", "linux-unpacked")]
        for n in names:
            p = os.path.join(top, n)
            if n.lower().endswith(KEEP) and not n.startswith("gradle-wrapper") and os.path.getmtime(p) >= since:
                shutil.copy2(p, os.path.join(OUT, n))


def main(target, commands=""):
    shutil.rmtree(TMP, ignore_errors=True)
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(TMP)
    os.makedirs(OUT)
    if commands:
        began = time.time() - 1
        run("bash", "-e", commands)
        collect(began)
    elif target == "android":
        android(target)
    elif os.path.exists("package.json"):
        if '"electron"' not in read("package.json"):
            raise No("this is a Node.js project without Electron, so there's no program to package. Say the commands that make one")
        electron(target)
    elif os.path.exists("Cargo.toml"):
        rust(target)
    elif os.path.exists("go.mod"):
        go(target)
    elif os.path.exists("CMakeLists.txt"):
        cmake(target)
    elif os.path.exists("pom.xml") or glob.glob("build.gradle*") or mains():
        java(target)
    elif next(files(".py"), None):
        python(target)
    else:
        raise No("it isn't clear how this project is built. Say the commands")
    shutil.rmtree(TMP, ignore_errors=True)
    made = sorted(os.listdir(OUT))
    if not made:
        raise No("it built, but there's no finished package")
    print("Made: " + ", ".join(made))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:3])
    except No as no:
        print(f"error: {no}.", flush=True)
        sys.exit(1)
