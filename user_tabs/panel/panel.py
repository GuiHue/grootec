"""PANEL page: the Siemens panel as a picture, with everything the real one shows. Its keys can be pressed here.

The picture shows what components/panel_mux.comp sees: a key lights up whether it is pressed at the machine or on
this page. The page itself decides nothing. It sends the held keys (panel.virt-lo, panel.virt-hi) and a counter that
changes all the time (panel.beat). panel-mux treats the keys like real ones, with the same locks. When the page is
closed or Probe Basic hangs, the counter stands still and panel-mux releases the keys.

Pins: lib/panel_postgui.hal. Description: docs/PANEL.md
"""

import math
import time

from qtpy.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from qtpy.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient
from qtpy.QtWidgets import QVBoxLayout, QWidget

from qtpyvcp import hal

from groot_widgets import AMBER, GREEN, GREY, RED, PinWidget

# The drawing uses its own units and is scaled to the page
WIDTH, HEIGHT = 1810.0, 650.0
KEY_W, KEY_H = 66.0, 50.0

BEAT_MS = 100     # panel-mux releases the keys after 300 ms without a change
MIN_HOLD = 0.06   # s, a very short tap still has to reach the realtime side

CAP = {"cream": "#d9d5bf", "grey": "#a3a5a0", "yellow": "#f3ebb8", "blue": "#d3e2f1", "green_paper": "#dbe8da",
       "orange": "#f7cc3c", "red": "#c8302f", "green": "#3fa877"}
INK = "#33352f"
PRESSED = "#35c6ff"

LEFT_X = (458, 536, 618)
MIDDLE_X = (736, 814, 892)
RIGHT_X = (1006, 1082, 1158)
ROWS = (102, 180, 258, 336, 414)


def _keys():
    """key number: (x, y, cap color, text or name of the symbol)"""
    keys = {}
    for i, name in enumerate(("@jog", "@repos", "@ref", "@teach", "@inc.[ . ]", "@inc.1", "@mda", "@inc.10", "@inc.100",
                              "@auto", "@inc.1000", "@inc.10000")):
        keys[1 + i] = (LEFT_X[i % 3], ROWS[i // 3], "cream" if i % 3 == 0 or i == 0 else "grey", name)
    for i, (color, name) in enumerate((("red", "@reset"), ("cream", "@single"), ("red", "@stop"), ("green", "@start"))):
        keys[13 + i] = (((376,) + LEFT_X)[i], ROWS[4], color, name)
    for i, (color, text) in enumerate((
            ("yellow", "MEASURE\nTOOL"), ("yellow", "RELEASE\nTOOL"), ("yellow", "M6"),
            ("yellow", "STORE\nTOOL"), ("yellow", "GET\nTOOL"), ("yellow", "OPEN\nTC"),
            ("blue", "AIR"), ("blue", "MQL"), ("blue", "VAC"),
            ("blue", "PRE\n−"), ("cream", ""), ("blue", "PRE\n+"),
            ("blue", "VOL\n−"), ("blue", "FAST\nPUMP"), ("blue", "VOL\n+"))):
        keys[17 + i] = (MIDDLE_X[i % 3], ROWS[i // 3], color, text)
    for i, (color, text) in enumerate((
            ("cream", "X"), ("cream", "Y"), ("cream", "Z"),
            ("cream", "A"), ("green_paper", "ZERO"), ("green_paper", "PROBE\nZ"),
            ("green_paper", "POS\nTC"), ("green_paper", "POS\nMHOME"), ("green_paper", "SAFE\nZ"),
            ("orange", "HOME"), ("cream", ""), ("orange", "MACHINE\nON"),
            ("cream", "−"), ("cream", "@rapid"), ("cream", "+"))):
        keys[32 + i] = (RIGHT_X[i % 3], ROWS[i // 3], color, text)
    for i, (x, color, name) in enumerate(((1308, "red", "@spindle.stop"), (1386, "green", "@spindle.start"),
                                          (1572, "red", "@feed.stop"), (1646, "green", "@feed.start"))):
        keys[47 + i] = (x, ROWS[4], color, name)
    return keys


KEYS = _keys()
NO_LED = (13, 45)

FEED = (0, 1, 2, 4, 6, 8, 10, 20, 30, 40, 50, 60, 70, 75, 80, 85, 90, 95, 100, 105, 110, 115, 120)
SPINDLE = tuple(range(50, 121, 5))
FEED_LABELS = (0, 2, 6, 10, 20, 40, 60, 70, 80, 90, 100, 110, 120)
SPINDLE_LABELS = tuple(range(50, 121, 10))
KEY_ANGLE = {0: 180, 1: -90, 2: 0, 3: 90}
OWNER = {0: "NOBODY", 1: "PENDANT", 2: "PANEL"}


def scale_angle(value, scale, step):
    """Angle of a value on a dial, 0 = up. Between two notches it is interpolated."""
    value = min(max(value, scale[0]), scale[-1])
    for i in range(len(scale) - 1):
        if value <= scale[i + 1]:
            position = i + (value - scale[i]) / (scale[i + 1] - scale[i])
            break
    return (position - (len(scale) - 1) / 2.0) * step


def polar(center, radius, angle):
    a = math.radians(angle)
    return QPointF(center[0] + radius * math.sin(a), center[1] - radius * math.cos(a))


class PanelPicture(PinWidget):
    def __init__(self, parent=None):
        pins = {name: ("panel." + name, typ) for name, typ in (
            ("keys-lo", "u32"), ("keys-hi", "u32"), ("leds-lo", "u32"), ("leds-hi", "u32"),
            ("feed-switch", "s32"), ("spindle-switch", "s32"), ("key-switch", "s32"), ("wheel", "s32"),
            ("ok", "bit"), ("owner", "s32"), ("feed-linked", "bit"), ("rapid-linked", "bit"), ("spindle-linked", "bit"),
            ("feed-value", "float"), ("rapid-value", "float"), ("spindle-value", "float"),
            ("volume-factor", "float"), ("preflow-factor", "float"))}
        super(PanelPicture, self).__init__(pins, parent)
        self.setAttribute(Qt.WA_AcceptTouchEvents)
        self._fingers = {}  # touch point or "mouse" -> key
        self._since = {}    # key -> time of the press
        self._out = None
        self._timer = QTimer(self)
        self._timer.setInterval(BEAT_MS)
        self._timer.timeout.connect(self._beat)

    def initialize(self):
        comp = hal.getComponent()
        self._out = [comp.addPin("panel.virt-lo", "u32", "out"), comp.addPin("panel.virt-hi", "u32", "out")]
        self._beat_pin = comp.addPin("panel.beat", "s32", "out")
        super(PanelPicture, self).initialize()

    def refresh(self):
        self.update()

    # ------------------------------------------------------------------ keys on the screen

    def _beat(self):
        self._beat_pin.value = (self._beat_pin.value + 1) % 1000000

    def _send(self):
        if self._out is None:
            return
        now = time.monotonic()
        held = set(self._fingers.values())
        for key in held:
            self._since.setdefault(key, now)
        wait = 0.0
        for key in list(self._since):
            if key not in held:
                left = MIN_HOLD - (now - self._since[key])
                if left <= 0:
                    del self._since[key]
                else:
                    wait = max(wait, left)
        self._out[0].value = sum(1 << (key - 1) for key in self._since if key <= 32)
        self._out[1].value = sum(1 << (key - 33) for key in self._since if key > 32)
        if wait:
            QTimer.singleShot(int(wait * 1000) + 5, self._send)
        self.update()

    def release_all(self):
        self._fingers.clear()
        self._since.clear()
        self._send()

    def _transform(self):
        scale = min(self.width() / WIDTH, self.height() / HEIGHT)
        return scale, (self.width() - WIDTH * scale) / 2.0, (self.height() - HEIGHT * scale) / 2.0

    def key_at(self, position):
        scale, dx, dy = self._transform()
        x, y = (position.x() - dx) / scale, (position.y() - dy) / scale
        for key, (kx, ky, _, _) in KEYS.items():
            if abs(x - kx) <= KEY_W / 2 + 4 and abs(y - ky) <= KEY_H / 2 + 6:
                return key
        return None

    def _press(self, finger, position):
        key = self.key_at(position)
        if key:
            self._fingers[finger] = key
            self._send()

    def _move(self, finger, position):
        """A finger that slides off its key releases it. It does not press the next one."""
        if finger in self._fingers and self.key_at(position) != self._fingers[finger]:
            self._release(finger)

    def _release(self, finger):
        if self._fingers.pop(finger, None):
            self._send()

    def event(self, event):
        kind = event.type()
        if kind in (QEvent.TouchBegin, QEvent.TouchUpdate, QEvent.TouchEnd):
            for point in event.touchPoints():
                if point.state() == Qt.TouchPointPressed:
                    self._press(point.id(), point.pos())
                elif point.state() == Qt.TouchPointMoved:
                    self._move(point.id(), point.pos())
                elif point.state() == Qt.TouchPointReleased:
                    self._release(point.id())
            if kind == QEvent.TouchEnd and self._fingers:
                self._fingers.clear()
                self._send()
            event.accept()
            return True
        if kind in (QEvent.TouchCancel, QEvent.WindowDeactivate, QEvent.UngrabMouse) and self._fingers:
            self.release_all()
        return super(PanelPicture, self).event(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._press("mouse", event.localPos())

    def mouseDoubleClickEvent(self, event):
        self.mousePressEvent(event)

    def mouseMoveEvent(self, event):
        self._move("mouse", event.localPos())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._release("mouse")

    def showEvent(self, event):
        self._timer.start()
        super(PanelPicture, self).showEvent(event)

    def hideEvent(self, event):
        self.release_all()
        self._timer.stop()
        super(PanelPicture, self).hideEvent(event)

    # ------------------------------------------------------------------ drawing

    def _bit(self, name, key):
        return bool((self.get(name + "-lo") >> (key - 1) if key <= 32 else self.get(name + "-hi") >> (key - 33)) & 1)

    def paintEvent(self, event):
        if not self._pins:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        scale, dx, dy = self._transform()
        p.translate(dx, dy)
        p.scale(scale, scale)

        p.setPen(QPen(QColor("#6b7376"), 2))
        p.setBrush(QColor("#3a4145"))
        p.drawRoundedRect(QRectF(1, 1, WIDTH - 2, 498), 10, 10)
        self._wheel(p)
        self._mql(p)
        for key in KEYS:
            self._key(p, key)
        self._dial(p, (1345, 178), "spindle", SPINDLE, SPINDLE_LABELS, 15.0)
        self._dial(p, (1605, 178), "feed", FEED, FEED_LABELS, 11.25)
        self._key_switch(p)
        if not self.get("ok"):
            p.setPen(QPen(QColor(RED), 2))
            p.setBrush(QColor(30, 34, 36, 235))
            p.drawRoundedRect(QRectF(520, 6, 620, 46), 8, 8)
            self._text(p, QRectF(520, 6, 620, 46), "PANEL NOT ON THE BUS. KEYS ON THIS PAGE STILL WORK", 17, "#ffffff")
        self._status(p)
        p.end()

    @staticmethod
    def _text(p, rect, text, size, color, align=Qt.AlignCenter, family="Bebas Kai", bold=False):
        font = QFont(family)
        font.setPixelSize(size)
        font.setBold(bold)
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(rect, int(align), text)

    def _key(self, p, key):
        x, y, color, text = KEYS[key]
        pressed = self._bit("keys", key)
        if key not in NO_LED:
            on = self._bit("leds", key)
            center = QPointF(x, y - KEY_H / 2 - 13)
            if on:
                glow = QRadialGradient(center, 15)
                glow.setColorAt(0, QColor(255, 196, 60, 190))
                glow.setColorAt(1, QColor(255, 196, 60, 0))
                p.setPen(Qt.NoPen)
                p.setBrush(glow)
                p.drawEllipse(center, 15, 15)
            p.setPen(QPen(QColor("#1d2123"), 1.5))
            p.setBrush(QColor("#ffd257" if on else "#23282a"))
            p.drawEllipse(center, 5.5, 5.5)

        rect = QRectF(x - KEY_W / 2, y - KEY_H / 2, KEY_W, KEY_H)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#1b1f21"))
        p.drawRoundedRect(rect.adjusted(-4, -3, 4, 5), 7, 7)
        cap = QColor(CAP[color])
        if pressed:
            p.setPen(QPen(QColor(PRESSED), 5))
            p.setBrush(QColor(PRESSED).lighter(150) if color not in ("red", "green") else cap.lighter(125))
            rect = rect.adjusted(3, 4, -3, -1)
        else:
            p.setPen(QPen(cap.darker(140), 1))
            p.setBrush(cap)
        p.drawRoundedRect(rect, 6, 6)

        p.save()
        p.translate(rect.center())
        if text.startswith("@"):
            ink = QColor("#ffffff" if color in ("red", "green") else INK)
            p.setPen(QPen(ink, 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            self._symbol(p, *(text[1:].split(".", 1) + [""])[:2], ink=ink)
        else:
            longest = max(len(line) for line in text.split("\n"))
            size = 34 if longest == 1 and "\n" not in text else 26 if longest <= 3 and "\n" not in text else 19 if longest <= 5 else 17
            self._text(p, QRectF(-KEY_W / 2, -KEY_H / 2, KEY_W, KEY_H), text, size, INK)
        p.restore()

    # Siemens symbols, drawn around 0/0 in about 50 x 36 units
    @staticmethod
    def _zigzag(p, x, y, width=28.0, height=10.0, teeth=3):
        step = width / (2 * teeth)
        p.drawPolyline(QPolygonF([QPointF(x + i * step, y - height / 2 if i % 2 else y + height / 2)
                                  for i in range(2 * teeth + 1)]))

    @staticmethod
    def _wave(p, x, y, width=30.0, height=13.0):
        path = QPainterPath(QPointF(x, y))
        q = width / 4
        path.cubicTo(x + q * 0.3, y - height, x + q * 1.3, y - height, x + q * 1.5, y)
        path.cubicTo(x + q * 1.8, y + height, x + q * 2.6, y + height, x + q * 2.8, y)
        path.cubicTo(x + q * 3.0, y - height, x + q * 3.8, y - height, x + width, y)
        p.drawPath(path)

    @staticmethod
    def _arrow(p, x0, y0, x1, y1, ink, size=8.0):
        a = math.atan2(y1 - y0, x1 - x0)
        p.drawLine(QPointF(x0, y0), QPointF(x1 - size * 0.6 * math.cos(a), y1 - size * 0.6 * math.sin(a)))
        p.save()
        p.setBrush(ink)
        p.setPen(Qt.NoPen)
        p.drawPolygon(QPolygonF([QPointF(x1, y1)] + [QPointF(x1 - size * math.cos(a + s), y1 - size * math.sin(a + s))
                                                     for s in (0.5, -0.5)]))
        p.restore()

    @staticmethod
    def _diamond(p, x, y, r):
        p.drawPolygon(QPolygonF([QPointF(x, y - r), QPointF(x + r, y), QPointF(x, y + r), QPointF(x - r, y)]))

    @staticmethod
    def _frame(p):
        """program frame: sheet with a pointed right side, open at the left"""
        p.drawPolyline(QPolygonF([QPointF(-20, -10), QPointF(-20, -16), QPointF(10, -16), QPointF(18, 0), QPointF(10, 16),
                                  QPointF(-20, 16), QPointF(-20, 10)]))
        p.drawLine(QPointF(10, -16), QPointF(10, 16))

    def _symbol(self, p, name, arg, ink):
        if name == "jog":
            self._zigzag(p, -14, -9)
            self._wave(p, -15, 9)
        elif name == "rapid":
            self._wave(p, -18, 0, 36, 17)
        elif name == "repos":
            path = QPainterPath(QPointF(-18, -2))
            path.cubicTo(-14, -18, 0, -18, 4, -6)
            p.drawPath(path)
            self._arrow(p, 1, -10, 5, -1, ink)
            p.drawPolyline(QPolygonF([QPointF(-18, 14), QPointF(4, 3), QPointF(20, -3)]))
        elif name == "ref":
            p.drawEllipse(QPointF(0, 2), 6, 6)
            self._arrow(p, -22, 2, -7, 2, ink)
            p.drawLine(QPointF(8, 2), QPointF(22, 2))
            p.drawLine(QPointF(0, -16), QPointF(0, -5))
            p.drawLine(QPointF(0, 9), QPointF(0, 15))
        elif name == "inc":
            self._arrow(p, -16, -9, 11, -9, ink)
            p.drawLine(QPointF(14, -16), QPointF(14, -2))
            self._text(p, QRectF(-32, 0, 64, 22), arg, 20, ink)
        elif name in ("teach", "auto", "single", "mda"):
            self._frame(p)
            if name == "teach":
                self._diamond(p, -6, 0, 10)
                p.setBrush(ink)
                p.drawEllipse(QPointF(-6, 0), 2.5, 2.5)
            elif name == "auto":
                self._arrow(p, -25, 0, 3, 0, ink, 10)
            elif name == "single":
                p.drawRect(QRectF(-14, -9, 18, 18))
                self._arrow(p, -25, 0, -1, 0, ink, 9)
            else:
                p.drawRect(QRectF(-14, -10, 18, 20))
                p.setBrush(ink)
                p.drawRoundedRect(QRectF(-9, -1, 8, 6), 2, 2)
                for i in range(4):
                    p.drawLine(QPointF(-8.5 + 2.3 * i, 0), QPointF(-8.5 + 2.3 * i, -5 + (1 if i in (0, 3) else 0)))
        elif name == "reset":
            for x in (-7, 3):
                p.drawLine(QPointF(x - 3, 12), QPointF(x + 7, -12))
        elif name == "stop":
            self._stop(p, 0, 0, 14)
        elif name == "start":
            self._start(p, 0, 0, 17)
        elif name == "spindle":
            p.drawPolyline(QPolygonF([QPointF(-28, -6), QPointF(-16, -6), QPointF(-16, 6), QPointF(-28, 6)]))
            p.drawRect(QRectF(-16, -10, 5, 20))
            p.drawRect(QRectF(-11, -6, 5, 12))
            (self._stop if arg == "stop" else self._start)(p, 13, 0, 11 if arg == "stop" else 13)
        elif name == "feed":
            self._zigzag(p, -28, 0, 24, 12)
            (self._stop if arg == "stop" else self._start)(p, 13, 0, 11 if arg == "stop" else 13)

    @staticmethod
    def _stop(p, x, y, r):
        p.drawEllipse(QPointF(x, y), r, r)
        p.drawPolygon(QPolygonF([QPointF(x - r * 0.6, y - r * 0.4), QPointF(x + r * 0.6, y - r * 0.4), QPointF(x, y + r * 0.6)]))

    def _start(self, p, x, y, r):
        self._diamond(p, x, y, r)
        p.drawLine(QPointF(x, y - r * 0.4), QPointF(x, y + r * 0.4))

    def _disc(self, p, center, radius, color="#24292b", edge="#0f1213"):
        p.setPen(QPen(QColor(edge), 2))
        p.setBrush(QColor(color))
        p.drawEllipse(QPointF(*center), radius, radius)

    def _wheel(self, p):
        center = (190, 178)
        turn = self.get("wheel") * 3.6
        self._disc(p, center, 128, "#15181a")
        for i in range(100):
            a = i * 3.6 + turn
            p.setPen(QPen(QColor("#e8eaea"), 2 if i % 10 == 0 else 1))
            p.drawLine(polar(center, 126, a), polar(center, 113 if i % 10 == 0 else 119, a))
            if i % 10 == 0:
                at = polar(center, 101, a)
                p.save()
                p.translate(at)
                p.rotate(a)
                self._text(p, QRectF(-20, -11, 40, 22), str(i), 17, "#e8eaea")
                p.restore()
        self._disc(p, center, 84, "#262c2b")
        at = polar(center, 62, turn)
        self._disc(p, (at.x(), at.y()), 17, "#101213", "#3f474a")
        self._text(p, QRectF(90, 163, 200, 30), "CLICKS %d" % self.get("wheel"), 18, GREY)

    def _mql(self, p):
        p.setPen(QPen(QColor("#6b7376"), 1))
        p.setBrush(QColor("#111415"))
        p.drawRect(QRectF(68, 326, 248, 146))
        self._text(p, QRectF(68, 328, 248, 34), "MQL", 28, "#ffffff")
        for x, name, text in ((130, "volume-factor", "VOLUME"), (254, "preflow-factor", "PREFLOW")):
            percent = self.get(name) * 100.0
            center = (x, 398)
            p.setPen(QPen(QColor("#4a5154"), 5, Qt.SolidLine, Qt.FlatCap))
            arc = QRectF(x - 31, 367, 62, 62)
            p.drawArc(arc, -135 * 16 + 90 * 16, 270 * 16)
            p.setPen(QPen(QColor(AMBER if percent <= 0 else GREEN), 5, Qt.SolidLine, Qt.FlatCap))
            p.drawArc(arc, 225 * 16, int(-min(percent, 200.0) * 1.35 * 16))
            self._disc(p, center, 21, "#2b3134")
            p.setPen(QPen(QColor("#ffffff"), 4, Qt.SolidLine, Qt.RoundCap))
            a = -135 + percent * 1.35
            p.drawLine(polar(center, 7, a), polar(center, 18, a))
            self._text(p, QRectF(x - 60, 434, 120, 34), "%s %.0f %%" % (text, percent), 19, "#ffffff")

    def _dial(self, p, center, name, scale, labels, step):
        """The pointer is the switch, the coloured mark at the rim is the override LinuxCNC uses."""
        switch, value = self.get(name + "-switch"), self.get(name + "-value") * 100.0
        self._disc(p, center, 120, "#191c1e")
        for v in scale:
            a = scale_angle(v, scale, step)
            p.setPen(QPen(QColor("#ffffff"), 4 if v in labels else 2, Qt.SolidLine, Qt.FlatCap))
            p.drawLine(polar(center, 66, a), polar(center, 80, a))
        for v in labels:
            at = polar(center, 97, scale_angle(v, scale, step))
            self._text(p, QRectF(at.x() - 24, at.y() - 12, 48, 24), str(v), 19, "#ffffff")

        a = scale_angle(value, scale, step)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(GREEN if self.get(name + "-linked") else AMBER))
        p.drawPolygon(QPolygonF([polar(center, 83, a), polar(center, 71, a - 7), polar(center, 58, a), polar(center, 71, a + 7)]))

        self._disc(p, center, 54, "#32393b", "#454d50")
        if switch >= 0:
            a = scale_angle(switch, scale, step)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ffffff"))
            p.drawPolygon(QPolygonF([polar(center, 53, a), polar(center, 36, a - 17), polar(center, 36, a + 17)]))
        self._text(p, QRectF(center[0] - 45, center[1] - 20, 90, 40), "?" if switch < 0 else str(switch), 30, "#ffffff")
        self._text(p, QRectF(center[0] - 60, center[1] + 84, 120, 30), "SPINDLE %" if name == "spindle" else "FEED %", 20, "#ffffff")

    def _key_switch(self, p):
        center = (1752, 414)
        for position, angle in KEY_ANGLE.items():
            at = polar(center, 47, angle)
            on = self.get("key-switch") == position
            self._text(p, QRectF(at.x() - 12, at.y() - 12, 24, 24), str(position), 20 if on else 17, "#ffffff" if on else GREY)
        self._disc(p, center, 34, "#b9bdbd", "#7b8080")
        self._disc(p, center, 22, "#8b9090", "#5b6060")
        if self.get("key-switch") >= 0:
            p.setPen(QPen(QColor("#1b1f21"), 7, Qt.SolidLine, Qt.RoundCap))
            a = KEY_ANGLE[self.get("key-switch")]
            p.drawLine(QPointF(*center), polar(center, 18, a))
            p.drawEllipse(QPointF(*center), 3, 3)

    def _override_state(self, name, values):
        """What the operator has to do so that the switch acts again"""
        switch = self.get(name + "-switch")
        actual = " / ".join("%.0f %%" % (self.get(v + "-value") * 100.0) for v in values)
        if switch < 0:
            return actual, "SWITCH NOT READ", GREY
        released = [v for v in values if not self.get(v + "-linked")]
        if not released:
            return actual, "SWITCH ACTS", GREEN
        return actual, "TURN SWITCH TO %.0f %%" % (self.get(released[0] + "-value") * 100.0), AMBER

    def _status(self, p):
        ok = self.get("ok")
        cells = [("PANEL", "CONNECTED" if ok else "NO CONNECTION", "", GREEN if ok else RED),
                 ("AXES MOVED BY", OWNER.get(self.get("owner"), "?"), "THE OTHER DEVICE IS IGNORED" if self.get("owner") else "",
                  "#ffffff" if self.get("owner") else GREY)]
        for title, name, values in (("SPINDLE OVERRIDE", "spindle", ("spindle",)), ("FEED / RAPID OVERRIDE", "feed", ("feed", "rapid"))):
            actual, state, color = self._override_state(name, values)
            cells.append((title, actual, state, color))
        width = (WIDTH - 3 * 12) / 4
        for i, (title, value, state, color) in enumerate(cells):
            rect = QRectF(i * (width + 12), 516, width, 128)
            p.setPen(QPen(QColor("#6b7376"), 2))
            p.setBrush(QColor(51, 57, 59))
            p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 8, 8)
            self._text(p, QRectF(rect.x(), 522, width, 30), title, 21, GREY)
            self._text(p, QRectF(rect.x(), 550, width, 50), value, 36, color if not state or i == 1 else "#ffffff")
            self._text(p, QRectF(rect.x(), 602, width, 32), state, 22, color if i > 1 else GREY)


class UserTab(QWidget):
    def __init__(self, parent=None):
        super(UserTab, self).__init__(parent)
        self.setObjectName("PANEL")  # title of the tab
        self.setProperty("sidebar", False)
        page = QVBoxLayout(self)
        page.setContentsMargins(8, 8, 8, 8)
        self.picture = PanelPicture(self)
        page.addWidget(self.picture)
