import os
import linuxcnc

from qtpy import uic
from qtpy.QtWidgets import QWidget

from qtpyvcp import hal
from qtpyvcp.utilities import logger
from qtpyvcp.utilities.settings import getSetting

LOG = logger.getLogger(__name__)

INI_FILE = linuxcnc.ini(os.getenv('INI_FILE_NAME'))


class UserTab(QWidget):
    """MQL page: valve and pump state, override, manual volume, priming and purging.

    Operator settings only. The valves and the pump are controlled in HAL (components/mql.comp, lib/mql.hal).
    The pins are connected in lib/mql_postgui.hal.
    """

    def __init__(self, parent=None):
        super(UserTab, self).__init__(parent)
        ui_file = os.path.splitext(os.path.basename(__file__))[0] + ".ui"
        uic.loadUi(os.path.join(os.path.dirname(__file__), ui_file), self)

        # The override starts at 100 % every time. The manual volume and the priming time are kept
        # (settings in lib/custom_config.yml). HalSlider only has an integer pin and one divided by 100,
        # so these two get a float pin with the plain value.
        comp = hal.getComponent()
        for name, label, text in (('mql.volume-manual', self.manual_value, '{:.0f}'),
                                  ('mql.prime-time', self.prime_value, '{:.1f} s')):
            pin = comp.addPin(name.replace('.', '-'), 'float', 'out')
            setting = getSetting(name)
            if setting is None:
                LOG.error("Setting %s is missing in lib/custom_config.yml", name)
                continue
            setting.notify(self._follow(pin, label, text))

        self.mql_override.valueChanged.connect(lambda v: self.override_value.setText(f'{v} %'))
        for button, value in ((self.override_50, 50), (self.override_100, 100), (self.override_150, 150)):
            button.clicked.connect(lambda _=False, v=value: self.mql_override.setValue(v))
        for button, step in ((self.prime_minus, -0.5), (self.prime_zero, None), (self.prime_plus, 0.5)):
            button.clicked.connect(lambda _=False, s=step: self._change_prime_time(s))

        released = INI_FILE.find('MQL', 'PUMP_RELEASED') == '1'
        self.locked_label.setVisible(not released)

    @staticmethod
    def _change_prime_time(step):
        setting = getSetting('mql.prime-time')
        if setting is not None:
            setting.setValue(0.0 if step is None else setting.clampValue(setting.getValue() + step))

    @staticmethod
    def _follow(pin, label, text):
        def update(value):
            pin.value = float(value)
            label.setText(text.format(float(value)))
        return update
