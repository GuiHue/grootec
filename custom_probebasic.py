from probe_basic.probe_basic import ProbeBasic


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

        # Coolant buttons are used for MQL (flood) and air (mist) on this machine.
        for name, text in (("flood_button", "MQL"), ("mist_button", "Air")):
            button = getattr(self, name, None)
            if button is not None:
                button.setText(text)
