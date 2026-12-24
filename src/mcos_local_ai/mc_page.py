# SPDX-License-Identifier: GPL-3.0-or-later
"""Local AI's Minecraft AI page: the mode, start and stop, the node editor (what the AI sees,
which keys and mouse buttons it may use, how many points things are worth) and the brains.

The AI Control mod in the game is only a link: it sends what the game shows and presses the
keys this page lets the AI press (see mc_link.py).
"""

import math
import os
import time

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout,
                             QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton,
                             QSplitter, QVBoxLayout, QWidget)

from . import brain, mc_graph
from .mc_graph import AI, INPUT, OUTPUT, REWARD

COLORS = {INPUT: QColor(90, 143, 90), AI: QColor(60, 111, 181), OUTPUT: QColor(192, 138, 62),
          REWARD: QColor(122, 95, 176)}
WIRE = {INPUT: QColor(110, 200, 110), REWARD: QColor(150, 115, 215), AI: QColor(70, 130, 220)}
NODE_W, AI_W, HEADER, ROW, DOT = 170, 160, 20, 20, 5


class NodeEditor(QWidget):
    """Works like Audio Nodes: drag a node to move it (and everything selected), drag from a
    dot to wire it (drop on empty space to add a node that fits), drag an input's wire off to
    move it, left-drag the background to select, middle-drag (or Space + drag) to move around,
    scroll to zoom, right click for more, Delete removes the selection."""
    changed = pyqtSignal()

    def __init__(self, graph, ai_text=lambda: ""):
        super().__init__()
        self.graph = graph
        self.ai_text = ai_text
        self.zoom, self.pan = 1.0, QPointF(0, 0)
        self.selection = set()
        self.drag = None            # ("move", start world, {id: (x, y)}), ("wire", node, pos),
        #                             ("pan", start screen, start pan), ("box", start, now)
        self.space = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumHeight(320)
        self.centered = False

    # --- geometry (world units) ---------------------------------------------------------

    def width_of(self, n):
        return AI_W if n.type.kind == AI else NODE_W

    def rect(self, n):
        h = HEADER + (2 * ROW if n.type.kind == AI else ROW)
        return QRectF(n.x, n.y, self.width_of(n), h)

    def out_dot(self, n):
        """Where wires leave n, or None."""
        if n.type.kind == OUTPUT:
            return None
        r = self.rect(n)
        return QPointF(r.right(), r.top() + HEADER / 2 + (ROW if n.type.kind == AI else 0))

    def in_dot(self, n, port=0):
        if n.type.kind == AI:
            r = self.rect(n)
            return QPointF(r.left(), r.top() + HEADER + (port + 0.5) * ROW)
        if n.type.kind == OUTPUT:
            r = self.rect(n)
            return QPointF(r.left(), r.top() + HEADER / 2)
        return None

    def minus_plus(self, n):
        r = self.rect(n)
        y = r.top() + HEADER + 3
        return QRectF(r.left() + 5, y, 14, ROW - 6), QRectF(r.right() - 19, y, 14, ROW - 6)

    def to_world(self, p):
        return QPointF((p.x() - self.pan.x()) / self.zoom, (p.y() - self.pan.y()) / self.zoom)

    def to_screen(self, p):
        return QPointF(p.x() * self.zoom + self.pan.x(), p.y() * self.zoom + self.pan.y())

    def node_at(self, w):
        for n in reversed(self.graph.nodes):
            if self.rect(n).adjusted(-DOT, 0, DOT, 0).contains(w):
                return n
        return None

    def out_dot_at(self, w):
        for n in reversed(self.graph.nodes):
            d = self.out_dot(n)
            if d is not None and (d - w).manhattanLength() <= DOT * 2.2:
                return n
        return None

    def in_dot_at(self, w):
        for n in reversed(self.graph.nodes):
            for port in ((0, 1) if n.type.kind == AI else (0,)):
                d = self.in_dot(n, port)
                if d is not None and (d - w).manhattanLength() <= DOT * 2.2:
                    return n, port
        return None, None

    def wire_path(self, a, b):
        p = QPainterPath(a)
        dx = max(40.0, abs(b.x() - a.x()) / 2)
        p.cubicTo(QPointF(a.x() + dx, a.y()), QPointF(b.x() - dx, b.y()), b)
        return p

    def link_at(self, w):
        from PyQt6.QtGui import QPainterPathStroker
        st = QPainterPathStroker()
        st.setWidth(8 / self.zoom)
        for link in self.graph.links:
            a, b = self.graph.get(link[0]), self.graph.get(link[1])
            if a and b and st.createStroke(self.wire_path(self.out_dot(a),
                                                          self.in_dot(b, link[2]))).contains(w):
                return link
        return None

    def center(self):
        if not self.graph.nodes or self.width() < 50:
            return
        xs = [n.x for n in self.graph.nodes] + [n.x + self.width_of(n) for n in self.graph.nodes]
        ys = [n.y for n in self.graph.nodes] + [self.rect(n).bottom() for n in self.graph.nodes]
        bw, bh = max(xs) - min(xs) + 60, max(ys) - min(ys) + 60
        self.zoom = max(0.4, min(1.4, min(self.width() / bw, self.height() / bh)))
        self.pan = QPointF(self.width() / 2 - (min(xs) + max(xs)) / 2 * self.zoom,
                           self.height() / 2 - (min(ys) + max(ys)) / 2 * self.zoom)
        self.update()

    def resizeEvent(self, e):
        if not self.centered and self.width() > 50:
            self.centered = True
            self.center()
        super().resizeEvent(e)

    # --- painting -----------------------------------------------------------------------

    def paintEvent(self, _):
        g = QPainter(self)
        g.setRenderHint(QPainter.RenderHint.Antialiasing)
        g.fillRect(self.rect_all(), QColor(28, 28, 34))
        step = 24 * self.zoom
        if step >= 8:
            g.setPen(QPen(QColor(60, 60, 70), 1.5))
            x0, y0 = self.pan.x() % step, self.pan.y() % step
            y = y0
            while y < self.height():
                x = x0
                while x < self.width():
                    g.drawPoint(QPointF(x, y))
                    x += step
                y += step
        g.translate(self.pan)
        g.scale(self.zoom, self.zoom)
        for f, t, port in self.graph.links:
            a, b = self.graph.get(f), self.graph.get(t)
            if a and b:
                g.setPen(QPen(WIRE[a.type.kind], 2.2))
                g.setBrush(Qt.BrushStyle.NoBrush)
                g.drawPath(self.wire_path(self.out_dot(a), self.in_dot(b, port)))
        if self.drag and self.drag[0] == "wire":
            n, pos = self.drag[1], self.drag[2]
            g.setPen(QPen(WIRE[n.type.kind], 2, Qt.PenStyle.DashLine))
            g.drawPath(self.wire_path(self.out_dot(n), pos))
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        g.setFont(font)
        for n in self.graph.nodes:
            self.paint_node(g, n)
        if self.drag and self.drag[0] == "box":
            g.setPen(QPen(QColor(120, 170, 255), 1 / self.zoom, Qt.PenStyle.DashLine))
            g.setBrush(QColor(120, 170, 255, 30))
            g.drawRect(QRectF(self.drag[1], self.drag[2]).normalized())
        g.end()

    def rect_all(self):
        return QRectF(0, 0, self.width(), self.height())

    def paint_node(self, g, n):
        r = self.rect(n)
        kind = n.type.kind
        g.setPen(QPen(QColor(255, 255, 255) if n.id in self.selection else QColor(20, 20, 24),
                      1.6 if n.id in self.selection else 1))
        g.setBrush(QColor(52, 54, 62))
        g.drawRect(r)
        g.fillRect(QRectF(r.left(), r.top(), r.width(), HEADER), COLORS[kind])
        g.setPen(QColor(245, 245, 245))
        g.drawText(QRectF(r.left() + 6, r.top(), r.width() - 12, HEADER),
                   Qt.AlignmentFlag.AlignVCenter, n.type.label)
        body = QRectF(r.left() + 6, r.top() + HEADER, r.width() - 12, ROW)
        g.setPen(QColor(150, 150, 160))
        if kind == REWARD:
            minus, plus = self.minus_plus(n)
            for box, ch in ((minus, "−"), (plus, "+")):
                g.setPen(QColor(110, 110, 120))
                g.setBrush(QColor(40, 40, 46))
                g.drawRect(box)
                g.setPen(QColor(230, 230, 230))
                g.drawText(box, Qt.AlignmentFlag.AlignCenter, ch)
            g.setPen(QColor(120, 220, 120) if n.points > 0 else
                     QColor(235, 90, 90) if n.points < 0 else QColor(170, 170, 170))
            g.drawText(QRectF(minus.right() + 4, body.top(), plus.left() - minus.right() - 8, ROW),
                       Qt.AlignmentFlag.AlignVCenter,
                       f"{'+' if n.points > 0 else ''}{n.points} points")
        elif kind == AI:
            g.setPen(QColor(200, 200, 210))
            g.drawText(QRectF(r.left() + 10, r.top() + HEADER, 60, ROW),
                       Qt.AlignmentFlag.AlignVCenter, "See")
            g.drawText(QRectF(r.left() + 10, r.top() + HEADER + ROW, 60, ROW),
                       Qt.AlignmentFlag.AlignVCenter, "Score")
            g.drawText(QRectF(r.right() - 40, r.top() + HEADER, 32, ROW),
                       Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "Do")
            g.setPen(QColor(120, 200, 120))
            g.drawText(QRectF(r.left() + 6, r.bottom() + 2, r.width() + 80, ROW),
                       Qt.AlignmentFlag.AlignVCenter, self.ai_text())
        else:
            g.drawText(body, Qt.AlignmentFlag.AlignVCenter, n.type.key)
        if self.out_dot(n) is not None:
            self.dot(g, self.out_dot(n), WIRE[kind])
        if kind == AI:
            self.dot(g, self.in_dot(n, 0), WIRE[INPUT])
            self.dot(g, self.in_dot(n, 1), WIRE[REWARD])
        elif kind == OUTPUT:
            self.dot(g, self.in_dot(n), WIRE[AI])

    @staticmethod
    def dot(g, p, col):
        g.setPen(QPen(QColor(20, 20, 24), 1))
        g.setBrush(col)
        g.drawRect(QRectF(p.x() - DOT / 1.4, p.y() - DOT / 1.4, DOT * 1.4, DOT * 1.4))

    # --- mouse and keys -----------------------------------------------------------------

    def mousePressEvent(self, e):
        self.setFocus()
        w = self.to_world(e.position())
        mods = e.modifiers()
        if e.button() == Qt.MouseButton.MiddleButton or (
                e.button() == Qt.MouseButton.LeftButton and self.space):
            self.drag = ("pan", e.position(), QPointF(self.pan))
            return
        if e.button() == Qt.MouseButton.RightButton:
            return self.menu(w, e.globalPosition().toPoint())
        if e.button() != Qt.MouseButton.LeftButton:
            return
        n = self.out_dot_at(w)
        if n is not None:
            self.drag = ("wire", n, w)
            return self.update()
        inn, port = self.in_dot_at(w)
        if inn is not None:
            wired = [ln for ln in self.graph.links if ln[1] == inn.id and ln[2] == port]
            if wired:            # grab the last wire off this input and move it
                ln = wired[-1]
                self.graph.unlink(ln)
                self.drag = ("wire", self.graph.get(ln[0]), w)
                self.changed.emit()
                return self.update()
        n = self.node_at(w)
        if n is None:
            if not mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
                self.selection.clear()
            self.drag = ("box", w, w)
            return self.update()
        if n.type.kind == REWARD:
            minus, plus = self.minus_plus(n)
            step = 10 if mods & Qt.KeyboardModifier.ShiftModifier else 1
            if minus.contains(w) or plus.contains(w):
                self.set_points(n, n.points + (step if plus.contains(w) else -step))
                return
        if mods & Qt.KeyboardModifier.ControlModifier:
            self.selection ^= {n.id}
            return self.update()
        if n.id not in self.selection:
            self.selection = {n.id}
        # brought to the front
        self.graph.nodes.remove(n)
        self.graph.nodes.append(n)
        self.drag = ("move", w, {i: (self.graph.get(i).x, self.graph.get(i).y)
                                 for i in self.selection if self.graph.get(i)})
        self.update()

    def mouseMoveEvent(self, e):
        if not self.drag:
            w = self.to_world(e.position())
            n = self.node_at(w)
            self.setToolTip(n.type.description if n else "")
            return
        w = self.to_world(e.position())
        kind = self.drag[0]
        if kind == "pan":
            self.pan = self.drag[2] + (e.position() - self.drag[1])
        elif kind == "move":
            d = w - self.drag[1]
            for i, (x, y) in self.drag[2].items():
                n = self.graph.get(i)
                if n:
                    n.x, n.y = round(x + d.x()), round(y + d.y())
        elif kind == "wire":
            self.drag = ("wire", self.drag[1], w)
        elif kind == "box":
            self.drag = ("box", self.drag[1], w)
            box = QRectF(self.drag[1], w).normalized()
            self.selection |= {n.id for n in self.graph.nodes if box.intersects(self.rect(n))}
        self.update()

    def mouseReleaseEvent(self, e):
        drag, self.drag = self.drag, None
        if not drag:
            return
        if drag[0] == "move":
            if any((self.graph.get(i).x, self.graph.get(i).y) != xy
                   for i, xy in drag[2].items() if self.graph.get(i)):
                self.changed.emit()
        elif drag[0] == "wire":
            src, w = drag[1], self.to_world(e.position())
            inn, _ = self.in_dot_at(w)
            target = inn or self.node_at(w)
            if target is not None and target is not src:
                if self.graph.connect(src, target):
                    self.changed.emit()
            elif target is None:
                self.offer_nodes(src, w, e.globalPosition().toPoint())
        self.update()

    def wheelEvent(self, e):
        w = self.to_world(e.position())
        n = self.node_at(w)
        steps = e.angleDelta().y() / 120
        if n is not None and n.type.kind == REWARD and steps:
            mult = 10 if e.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1
            self.set_points(n, n.points + int(math.copysign(mult, steps)))
            return
        if not steps:
            return
        z = max(0.3, min(2.5, self.zoom * (1.15 ** steps)))
        self.pan = e.position() - QPointF(w.x() * z, w.y() * z)
        self.zoom = z
        self.update()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self.space = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif e.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_selection()
        elif e.key() == Qt.Key.Key_A and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.selection = {n.id for n in self.graph.nodes}
            self.update()
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self.space = False
            self.unsetCursor()
        super().keyReleaseEvent(e)

    # --- changes ------------------------------------------------------------------------

    def set_points(self, n, value):
        n.points = max(-1000, min(1000, value))
        self.changed.emit()
        self.update()

    def delete_selection(self):
        gone = [self.graph.get(i) for i in self.selection]
        for n in gone:
            if n is not None:
                self.graph.remove(n)
        self.selection = {n.id for n in gone if n is not None and n.type.kind == AI}
        if gone:
            self.changed.emit()
        self.update()

    def add_node(self, tid, w, wire_from=None):
        n = self.graph.add(tid, round(w.x()), round(w.y() - HEADER / 2))
        if wire_from is not None:
            self.graph.connect(wire_from, n)
        else:
            ai = self.graph.ai()
            # a new node comes wired to the AI, since only wired nodes count
            if n.type.kind != AI:
                self.graph.connect(n, ai) if n.type.kind != OUTPUT else self.graph.connect(ai, n)
        self.selection = {n.id}
        self.changed.emit()
        self.update()

    def add_menu(self, menu, w, wire_from=None):
        groups = ((INPUT, "What the AI sees"), (OUTPUT, "What the AI may do"),
                  (REWARD, "Points"))
        for kind, title in groups:
            types = [t for t in mc_graph.TYPES if t.kind == kind]
            if wire_from is not None:
                types = [t for t in types if mc_graph.Graph.port_for(
                    wire_from, mc_graph.Node(0, t.id, 0, 0)) >= 0 or mc_graph.Graph.port_for(
                    mc_graph.Node(0, t.id, 0, 0), wire_from) >= 0]
            if not types:
                continue
            sub = menu.addMenu(title)
            for t in types:
                a = sub.addAction(t.label)
                a.setToolTip(t.description)
                a.triggered.connect(lambda _=False, tid=t.id: self.add_node(tid, w, wire_from))
        return menu

    def offer_nodes(self, src, w, where):
        """A wire dropped on empty space: add a node that fits, wired to it."""
        menu = QMenu(self)
        self.add_menu(menu, w, src)
        if menu.actions():
            menu.exec(where)

    def menu(self, w, where):
        menu = QMenu(self)
        n = self.node_at(w)
        link = self.link_at(w) if n is None else None
        if link is not None:
            menu.addAction("Remove connection", lambda: (self.graph.unlink(link),
                                                         self.changed.emit(), self.update()))
        elif n is not None:
            if n.id not in self.selection:
                self.selection = {n.id}
                self.update()

            def disconnect():
                self.graph.links = [ln for ln in self.graph.links
                                    if n.id not in ln[:2]]
                self.changed.emit()
                self.update()
            menu.addAction("Disconnect", disconnect)
            if n.type.kind != AI:
                menu.addAction("Duplicate", lambda: self.add_node(
                    n.type.id, QPointF(n.x + 20, n.y + 20 + HEADER / 2)))
                menu.addAction("Remove", self.delete_selection)
        else:
            self.add_menu(menu.addMenu("Add node"), w)
            menu.addSeparator()
            menu.addAction("Fit everything in view", self.center)
            menu.addAction("Back to the starting setup…", self.reset)
        menu.exec(where)

    def reset(self):
        if QMessageBox.question(self, "Local AI", "Put back the starting setup? Your nodes and "
                                "points are replaced.") != QMessageBox.StandardButton.Yes:
            return
        fresh = mc_graph.Graph.defaults()
        self.graph.nodes, self.graph.links, self.graph.next_id = \
            fresh.nodes, fresh.links, fresh.next_id
        self.selection.clear()
        self.changed.emit()
        self.center()


class BrainPanel(QWidget):
    """The brains: empty models that learn from points. Several can be kept; the one picked
    here is the one Minecraft uses. Also the leader (Qwen) switch."""

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel("Brain:"))
        self.pick = QComboBox()
        self.pick.setMinimumWidth(200)
        self.pick.activated.connect(self.picked)
        row.addWidget(self.pick)
        for text, slot, icon in (("New empty brain…", self.new, "list-add"),
                                 ("Rename…", self.rename, "edit-rename"),
                                 ("Delete…", self.delete, "edit-delete"),
                                 ("Export…", self.export, "document-export"),
                                 ("Import…", self.import_, "document-import")):
            b = QPushButton(text)
            b.setIcon(QIcon.fromTheme(icon))
            b.clicked.connect(slot)
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.leader = QCheckBox("Let a ready-made AI (Qwen) lead: it reads the game chat, talks "
                                "like a normal player, and calls the right bot (fight, farm, "
                                "fish, mine...)")
        self.leader.setToolTip(
            "Each bot is its own small brain that only learns its job, and waits on the disk "
            "until it's called. The first time, Local AI downloads Qwen (about 1.4 to 2.6 GB). "
            "Turned off, one brain does everything.")
        self.leader.setChecked(brain.leader_on())
        self.leader.toggled.connect(self.leader_toggled)
        lay.addWidget(self.leader)
        self.stats = QLabel("")
        self.stats.setProperty("muted", True)
        self.stats.setWordWrap(True)
        lay.addWidget(self.stats)
        self.note = QLabel("")
        self.note.setProperty("muted", True)
        self.note.setWordWrap(True)
        lay.addWidget(self.note)
        self.fill()

    def say(self, text):
        self.note.setText(text)

    def fill(self):
        cur = brain.active()
        self.pick.clear()
        for bid, name in brain.brains():
            self.pick.addItem(name, bid)
        self.pick.setCurrentIndex(max(0, self.pick.findData(cur)))
        self.refresh()

    def picked(self, i):
        bid = self.pick.itemData(i)
        if bid and bid != brain.active():
            brain.set_active(bid)
            self.say(f"Now using \"{self.pick.itemText(i)}\" (from the next start).")
        self.refresh()

    def leader_toggled(self, on):
        brain.set_leader(on)
        self.say("The leader picks the bots from the next start." if on else
                 "No leader: one brain does everything from the next start.")

    def refresh(self):
        from . import mc_team
        path = brain.brain_path()
        bots = [b for b in mc_team.bots_on_disk(path) if b != "general"]
        i = brain.info(path)
        text = ("This brain is empty: it hasn't learned anything yet." if not i else
                f"Learned from {i.get('steps', 0):,} steps ({i.get('watched', 0):,} watched), "
                f"{i.get('points', 0):g} points, {i.get('updates', 0):,} training rounds, "
                f"{i.get('hidden')} neurons per layer.")
        if bots:
            text += " Bots that learned something: " + ", ".join(bots) + "."
        self.stats.setText(text)

    def ask_name(self, title, text=""):
        name, ok = QInputDialog.getText(self, title, "Name:", text=text)
        return name.strip() if ok and name.strip() else None

    def new(self):
        name = self.ask_name("New empty brain", f"Brain {len(brain.brains()) + 1}")
        if name:
            brain.create(name)
            self.fill()
            self.say(f"Made a new empty brain \"{self.pick.currentText()}\" and picked it. "
                     "The others are kept.")

    def rename(self):
        name = self.ask_name("Rename brain", self.pick.currentText())
        if name:
            brain.rename(brain.active(), name)
            self.fill()
            self.say(f"Renamed to \"{self.pick.currentText()}\".")

    def delete(self):
        name = self.pick.currentText()
        if QMessageBox.question(self, "Local AI", f"Delete the brain \"{name}\" and everything "
                                "it learned? (Export it first if you want to keep a copy.)") \
                != QMessageBox.StandardButton.Yes:
            return
        brain.delete(brain.active())
        self.fill()
        self.say(f"Deleted \"{name}\". Now using \"{self.pick.currentText()}\".")

    def export(self):
        from . import mc_team
        if not mc_team.bots_on_disk(brain.brain_path()):
            return QMessageBox.information(self, "Local AI", "This brain hasn't learned anything "
                                           "yet, so there's nothing to export.")
        safe = "".join(c if c.isalnum() or c in "-_ " else "_" for c in self.pick.currentText())
        dest, _ = QFileDialog.getSaveFileName(
            self, "Export brain", os.path.expanduser(f"~/{safe or 'brain'}.zip"),
            "Local AI brain with its bots (*.zip)")
        if dest:
            dest = dest if dest.endswith(".zip") else dest + ".zip"
            try:
                brain.export_brain(brain.active(), dest)
            except OSError as e:
                return QMessageBox.warning(self, "Local AI", f"Couldn't save there: {e.strerror}")
            self.say(f"Exported (with all its bots) to {dest}.")

    def import_(self):
        src, _ = QFileDialog.getOpenFileName(self, "Import brain", os.path.expanduser("~"),
                                             "Local AI brain (*.zip *.npz)")
        if not src:
            return
        name = self.ask_name("Name the imported brain",
                             os.path.splitext(os.path.basename(src))[0])
        if not name:
            return
        try:
            brain.import_brain(src, name)
        except brain.BadBrain as e:
            return QMessageBox.warning(self, "Local AI", str(e))
        except OSError as e:
            return QMessageBox.warning(self, "Local AI", f"Couldn't read that file: {e.strerror}")
        self.fill()
        self.say(f"Imported \"{self.pick.currentText()}\" and picked it.")


class MinecraftPage(QWidget):
    """Minecraft AI: everything about the AI that plays Minecraft. The game only needs the
    AI Control mod, which links the keyboard, the mouse and what the game shows."""

    def __init__(self):
        super().__init__()
        s = mc_graph.load_setup()
        self.graph = s["graph"]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 16, 24, 16)
        title = QLabel("Minecraft AI")
        title.setProperty("title", True)
        lay.addWidget(title)
        intro = QLabel("An empty AI that learns Minecraft from points. Set up here what it sees, "
                       "which keys and mouse buttons it may use and what earns or loses points. "
                       "In the game, the AI Control mod only links the keyboard and mouse (the "
                       "MC OS launcher installs it). Press J in the game to start or stop too.")
        intro.setWordWrap(True)
        intro.setProperty("muted", True)
        lay.addWidget(intro)

        row = QHBoxLayout()
        row.addWidget(QLabel("Mode:"))
        self.mode = QComboBox()
        for key, text in mc_graph.MODES.items():
            self.mode.addItem(text, key)
        self.mode.setItemData(0, "The AI presses your keys and moves your mouse.",
                              Qt.ItemDataRole.ToolTipRole)
        self.mode.setItemData(1, "The AI plays its own player next to you (singleplayer or a "
                                 "world you opened to LAN).", Qt.ItemDataRole.ToolTipRole)
        self.mode.setItemData(2, "You play; the AI learns from what you do and the points that "
                                 "follow (it doesn't just copy you).", Qt.ItemDataRole.ToolTipRole)
        self.mode.setCurrentIndex(max(0, self.mode.findData(s["mode"])))
        self.mode.activated.connect(self.mode_picked)
        row.addWidget(self.mode)
        self.bot_label = QLabel("Bot name:")
        row.addWidget(self.bot_label)
        self.bot_name = QLineEdit(s["bot_name"])
        self.bot_name.setMaxLength(16)
        self.bot_name.setFixedWidth(120)
        self.bot_name.editingFinished.connect(
            lambda: mc_graph.save_setup(bot_name=self.bot_name.text().strip() or "AI"))
        row.addWidget(self.bot_name)
        self.go = QPushButton("Start")
        self.go.setProperty("primary", True)
        self.go.clicked.connect(self.toggle)
        row.addWidget(self.go)
        row.addStretch(1)
        lay.addLayout(row)

        card = QFrame()
        card.setProperty("card", True)
        cl = QVBoxLayout(card)
        self.live = QLabel("")
        self.live.setWordWrap(True)
        cl.addWidget(self.live)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        self.detail.setProperty("muted", True)
        cl.addWidget(self.detail)
        lay.addWidget(card)

        split = QSplitter(Qt.Orientation.Vertical)
        holder = QWidget()
        hl = QVBoxLayout(holder)
        hl.setContentsMargins(0, 0, 0, 0)
        help_ = QLabel("Drag from a dot to wire it, drag nodes to move them, right click to add "
                       "or remove, scroll to zoom, middle-drag (or hold Space) to move around. "
                       "Click − and + on point nodes (Shift: steps of 10). Only wired nodes count.")
        help_.setWordWrap(True)
        help_.setProperty("muted", True)
        hl.addWidget(help_)
        self.editor = NodeEditor(self.graph, self.ai_text)
        self.editor.changed.connect(self.save_graph)
        hl.addWidget(self.editor, 1)
        split.addWidget(holder)
        self.brains = BrainPanel()
        split.addWidget(self.brains)
        split.setStretchFactor(0, 1)
        lay.addWidget(split, 1)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh()

    def ai_text(self):
        name = dict(brain.brains()).get(brain.active(), "Minecraft brain")
        return f"Local AI ready: {name}"

    def save_graph(self):
        mc_graph.save_setup(graph=self.graph)
        self.refresh()

    def mode_picked(self, _):
        mc_graph.save_setup(mode=self.mode.currentData())
        self.refresh()

    def toggle(self):
        s = mc_graph.load_setup()
        if s["running"]:
            mc_graph.save_setup(running=False)
        else:
            s["graph"] = self.graph
            s["mode"] = self.mode.currentData()
            why = mc_graph.problems(s)
            if why:
                return QMessageBox.information(self, "Local AI", why)
            mc_graph.save_setup(running=True, mode=s["mode"], graph=self.graph)
        self.refresh()

    def refresh(self):
        s = mc_graph.load_setup()
        bot = self.mode.currentData() == "bot"
        self.bot_label.setVisible(bot)
        self.bot_name.setVisible(bot)
        running = s["running"]
        self.go.setText("Stop" if running else "Start")
        self.go.setProperty("primary", not running)
        self.go.setProperty("danger", running)
        self.go.style().unpolish(self.go)
        self.go.style().polish(self.go)
        self.mode.setEnabled(not running)
        st = mc_graph.read_state() or {}
        linked = time.time() - float(st.get("t") or 0) < 3
        if not linked:
            self.live.setText("⚪ Minecraft isn't linked. Start Minecraft with the AI Control mod "
                              "(the MC OS launcher adds it) and open a world." +
                              (" The AI starts as soon as it's linked." if running else ""))
        elif not st.get("world"):
            self.live.setText(f"🟡 Minecraft {st.get('mc', '')} is linked. Open a world.")
        elif st.get("control", "off") != "off":
            what = mc_graph.MODES.get(st["control"], st["control"])
            self.live.setText(f"🟢 {what}: score {round(st.get('score') or 0)}" +
                              (f", the {st['skill']} bot plays" if st.get("skill") else ""))
        else:
            self.live.setText(f"🟢 Minecraft {st.get('mc', '')} is linked. Press Start (or J in "
                              "the game).")
        bits = []
        if st.get("problem") and not running:
            bits.append("Stopped: " + st["problem"])
        if linked and st.get("reason"):
            bits.append("Leader: " + st["reason"])
        if linked and st.get("status"):
            bits.append("Leader: " + st["status"])
        why = mc_graph.problems({**s, "graph": self.graph, "mode": self.mode.currentData()})
        if why:
            bits.append(why)
        self.detail.setText("\n".join(bits))
        self.detail.setVisible(bool(bits))
        self.brains.refresh()
        self.editor.update()

    def shutdown(self):
        self.timer.stop()
