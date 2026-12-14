import sys
from pathlib import Path

# Make tests/helpers.py importable and use the in-tree package without installing.
sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[1]))
