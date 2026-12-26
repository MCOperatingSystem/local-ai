# SPDX-License-Identifier: GPL-3.0-or-later
"""Talking in the window: dictating into the message box, having an answer read aloud, and talking
back and forth without touching anything. voice.py does the hearing and speaking."""

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QMessageBox

from . import voice
from .widgets import NAME, background

QUIET = 25                    # seconds without a word that end a hands-free talk


class Talking(QObject):
    """state: "" (nothing), "listening", "writing" (turning it into text), "thinking" (the AI works,
    hands-free) or "speaking"."""
    changed = pyqtSignal()
    heard_level = pyqtSignal(float)

    def __init__(self, win):
        super().__init__(win)
        self.win, self.state, self.free = win, "", False
        self.turn = 0                     # what's still running from before doesn't count
        self.job, self.text, self.part = None, "", None

    # --- the download --------------------------------------------------------------------------

    def ready(self, then):
        """Runs then, after the one download it needs. They're asked first: it's big."""
        if voice.ready():
            return then()
        if self.job:
            return self.win.note(f"{self.text}…")
        if QMessageBox.question(self.win, NAME, f"To talk, MCOS AI has to download {voice.GB} GB once. After that it all "
                                "happens on this PC. Download it now?") == QMessageBox.StandardButton.Yes:
            self.download(then)

    def download(self, then=None):
        if self.job:
            return
        self.text, self.part = "Downloading what's needed to talk", None

        def progress(p):
            self.text, self.part = p
            self.win.note(self.text + ("…" if self.part is None else f": {self.part:.0%}"))
            self.changed.emit()

        def end(why=""):
            self.job = None
            self.win.note(why)
            self.changed.emit()

        def done(_):
            end("" if voice.ready() else "The download was stopped.")
            if voice.ready() and then:
                then()
        self.job = background(lambda w: voice.install(lambda t, p: w.progress.emit((t, p)), lambda: w.stop), done, end,
                              progress)
        self.changed.emit()

    def stop_download(self):
        if self.job:
            self.job.stop = True

    # --- talking -----------------------------------------------------------------------------------

    def go(self, state):
        self.state = state
        self.changed.emit()

    def end(self):
        """Stops whatever it does now."""
        self.turn += 1
        self.free = False
        if self.state:
            self.go("")

    def dictate(self):
        """The microphone button: starts, and the second time turns what was said into text."""
        if self.state == "listening" and not self.free:
            self.stopped = True
            return
        if self.state:
            return self.end()
        self.ready(lambda: self.listen(False))

    def hands_free(self):
        self.end()

        def go():
            self.free = True
            self.listen(True)
        self.ready(go)

    def listen(self, by_itself):
        self.turn += 1
        turn, self.stopped = self.turn, False
        self.go("listening")
        background(lambda w: voice.warm(), failed=lambda e: None)       # it's loaded by the time they're done

        def work(w):
            sound = voice.record(lambda: self.stopped or turn != self.turn, lambda x: self.heard_level.emit(x), by_itself,
                                 nothing=QUIET if by_itself else None)
            if turn != self.turn:
                return None
            w.progress.emit("writing")
            return voice.hear(sound) if sound else ""

        def done(text):
            if turn != self.turn or text is None:
                return
            if not self.free:
                self.go("")
                if text:
                    self.win.composer.dictated(text)
                return
            if not text:                  # nobody said anything any more
                return self.end()
            self.go("thinking")
            if not self.win.send(text, []):
                self.end()

        self.run(turn, work, done, lambda _: turn == self.turn and self.go("writing"))

    def run(self, turn, work, done, progress=None):
        def failed(why):
            if turn == self.turn:
                self.end()
                self.win.note(why)
        background(work, done, failed, progress)

    def answered(self, text):
        """The AI is done. text: its answer, or None when something went wrong."""
        if not self.free:
            return
        if text is None:
            return self.end()
        self.speak(text)

    def speak(self, text):
        """Reads something aloud; hands-free, it listens again afterwards."""
        self.turn += 1
        turn = self.turn
        self.go("speaking")

        def done(_):
            if turn == self.turn:
                self.listen(True) if self.free else self.go("")
        self.run(turn, lambda w: voice.speak(text, lambda: turn != self.turn), done)

    def read(self, text):
        """The button under an answer."""
        if self.state == "speaking":
            return self.end()
        self.end()
        self.ready(lambda: self.speak(text))
