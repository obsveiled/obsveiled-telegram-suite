from pathlib import Path
import os
import runpy
import sys

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
MODULE = ROOT / "modules" / "board_monitor"

# Load SillyDev's root .env before changing directory.
load_dotenv(ROOT / ".env", override=False)

os.chdir(MODULE)
sys.path.insert(0, str(MODULE))

runpy.run_module("app.suite_runtime", run_name="__main__")