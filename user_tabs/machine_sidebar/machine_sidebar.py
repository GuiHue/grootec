"""Side page next to JOG / WCS / PLOT: the few states needed while a program runs. Display only."""

from qtpy.QtWidgets import QVBoxLayout, QWidget

from groot_widgets import GREEN, RED, SpindleLockRow, StateRow, TripRow, ValueRow


class UserTab(QWidget):
    def __init__(self, parent=None):
        super(UserTab, self).__init__(parent)
        self.setObjectName("INFO")  # text of the button
        self.setProperty("sidebar", True)
        self.resize(179, 511)
        self.setMaximumSize(179, 511)

        page = QVBoxLayout(self)
        page.setContentsMargins(8, 8, 8, 8)
        page.setSpacing(8)
        for row in (
            StateRow("STOP CHAIN", "groot-side.chain-ok", ("STOP", RED), ("OK", GREEN), size=14),
            TripRow("groot-side.trip-code", "LAST STOP", 13),
            SpindleLockRow("groot-side", size=14, stacked=True),
            ValueRow("CURRENT", "groot-side.spindle-current", "A", "{:.1f}", warn=7.5, size=14, value_size=16),
            ValueRow("SPINDLE", "groot-side.spindle-temp", "\u00b0C", warn=45, alarm=50, valid_max=200, size=14, value_size=16),
            ValueRow("DRIVE", "groot-side.vfd-temp", "\u00b0C", warn=70, alarm=85, size=14, value_size=16),
            StateRow("AIR", "groot-side.air-ok", ("LOW", RED), ("OK", GREEN), size=14),
        ):
            page.addWidget(row)
        page.addStretch(1)
