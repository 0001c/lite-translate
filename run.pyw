"""Silent background entry point for LiteTranslate (launch with pythonw.exe)."""

import os
import sys

# Ensure project root is on sys.path and cwd even when launched from Windows startup
_ROOT = os.path.dirname(os.path.abspath(__file__))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
try:
    os.chdir(_ROOT)
except OSError:
    pass

from lite_translate.app import main

if __name__ == "__main__":
    main()
