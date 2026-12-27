import sys

from app import SetupError, create_app

try:
    app = create_app()
except SetupError as exc:                      # unsafe or incomplete configuration: clear message, no traceback
    sys.stderr.write(f"\n[STARTUP REFUSED] {exc}\n\n")
    sys.exit(3)
