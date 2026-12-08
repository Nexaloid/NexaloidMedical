#!/usr/bin/env python3
"""Verify that published release bundles have not been altered since they were built.

A published bundle is immutable. Two things were missing before this check existed:

* `files[]` in `release.json` lists the payload, and `SHA256SUMS` repeats it, so an edit to a
  dictionary, an artifact, or a provider binary is detectable — but nothing compared either list
  against the bytes on disk.
* The manifest itself is not in `files[]`, so `release.json` could be edited to claim any
  compatibility it liked and no checksum would notice. That is exactly what happened to
  `releases/2026.12.01` and `2026.12.02`: both were rewritten to say `plugin_abi: 4` while still
  carrying ABI-2 providers. The index now records `manifest_sha256`, and this check enforces it.

    python tools/check_release_integrity.py
    python tools/check_release_integrity.py --record-missing-hashes
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_release(release_dir: Path, index_entry: dict | None) -> list[str]:
    problems: list[str] = []
    manifest_path = release_dir / "release.json"
    if not manifest_path.is_file():
        return [f"{release_dir.name}: no release.json"]

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    listed: set[str] = set()
    for entry in manifest.get("files", []):
        relative = entry.get("path", "")
        listed.add(relative)
        path = release_dir / relative
        if not path.is_file():
            problems.append(f"{release_dir.name}: {relative} is listed but missing")
            continue
        if sha256(path) != entry.get("sha256"):
            problems.append(f"{release_dir.name}: {relative} does not match its recorded sha256")
        if path.stat().st_size != entry.get("bytes"):
            problems.append(f"{release_dir.name}: {relative} size differs from the manifest")

    # Nothing may be added to a published bundle either.
    on_disk = {
        str(path.relative_to(release_dir)).replace("\\", "/")
        for path in release_dir.rglob("*")
        if path.is_file()
    }
    for extra in sorted(on_disk - listed - {"release.json", "SHA256SUMS", "README.md"}):
        problems.append(f"{release_dir.name}: {extra} is not in the manifest")

    sums_path = release_dir / "SHA256SUMS"
    if not sums_path.is_file():
        problems.append(f"{release_dir.name}: no SHA256SUMS")
    else:
        sums = {}
        for line in sums_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            digest, _, relative = line.partition("  ")
            sums[relative] = digest
        if sums != {entry["path"]: entry["sha256"] for entry in manifest.get("files", [])}:
            problems.append(f"{release_dir.name}: SHA256SUMS disagrees with the manifest")

    if index_entry is not None:
        expected = index_entry.get("manifest_sha256")
        if expected is None:
            problems.append(
                f"{release_dir.name}: the index does not record manifest_sha256, so the manifest "
                "itself is unverified"
            )
        elif sha256(manifest_path) != expected:
            problems.append(
                f"{release_dir.name}: release.json does not match the hash recorded at release time"
            )
        dict_sha = manifest.get("dict", {}).get("sha256")
        if dict_sha and index_entry.get("dict_sha256") not in (None, dict_sha):
            problems.append(f"{release_dir.name}: the index and manifest disagree on the dictionary")
        entity_sha = manifest.get("entity", {}).get("sha256")
        if entity_sha and index_entry.get("entity_sha256") not in (None, entity_sha):
            problems.append(f"{release_dir.name}: the index and manifest disagree on the entity model")

    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--record-missing-hashes",
        action="store_true",
        help="write manifest_sha256 into index entries that predate the field",
    )
    args = parser.parse_args()

    index_path = ROOT / "releases" / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.is_file() else {"releases": []}
    entries = {entry.get("path"): entry for entry in index.get("releases", [])}

    if args.record_missing_hashes:
        changed = False
        for entry in index.get("releases", []):
            manifest_path = ROOT / "releases" / str(entry.get("path")) / "release.json"
            if entry.get("manifest_sha256") is None and manifest_path.is_file():
                entry["manifest_sha256"] = sha256(manifest_path)
                changed = True
                print(f"recorded manifest_sha256 for {entry.get('path')}")
        if changed:
            index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    problems: list[str] = []
    releases = sorted((ROOT / "releases").glob("*/release.json"))
    for manifest_path in releases:
        release_dir = manifest_path.parent
        problems.extend(check_release(release_dir, entries.get(release_dir.name)))

    for problem in problems:
        print(f"INTEGRITY  {problem}")
    print(f"{len(releases)} release(s) checked, {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())