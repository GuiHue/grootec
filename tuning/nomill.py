"""Import this first in every test file. The tests simulate whole recordings: up to three minutes of full load on several cores and
600 MB. On the mill's real-time computer they are skipped, whoever starts them. There guide/tune.py plan checks the G-code.
Elsewhere they never reach the real toolcrib: made-up rounds of a test run once ended up there."""
import os
import shutil
import sys
import unittest
from pathlib import Path

if shutil.which("ethercat") or Path("/dev/EtherCAT0").exists() or Path("/sys/kernel/realtime").exists():
    if getattr(sys.modules["__main__"], "__spec__", None) is None:          # a test file started directly
        sys.exit("Diese Tests laufen nicht am Maschinenrechner.")
    raise unittest.SkipTest("Diese Tests laufen nicht am Maschinenrechner.")

os.environ["TOOLCRIB_CONFIG"] = os.devnull          # no address, so guide/tune.py sends nothing; subprocesses inherit it
