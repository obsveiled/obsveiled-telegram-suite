from pathlib import Path
import os
import runpy
import sys

ROOT = Path(__file__).resolve().parent
MODULE = ROOT / "modules" / "board_monitor"

os.chdir(MODULE)
sys.path.insert(0, str(MODULE))

runpy.run_module("app.suite_runtime", run_name="__main__")
