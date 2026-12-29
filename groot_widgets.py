"""Status widgets for the groot pages in Probe Basic.

Every widget creates its own input pins under qtpyvcp.<pin> and only shows them. Nothing in here
switches anything on the machine: interlocks and trips live in HAL (lib/spindle.hal, lib/atc.hal,
lib/estop.hal). The pins are connected in lib/postgui.hal.
"""

from qtpy.QtCore import Qt
from qtpy.QtGui import QColor, QPainter
from qtpy.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from qtpyvcp import hal
from qtpyvcp.widgets import HALWidget, VCPWidget

GREEN = "#4bd16f"
RED = "#ff4a3d"
AMBER = "#ffb02e"
GREY = "#8a9194"
WHITE = "#ffffff"

# groot_error.trip-code
TRIP_CAUSES = {
    0: "NONE",
    1: "E-STOP PENDANT",
    2: "E-STOP SAFETY RELAY",
    3: "SPINDLE DRIVE FAULT",
    4: "SPINDLE TOO HOT",
    5: "AIR PRESSURE LOW",
    6: "TOOL SETTER OVERTRAVEL",
    7: "ETHERCAT SLAVE MISSING",
    8: "ETHERCAT LINK DOWN",
    9: "ETHERCAT NOT IN OP",
}

# Delta MS300 fault numbers (Pr. 06-17). Numbers that are not listed are shown as a plain number.
MS300_FAULTS = {
    1: "ocA overcurrent accel", 2: "ocd overcurrent decel", 3: "ocn overcurrent", 4: "GFF ground fault",
    6: "ocS overcurrent at stop", 7: "ovA overvoltage accel", 8: "ovd overvoltage decel",
    9: "ovn overvoltage", 10: "ovS overvoltage at stop", 11: "LvA low voltage accel",
    12: "Lvd low voltage decel", 13: "Lvn low voltage", 14: "LvS low voltage at stop",
    15: "orP phase loss", 16: "oH1 drive too hot", 18: "tH1o temp sensor", 21: "oL overload",
    22: "EoL1 motor overload", 23: "EoL2 motor overload", 24: "oH3 motor too hot", 26: "ot1 overtorque",
    27: "ot2 overtorque", 28: "uC undercurrent", 76: "STO safe torque off",
}


def label(text, size=14, color=WHITE, align=Qt.AlignLeft):
    widget = QLabel(text)
    widget.setAlignment(align | Qt.AlignVCenter)
    style(widget, size, color)
    return widget


def style(widget, size, color):
    # A stylesheet, because the Probe Basic stylesheet overrides QFont and QPalette
    widget.setStyleSheet('QLabel {font: %dpt "Bebas Kai"; color: %s; background: transparent;}' % (size, color))


class Panel(QFrame):
    """Frame with a title, in the look of the Probe Basic frames."""

    def __init__(self, title="", parent=None):
        super(Panel, self).__init__(parent)
        self.setObjectName("grootPanel")
        self.setStyleSheet("QFrame#grootPanel {background-color: rgb(51, 57, 59);"
                           " border: 2px solid rgb(138, 145, 148); border-radius: 8px;}")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 8, 14, 10)
        self.body.setSpacing(10)
        if title:
            self.body.addWidget(label(title, 18, WHITE, Qt.AlignHCenter))


class Dot(QWidget):
    def __init__(self, diameter=18, parent=None):
        super(Dot, self).__init__(parent)
        self._color = QColor(GREY)
        self.setFixedSize(diameter, diameter)

    def setColor(self, color):
        self._color = QColor(color)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(1, 1, self.width() - 2, self.height() - 2)
        painter.end()


class PinWidget(QWidget, HALWidget, VCPWidget):
    """Base class: pins maps a short name to (HAL pin, type). refresh() runs on every change."""

    def __init__(self, pins, parent=None):
        super(PinWidget, self).__init__(parent)
        self._pin_defs = pins
        self._pins = {}

    def initialize(self):
        comp = hal.getComponent()
        for key, (name, typ) in self._pin_defs.items():
            pin = comp.addPin(name, typ, "in")
            pin.valueChanged.connect(lambda *_: self.refresh())
            self._pins[key] = pin
        self.refresh()

    def get(self, key):
        return self._pins[key].value

    def refresh(self):
        raise NotImplementedError


class StateRow(PinWidget):
    """Dot, name and state in words. states is (text, color) for pin = 0 and pin = 1.

    With armed_pin the row shows amber instead of red while the trip is not armed in the INI.
    """

    def __init__(self, text, pin, off, on, armed_pin=None, size=16, parent=None):
        pins = {"in": (pin, "bit")}
        if armed_pin:
            pins["armed"] = (armed_pin, "bit")
        super(StateRow, self).__init__(pins, parent)
        self._states = (off, on)
        self._size = size
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._dot = Dot()
        self._state = label("", size, WHITE, Qt.AlignRight)
        layout.addWidget(self._dot)
        layout.addWidget(label(text, size))
        layout.addStretch(1)
        layout.addWidget(self._state)

    def refresh(self):
        text, color = self._states[1 if self.get("in") else 0]
        if "armed" in self._pins and not self.get("armed"):
            text += "  (TRIP OFF)"
            if color == RED:
                color = AMBER
            elif color == GREEN:
                color = GREY
        self.show_state(text, color)

    def show_state(self, text, color):
        self._dot.setColor(color)
        self._state.setText(text)
        style(self._state, self._size, WHITE if color == GREY else color)


class ValueRow(PinWidget):
    """Name and number. Above warn the number turns amber, above alarm red."""

    def __init__(self, text, pin, unit="", fmt="{:.0f}", warn=None, alarm=None, valid_max=None,
                 size=16, value_size=22, typ="float", parent=None):
        super(ValueRow, self).__init__({"in": (pin, typ)}, parent)
        self._unit, self._fmt = unit, fmt
        self._warn, self._alarm, self._valid_max = warn, alarm, valid_max
        self._value_size = value_size
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._value = label("", value_size, WHITE, Qt.AlignRight)
        layout.addWidget(label(text, size))
        layout.addStretch(1)
        layout.addWidget(self._value)

    def refresh(self):
        value = self.get("in")
        if self._valid_max is not None and not -20 < value < self._valid_max:
            text, color = "NO SENSOR", RED
        else:
            text = (self._fmt.format(value) + " " + self._unit).strip()
            color = WHITE
            if self._alarm is not None and value >= self._alarm:
                color = RED
            elif self._warn is not None and value >= self._warn:
                color = AMBER
        self._value.setText(text)
        style(self._value, self._value_size, color)


class SpindleLockRow(PinWidget):
    """Why the spindle is locked, in words."""

    def __init__(self, prefix, size=16, stacked=False, parent=None):
        super(SpindleLockRow, self).__init__({
            "inhibit": (prefix + ".spindle-inhibit", "bit"),
            "latched": (prefix + ".spindle-latched", "bit"),
            "tool": (prefix + ".tool-present", "bit"),
            "drawbar": (prefix + ".drawbar-open", "bit"),
        }, parent)
        self._size = size
        layout = QVBoxLayout(self) if stacked else QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2 if stacked else 8)
        self._dot = Dot()
        name = QHBoxLayout()
        name.setSpacing(8)
        name.addWidget(self._dot)
        name.addWidget(label("SPINDLE LOCK", size))
        name.addStretch(1)
        layout.addLayout(name)
        self._state = label("", size, WHITE, Qt.AlignRight)
        layout.addWidget(self._state)

    def refresh(self):
        if self.get("drawbar"):
            text, color = "DRAWBAR OPEN", RED
        elif not self.get("tool"):
            text, color = "NO TOOL", RED
        elif self.get("inhibit"):
            text, color = "DRAWBAR VALVE ON", RED
        elif self.get("latched"):
            text, color = "SEND M3 AGAIN", AMBER
        else:
            text, color = "RELEASED", GREEN
        self._dot.setColor(color)
        self._state.setText(text)
        style(self._state, self._size, color)


class TripRow(PinWidget):
    """First cause that switched the machine off, stays until the next switch-on."""

    def __init__(self, pin, title="LAST STOP CAUSED BY", size=18, parent=None):
        super(TripRow, self).__init__({"in": (pin, "u32")}, parent)
        self._size = size
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(label(title, 12, "#c3c8ca"))
        self._state = label("", size)
        self._state.setWordWrap(True)
        layout.addWidget(self._state)

    def refresh(self):
        code = self.get("in")
        self._state.setText(TRIP_CAUSES.get(code, "CODE %d" % code))
        style(self._state, self._size, RED if code else WHITE)


class VfdCodeRow(PinWidget):
    """Fault and warning number of the spindle drive."""

    def __init__(self, prefix, size=16, parent=None):
        super(VfdCodeRow, self).__init__({
            "error": (prefix + ".vfd-error-code", "u32"),
            "warning": (prefix + ".vfd-warn-code", "u32"),
        }, parent)
        self._size = size
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._dot = Dot()
        self._state = label("", size, WHITE, Qt.AlignRight)
        layout.addWidget(self._dot)
        layout.addWidget(label("DRIVE MESSAGE", size))
        layout.addStretch(1)
        layout.addWidget(self._state)

    def refresh(self):
        error, warning = self.get("error"), self.get("warning")
        if error:
            text, color = "%d %s" % (error, MS300_FAULTS.get(error, "FAULT, SEE MANUAL")), RED
            if error == 76:  # normal after an E-stop, groot_error does not count it as a fault
                color = AMBER
        elif warning:
            text, color = "WARNING %d" % warning, AMBER
        else:
            text, color = "NONE", GREEN
        self._dot.setColor(color)
        self._state.setText(text)
        style(self._state, self._size, color)


class DriveTable(QWidget):
    """One line per axis drive: state, torque and alarm number."""

    def __init__(self, prefix, drives, parent=None):
        super(DriveTable, self).__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        for column, title in enumerate(("", "STATE", "TORQUE", "ALARM")):
            grid.addWidget(label(title, 12, "#c3c8ca", Qt.AlignRight if column > 1 else Qt.AlignLeft), 0, column)
        grid.setColumnStretch(1, 1)
        for row, (name, key) in enumerate(drives, 1):
            grid.addWidget(label(name, 20), row, 0)
            line = DriveLine("%s.%s" % (prefix, key))
            grid.addWidget(line, row, 1)
            grid.addWidget(line.torque, row, 2)
            grid.addWidget(line.alarm, row, 3)


class DriveLine(PinWidget):
    def __init__(self, prefix, parent=None):
        super(DriveLine, self).__init__({
            "enabled": (prefix + "-enabled", "bit"),
            "fault": (prefix + "-fault", "bit"),
            "warning": (prefix + "-warning", "bit"),
            "alarm": (prefix + "-alarm-code", "u32"),
            "torque": (prefix + "-torque", "float"),
        }, parent)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._dot = Dot()
        self._state = label("", 16)
        self.torque = label("", 16, WHITE, Qt.AlignRight)
        self.alarm = label("", 16, WHITE, Qt.AlignRight)
        layout.addWidget(self._dot)
        layout.addWidget(self._state)
        layout.addStretch(1)

    def refresh(self):
        if self.get("fault"):
            text, color = "FAULT", RED
        elif self.get("warning"):
            text, color = "WARNING", AMBER
        elif self.get("enabled"):
            text, color = "ON", GREEN
        else:
            text, color = "OFF", GREY
        self._dot.setColor(color)
        self._state.setText(text)
        style(self._state, 16, WHITE if color == GREY else color)
        self.torque.setText("%.0f %%" % self.get("torque"))
        alarm = self.get("alarm")
        # same number as on the display of the drive, e.g. 0x0180 = AL180
        self.alarm.setText("AL%03X" % alarm if alarm else "-")
        style(self.alarm, 16, color if alarm else WHITE)
