"""Import paths for the tests: the repository root (smartshaker_ble) and tools/."""

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent

for path in (ROOT, ROOT / "tools"):
    sys.path.insert(0, str(path))
