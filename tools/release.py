"""Thin wrapper around the vendored domainkit release builder."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from domainkit.releasekit import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(default_config=Path(__file__).resolve().parents[1] / "domain.json"))
