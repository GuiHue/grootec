"""STATUS page: stop chain, spindle, axis drives, sensors and messages. Display only.

Built in Python instead of a .ui file: one line per signal. To add one, add a row here and connect
its pin (qtpyvcp.groot.<name>) in lib/postgui.hal.
"""

from qtpy.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from qtpyvcp.widgets.display_widgets.notification_widget import NotificationWidget

from groot_widgets import (AMBER, GREEN, GREY, RED, DriveTable, Panel, SpindleLockRow, StateRow, TripRow,
                           ValueRow, VfdCodeRow)

OK, TRIPPED = ("OK", GREEN), ("STOP", RED)
OFF, ACTIVE = ("OFF", GREY), ("ON", GREEN)


class UserTab(QWidget):
    def __init__(self, parent=None):
        super(UserTab, self).__init__(parent)
        self.setObjectName("STATUS")  # title of the tab
        self.setProperty("sidebar", False)

        page = QHBoxLayout(self)
        page.setContentsMargins(8, 8, 8, 8)
        page.setSpacing(8)
        page.addWidget(self.stop_chain(), 10)
        page.addWidget(self.spindle(), 10)
        middle = QVBoxLayout()
        middle.setSpacing(8)
        middle.addWidget(self.drives())
        middle.addWidget(self.sensors(), 1)
        page.addLayout(middle, 9)
        page.addWidget(self.messages(), 10)

    @staticmethod
    def stop_chain():
        panel = Panel("STOP CHAIN")
        for row in (
            StateRow("E-STOP SAFETY RELAY", "groot.estop-ext-ok", TRIPPED, OK),
            StateRow("E-STOP PENDANT", "groot.estop-pendant-ok", TRIPPED, OK),
            StateRow("SPINDLE DRIVE", "groot.vfd-fault", OK, ("SEE DRIVE MESSAGE", AMBER)),
            StateRow("SPINDLE TEMP", "groot.spindle-hot", OK, ("TOO HOT", RED), armed_pin="groot.spindle-temp-armed"),
            StateRow("AIR PRESSURE", "groot.air-ok", ("LOW", RED), OK, armed_pin="groot.air-armed"),
            StateRow("TOOL SETTER TRAVEL", "groot.tls-travel-ok", ("OVERTRAVEL", RED), OK),
            StateRow("ETHERCAT LINK", "groot.ec-link", ("DOWN", RED), OK),
            StateRow("ETHERCAT SLAVES IN OP", "groot.ec-all-op", ("NO", RED), OK),
            ValueRow("SLAVES FOUND (OF 16)", "groot.ec-slaves", typ="u32", value_size=16),
        ):
            panel.body.addWidget(row)
        panel.body.addStretch(1)
        panel.body.addWidget(TripRow("groot.trip-code"))
        return panel

    @staticmethod
    def spindle():
        panel = Panel("SPINDLE")
        for row in (
            ValueRow("SPEED FROM DRIVE", "groot.spindle-rpm", "RPM", value_size=30),
            ValueRow("CURRENT", "groot.spindle-current", "A", "{:.1f}", warn=7.5),
            # comp.temp trips at [NTC]NTC_MAX_TEMP = 50 C
            ValueRow("SPINDLE TEMP", "groot.spindle-temp", "\u00b0C", "{:.0f}", warn=45, alarm=50, valid_max=200),
            ValueRow("DRIVE TEMP", "groot.vfd-temp", "\u00b0C", "{:.0f}", warn=70, alarm=85),
            SpindleLockRow("groot"),
            StateRow("SPINDLE TURNING", "groot.spindle-running", OFF, ACTIVE),
            StateRow("COAST-DOWN LOCK", "groot.spindle-coasting", OFF, ("DRAWBAR LOCKED", AMBER)),
            StateRow("AT SPEED", "groot.spindle-at-speed", ("NO", GREY), ("YES", GREEN)),
            StateRow("CONE BLOW-OFF", "groot.cone-clean", OFF, ACTIVE),
            VfdCodeRow("groot"),
        ):
            panel.body.addWidget(row)
        panel.body.addStretch(1)
        return panel

    @staticmethod
    def drives():
        panel = Panel("AXIS DRIVES")
        panel.body.addWidget(DriveTable("groot", (("X", "x"), ("Y1", "y1"), ("Y2", "y2"), ("Z", "z"), ("A", "a"))))
        return panel

    @staticmethod
    def sensors():
        panel = Panel("SENSORS")
        for row in (
            StateRow("3D PROBE", "groot.probe", OFF, ("TOUCHED", AMBER)),
            StateRow("3D PROBE ARMED", "groot.probe-armed", OFF, ACTIVE),
            StateRow("TOOL SETTER", "groot.tls", OFF, ("TOUCHED", AMBER)),
            StateRow("TOOL SETTER ARMED", "groot.tls-armed", OFF, ACTIVE),
            StateRow("VACUUM", "groot.vacuum", OFF, ACTIVE),
        ):
            panel.body.addWidget(row)
        panel.body.addStretch(1)
        return panel

    @staticmethod
    def messages():
        panel = Panel()  # the widget has its own title
        widget = NotificationWidget()
        widget.setStyleSheet('QLabel {font: 18pt "Bebas Kai"; color: white;}')
        widget.setObjectName("groot_notifications")
        panel.body.addWidget(widget, 1)
        return panel
