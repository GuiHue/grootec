import math
import os
import linuxcnc

from qtpy import uic
from qtpy.QtCore import QTimer
from qtpy.QtWidgets import QWidget

from qtpyvcp import hal
from qtpyvcp.plugins import getPlugin
from qtpyvcp.utilities import logger
from qtpyvcp.utilities.settings import getSetting

LOG = logger.getLogger(__name__)

INI_FILE = linuxcnc.ini(os.getenv('INI_FILE_NAME'))


class UserTab(QWidget):
    """MQL page: air and pump state, override, manual volume, priming, purging and calibration.

    Operator settings only. The air valve and the pump are controlled in HAL (components/mql.comp, lib/mql.hal).
    The pins are connected in lib/mql_postgui.hal.
    """

    def __init__(self, parent=None):
        super(UserTab, self).__init__(parent)
        ui_file = os.path.splitext(os.path.basename(__file__))[0] + ".ui"
        uic.loadUi(os.path.join(os.path.dirname(__file__), ui_file), self)

        self._setup_calibration()
        self._setup_panel()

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
            button.clicked.connect(lambda _=False, s=step: self._change('mql.prime-time', s))

        released = INI_FILE.find('MQL', 'PUMP_RELEASED') == '1'
        self.locked_label.setVisible(not released)

    # ---------- Siemens panel: knobs = overrides, VOL and PRE keys = base values ----------
    VOLUME_STEP = 10    # ml/h per press
    PRIME_STEP = 0.5    # s per press

    def _setup_panel(self):
        comp = hal.getComponent()
        self.knobs_active = comp.addPin('mql-knobs-active', 'bit', 'in')
        self.volume_factor = comp.addPin('mql-volume-factor', 'float', 'in')
        self.preflow_factor = comp.addPin('mql-preflow-factor', 'float', 'in')
        for pin in (self.knobs_active, self.volume_factor, self.preflow_factor):
            pin.valueChanged.connect(lambda _: self._show_knobs())
        self._key_pins = []
        for name, setting, step in (('mql-volume-steps', 'mql.volume-manual', self.VOLUME_STEP),
                                    ('mql-preflow-steps', 'mql.prime-time', self.PRIME_STEP)):
            pin = comp.addPin(name, 's32', 'in')
            pin.valueChanged.connect(self._key_steps(setting, step))
            self._key_pins.append(pin)

    def _key_steps(self, setting, step):
        """panel-mux counts the presses, so none is lost when the page is slow"""
        seen = [0]

        def update(count):
            self._change(setting, (count - seen[0]) * step)
            seen[0] = count
        return update

    def _show_knobs(self):
        """Once the panel is there its knob sets the override and the slider only shows it"""
        active = self.knobs_active.value
        for widget in (self.mql_override, self.override_50, self.override_100, self.override_150):
            widget.setEnabled(not active)
        if active:
            self.mql_override.setValue(int(round(self.volume_factor.value * 100)))
            self.label_override.setText('OVERRIDE (KNOB ON THE PANEL)')
            self.label_prime.setText(f'PRIMING TIME (KNOB {self.preflow_factor.value * 100:.0f} %)')

    # ---------- calibration: weigh what a counted number of revolutions delivers ----------
    MIN_TURNS = 20  # a shorter run is too inaccurate

    def _setup_calibration(self):
        comp = hal.getComponent()
        self.ml_per_rev = getSetting('mql.ml-per-rev')
        self.density = getSetting('mql.density')
        ml_pin = comp.addPin('mql-ml-per-rev', 'float', 'out')
        # Before the saved settings are read, and if the setting is missing
        ml_pin.value = float(INI_FILE.find('MQL', 'ML_PER_REV') or 0.127)
        self.cal_running = comp.addPin('mql-calibrating', 'bit', 'in')
        self.cal_turns_pin = comp.addPin('mql-calibrate-turns', 'float', 'in')

        target = float(INI_FILE.find('MQL', 'CALIBRATE_TURNS') or 200)
        self.cal_steps.setText(
            f'1. FILL HOSE UNTIL FLUID LEAVES THE NOZZLE WITHOUT BUBBLES.\n'
            f'2. PUT AN EMPTY, WEIGHED CUP UNDER THE NOZZLE. AIR AND MQL OFF.\n'
            f'3. START. THE PUMP TURNS {target:.0f} TIMES AND STOPS.\n'
            f'4. WEIGH, ENTER THE FLUID WITHOUT THE CUP, SAVE.')
        self.cal_panel.hide()
        self.cal_open.toggled.connect(self.cal_panel.setVisible)
        self.cal_open.toggled.connect(lambda on: None if on else self.mql_cal_start.setChecked(False))
        self.cal_close.clicked.connect(lambda: self.cal_open.setChecked(False))
        # HAL ends the run by itself, also when M7, M8 or a program starts
        self.cal_running.valueChanged.connect(lambda on: None if on else self.mql_cal_start.setChecked(False))
        self.mql_cal_start.toggled.connect(self._calibration_started)
        self.cal_turns_pin.valueChanged.connect(lambda _: self._show_calibration())
        self.cal_weight.textChanged.connect(lambda _: self._show_calibration())
        self.cal_density.textChanged.connect(lambda _: self._show_calibration())
        self.cal_save.clicked.connect(self._save_calibration)
        if self.ml_per_rev is None or self.density is None:
            LOG.error("Settings mql.ml-per-rev or mql.density are missing in lib/custom_config.yml")
            self.cal_open.setEnabled(False)
            return
        self.ml_per_rev.notify(lambda v: setattr(ml_pin, 'value', float(v)))
        self.ml_per_rev.notify(lambda v: self.cal_now.setText(f'NOW {float(v):.4f} ML/TURN'))
        self.density.notify(lambda v: self.cal_density.setText(f'{float(v):g}'))
        self._show_calibration()

    def _calibration_started(self, on):
        self.mql_cal_start.setText('STOP' if on else 'START')
        if on:
            self.cal_weight.clear()  # belongs to the run before
            QTimer.singleShot(500, self._check_started)

    def _check_started(self):
        if not self.cal_running.value:
            self.mql_cal_start.setChecked(False)  # refused: machine off, M7/M8 on or a program runs

    @staticmethod
    def _number(edit):
        try:
            value = float(edit.text().replace(',', '.'))
        except ValueError:
            return None
        return value if value > 0 and math.isfinite(value) else None

    def _calibration_result(self):
        """ml per revolution, or None while something is missing or out of range"""
        weight, density, turns = self._number(self.cal_weight), self._number(self.cal_density), self.cal_turns_pin.value
        if (self.mql_cal_start.isChecked() or turns < self.MIN_TURNS or not weight or not density
                or self.density.clampValue(density) != density):
            return None
        result = weight / density / turns
        return result if self.ml_per_rev.clampValue(result) == result else None

    def _show_calibration(self):
        self.cal_turns.setText(f'{self.cal_turns_pin.value:.1f} TURNS')
        result = self._calibration_result()
        self.cal_result.setText('' if result is None else f'NEW {result:.4f} ML/TURN')
        self.cal_save.setEnabled(result is not None)

    def _save_calibration(self):
        result = self._calibration_result()
        if result is None:
            return
        LOG.info("MQL calibration: %.4f ml/rev, before %.4f", result, self.ml_per_rev.getValue())
        self.density.setValue(self._number(self.cal_density))
        self.ml_per_rev.setValue(result)
        self.cal_weight.clear()
        # QtPyVCP only writes its settings when it closes. Do it now, a crash must not lose the calibration.
        getPlugin('settings').terminate()
        getPlugin('persistent_data_manager').terminate()

    @staticmethod
    def _change(name, step):
        setting = getSetting(name)
        if setting is not None:
            setting.setValue(0.0 if step is None else setting.clampValue(setting.getValue() + step))

    @staticmethod
    def _follow(pin, label, text):
        def update(value):
            pin.value = float(value)
            label.setText(text.format(float(value)))
        return update
