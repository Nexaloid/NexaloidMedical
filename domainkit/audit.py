"""Audit a published release against its manifest.

GitHub release assets are flat files, so the bundle's ``dict/`` and ``entity/``
prefixes are dropped on upload. This tool maps each ``SHA256SUMS`` entry to the
downloaded asset by basename, verifies the digest, and compares the downloaded
``release.json`` with the copy tracked in the repository.

    python tools/audit_release.py --release-dir dist --date 2026.12.01
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from domainkit.validate import parse_sums


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main(default_config: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit a published release bundle.")
    parser.add_argument("--release-dir", type=Path, required=True)
    parser.add_argument("--date", required=True)
    parser.add_argument("--config", type=Path, default=default_config or Path("domain.json"))
    args = parser.parse_args()

    dist = args.release_dir.resolve()
    root = args.config.resolve().parent
    config = json.loads(args.config.read_text(encoding="utf-8")) if args.config.is_file() else {}
    failures: list[str] = []
    checked: list[str] = []

    sums_path = dist / "SHA256SUMS"
    manifest_path = dist / "release.json"
    if not sums_path.is_file():
        raise SystemExit(f"SHA256SUMS missing in {dist}")
    if not manifest_path.is_file():
        raise SystemExit(f"release.json missing in {dist}")

    sums = parse_sums(sums_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    published_files = {entry["path"]: entry.get("sha256", "") for entry in manifest.get("files", [])}
    if sums != published_files:
        failures.append("published SHA256SUMS does not match release.json files")

    by_name: dict[str, list[Path]] = {}
    for path in dist.rglob("*"):
        if path.is_file():
            by_name.setdefault(path.name, []).append(path)

    for relative, expected in sums.items():
        direct = dist / relative
        if direct.is_file():
            candidates = [direct]
        else:
            candidates = by_name.get(Path(relative).name, [])
        if len(candidates) != 1:
            failures.append(f"{relative}: expected exactly one downloaded asset named {Path(relative).name}, found {len(candidates)}")
            continue
        actual = sha256(candidates[0])
        if actual != expected:
            failures.append(f"{relative}: hash mismatch (expected {expected}, got {actual})")
        else:
            checked.append(relative)

    if manifest.get("date") != args.date:
        failures.append(f"downloaded manifest date {manifest.get('date')!r} != {args.date!r}")
    if config.get("name") and manifest.get("name") != config["name"]:
        failures.append(f"downloaded manifest name {manifest.get('name')!r} != {config['name']!r}")
    for section in ("dict", "entity"):
        info = manifest.get(section) or {}
        relative, digest = info.get("path"), info.get("sha256", "")
        if relative in sums and sums[relative] != digest:
            failures.append(f"downloaded release.json {section} sha differs from SHA256SUMS")

    tracked = root / config.get("output_dir", "releases") / args.date / "release.json"
    if tracked.is_file():
        tracked_manifest = json.loads(tracked.read_text(encoding="utf-8"))
        for section in ("dict", "entity"):
            tracked_sha = (tracked_manifest.get(section) or {}).get("sha256")
            published_sha = (manifest.get(section) or {}).get("sha256")
            if tracked_sha != published_sha:
                failures.append(f"{section}: tracked manifest sha {tracked_sha} != published {published_sha}")
        tracked_files = {entry["path"]: entry.get("sha256") for entry in tracked_manifest.get("files", [])}
        # Provider binaries under lib/ are compiled on the publishing host and are not part of
        # the tracked repository, so a rebuild on another toolchain legitimately differs.
        # The entity manifest embeds build paths (artifact/model) and is not reproducible
        # across machines either. ci_release applies the same two exemptions; the plugins
        # section still carries the binary hashes.
        def verifiable(path: str) -> bool:
            return not path.startswith("lib/") and not path.endswith(".manifest.json")

        tracked_files = {
            path: digest for path, digest in tracked_files.items() if verifiable(path)
        }
        published_files = {
            path: digest for path, digest in published_files.items() if verifiable(path)
        }
        if tracked_files != published_files:
            failures.append("tracked release.json files do not match the published bundle")
    else:
        failures.append(f"tracked manifest missing: {tracked}")

    print(json.dumps({
        "release_dir": str(dist),
        "date": args.date,
        "checked_files": len(checked),
        "failures": failures,
    }, ensure_ascii=False, indent=2))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
