"""Run CPclaw's standalone upstream tests under the backend's pytest as well."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
