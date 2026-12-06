# SPDX-License-Identifier: MPL-2.0
"""pytest bootstrap: ensure the package root is importable under python -I."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
