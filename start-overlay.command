#!/bin/bash
# macOS: double-click in Finder to open the floating record overlay.
# The macOS counterpart of start-overlay.bat. This Terminal window is the
# overlay's live log; closing it quits the overlay.
#
# Never run two interviews at once: the overlay and `app start` both refuse a
# second one, and this script first asks a running overlay to come forward.

cd "$(dirname "$0")" || exit 1
export PYTHONIOENCODING=utf-8
export PYTHONUTF8=1
PY=.venv/bin/python

if [ ! -x "$PY" ]; then
  echo "ERROR: $PY not found. Create the venv first, from this folder:"
  echo "  python3.12 -m venv .venv"
  echo "  .venv/bin/python -m pip install -r requirements.txt"
  read -r -p "Press Return to close." _
  exit 1
fi

if ! "$PY" -c "import tkinter" 2>/dev/null; then
  echo "ERROR: this Python has no Tk, which the overlay window needs."
  echo "With Homebrew: brew install python-tk@3.12 -- or use the python.org installer."
  read -r -p "Press Return to close." _
  exit 1
fi

# One overlay, ever: 0 means a running one was brought forward.
"$PY" -m app.overlay.single_instance && exit 0

"$PY" -u -m app overlay "$@"
status=$?
if [ $status -ne 0 ]; then
  echo
  echo "Overlay exited with an error. The log is in the logs folder."
  read -r -p "Press Return to close." _
fi
exit $status
