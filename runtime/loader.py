"""Thin wrapper exposing the vendored domainkit runtime loader."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from domainkit.loader import load_manifest, load_release_tokenizer  # noqa: E402,F401
