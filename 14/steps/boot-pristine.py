#!/usr/bin/env python3
"""Run 14/steps/install.py in its PRISTINE-BOOT diagnostic mode.

= WHY THIS IS A SEPARATE ENTRY POINT, AND NOT AN ENV VAR IN THE DISPATCH =================

`stage-python.yml` runs the stage by `easyvm-run-async "$matrix.script"` and passes only a fixed
set of `--var`s to it - there is no way for a caller to inject an arbitrary environment variable.
So the diagnostic is selected the same way every stage is selected: by WHICH FILE is the script.
A dispatch that wants the raw-recovery boot points `matrix.script` at this file; a real install
points it at `14/steps/install.py`. Nothing shared changes.

What it does is one line of state plus `install.py`'s own `run()`: boot the untouched Apple image,
press Return past OpenCore, watch the frame, save `pristine-boot.png`, and stop. No patch, no 9p,
no install. It answers "does this machine boot Sonoma at all", apart from "does our patch".
"""

from __future__ import annotations

import os
import pathlib
import runpy

os.environ["EASYVM_14_BOOT"] = "pristine"

runpy.run_path(str(pathlib.Path(__file__).with_name("install.py")), run_name="__main__")
