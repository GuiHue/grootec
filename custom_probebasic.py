from probe_basic.probe_basic import ProbeBasic

from qtpyvcp.actions import machine_actions, spindle_actions
from qtpyvcp.plugins import getPlugin


class CustomProbeBasic(ProbeBasic):
    """Main window class for the ProbeBasic VCP with groot specific tweaks.

    Hooked in via lib/custom_config.yml:

        windows:
          mainwindow:
            provider: custom_probebasic:CustomProbeBasic

    Notes for current Probe Basic (2025+):
      * The ATC tab is now removed by Probe Basic itself when [DISPLAY]ATC_TAB_DISPLAY = 0,
        so it is not removed here any more.
      * The old flood_button / mist_button widgets no longer exist in probe_basic.ui. Accessing
        them raised AttributeError and stopped the GUI from starting. Every widget access is
        therefore guarded, so a future UI change degrades to "tweak not applied" instead of a crash.
    """

    def __init__(self, *args, **kwargs):
        super(CustomProbeBasic, self).__init__(*args, **kwargs)

        tabs = getattr(self, "tabWidget", None)
        if tabs is not None:
            tabs.setCurrentIndex(0)

            # Hide the stock status tab (replaced by user_tabs/status_custom). Its fields stay alive:
            # the probing macros read some of their parameters from them.
            status_tab = getattr(self, "status_tab", None)
            if status_tab is not None:
                idx = tabs.indexOf(status_tab)
                if idx >= 0:
                    tabs.removeTab(idx)

        self._quiet_override_sliders()

        # Coolant buttons are used for MQL (flood) and air (mist) on this machine.
        for name, text in (("flood_button", "MQL"), ("mist_button", "Air")):
            button = getattr(self, name, None)
            if button is not None:
                button.setText(text)

    def _quiet_override_sliders(self):
        """The override sliders of Probe Basic send every value they show back to LinuxCNC, in whole % and rounded
        down: 65 % from the pendant or the panel came back as 64 %. They may only send what the operator does."""
        status = getPlugin("status")
        for name, value, send in (
                ("feed_override_slider", status.feedrate, machine_actions.feed_override.set),
                ("rapid_override_slider", status.rapidrate, machine_actions.rapid_override.set),
                ("spindle_override_slider", status.spindle[0].override, spindle_actions.override)):
            slider = getattr(self, name, None)
            if slider is None:
                continue
            slider.valueChanged.disconnect()
            slider.valueChanged.connect(
                lambda v, value=value, send=send: None if v == int(value.getValue() * 100) else send(v))
