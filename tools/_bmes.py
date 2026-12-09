"""Cross-repository path resolution for the medical domain repo.

The medical repo owns domain data and medical-specific tooling; the generic trainer,
exporter and evaluator live in the sibling ``NexaloidBMES`` repository. Use
``$env:NEXALOID_BMES_DIR`` to override the location when the repositories are not
checked out side by side.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

MEDICAL_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = MEDICAL_ROOT.parent


def bmes_dir() -> Path:
    override = os.environ.get("NEXALOID_BMES_DIR")
    return Path(override) if override else WORKSPACE / "NexaloidBMES"


def add_bmes_tools() -> None:
    tools = str(bmes_dir() / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
