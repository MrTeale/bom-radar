import os
import sys

# Make `import handler` resolve to the handler.py at the repo root.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
