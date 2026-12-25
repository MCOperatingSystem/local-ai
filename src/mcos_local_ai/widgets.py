# SPDX-License-Identifier: GPL-3.0-or-later
"""Small pieces every page of the MCOS AI window is made of."""

from PyQt6.QtCore import Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QToolButton,
                             QVBoxLayout, QWidget)

NAME = "MCOS AI"
WIDTH = 760                       # the conversation's column


def lab(text, name="", wrap=True):
    x = QLabel(text)
    x.setTextFormat(Qt.TextFormat.PlainText)
    x.setObjectName(name)
    x.setWordWrap(wrap)
    return x


def btn(text, slot, look="", tip=""):
    b = QPushButton(text)
    b.setProperty("look", look)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if tip:
        b.setToolTip(tip)
    b.clicked.connect(lambda: slot())
    return b


def tool(text, slot=None, name="small", tip=""):
    b = QToolButton()
    b.setText(text)
    b.setObjectName(name)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if tip:
        b.setToolTip(tip)
        b.setAccessibleName(tip)
    if slot:
        b.clicked.connect(lambda: slot())
    return b


def box(name="card", margin=14, spacing=8):
    f = QFrame()
    f.setObjectName(name)
    lay = QVBoxLayout(f)
    lay.setContentsMargins(margin, margin, margin, margin)
    lay.setSpacing(spacing)
    return f, lay


def row(*widgets, stretch=None):
    lay = QHBoxLayout()
    lay.setSpacing(8)
    for i, w in enumerate(widgets):
        lay.addWidget(w, 1 if stretch == i else 0)
    if stretch is None:
        lay.addStretch(1)
    return lay


def later(ms, owner, fn):
    """fn after a moment, unless owner is gone by then."""
    t = QTimer(owner)
    t.setSingleShot(True)
    t.timeout.connect(fn)
    t.timeout.connect(t.deleteLater)
    t.start(ms)


def open_link(url):
    """Only websites and mail: an answer must not be able to start anything else."""
    url = QUrl(url)
    if url.scheme() in ("http", "https", "mailto"):
        QDesktopServices.openUrl(url)


def clear(lay):
    while lay.count():
        it = lay.takeAt(0)
        if it.widget():
            it.widget().hide()
            it.widget().deleteLater()
        elif it.layout():
            clear(it.layout())


class Job(QThread):
    """Runs fn(job) in the background so the window never freezes."""
    progress = pyqtSignal(object)
    failed = pyqtSignal(str)
    done = pyqtSignal(object)

    def __init__(self, fn):
        super().__init__()
        self.fn, self.stop = fn, False

    def run(self):
        try:
            self.done.emit(self.fn(self))
        except Exception as e:  # noqa: BLE001 — shown to the person
            self.failed.emit(str(e) or e.__class__.__name__)


_jobs = set()


def background(fn, done=None, failed=None, progress=None):
    w = Job(fn)
    for sig, cb in ((w.done, done), (w.failed, failed), (w.progress, progress)):
        if cb:
            sig.connect(cb)
    _jobs.add(w)
    w.finished.connect(lambda: _jobs.discard(w))
    w.start()
    return w


class Page(QScrollArea):
    """A page with a readable column in the middle."""

    def __init__(self, width=WIDTH):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("page")
        outer = QHBoxLayout(page)
        outer.setContentsMargins(24, 28, 24, 24)
        col = QWidget()
        col.setMaximumWidth(width)
        self.lay = QVBoxLayout(col)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(14)
        outer.addStretch(1)
        outer.addWidget(col, 100)
        outer.addStretch(1)
        self.setWidget(page)
