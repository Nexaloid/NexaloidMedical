"""Publish a built release to GitHub (tag + release assets).

Reads ``releases/<version>/release.json`` for the asset list so every file in the
bundle is uploaded. Requires the GitHub CLI (``gh``) authenticated for the
repository, or a ``GH_TOKEN`` environment variable.

Use ``--dry-run`` to print the commands without changing anything.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(command: list[str], dry_run: bool) -> None:
    print("+", " ".join(command))
    if dry_run:
        return
    result = subprocess.run(command, cwd=ROOT)
    if result.returncode != 0:
        raise SystemExit(f"command failed: {' '.join(command)}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish a built release.")
    parser.add_argument("--date", required=True)
    parser.add_argument("--notes", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    release_dir = ROOT / "releases" / args.date
    manifest_path = release_dir / "release.json"
    if not manifest_path.is_file():
        raise SystemExit(f"release bundle missing: {release_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not shutil.which("gh") and not args.dry_run:
        raise SystemExit("gh CLI not found; install it or upload the assets manually")

    tag = f"v{args.date}"
    assets = [str(release_dir / entry["path"]) for entry in manifest.get("files", [])]
    assets += [str(manifest_path), str(release_dir / "SHA256SUMS")]
    archive = ROOT / "releases" / f"{manifest['name']}-{args.date}.zip"
    if archive.is_file():
        assets.append(str(archive))

    run(["git", "tag", tag], args.dry_run)
    run(["git", "push", "origin", tag], args.dry_run)
    run(["gh", "release", "create", tag, "--title", tag, "--notes", args.notes or f"{manifest['name']} {tag}"], args.dry_run)
    run(["gh", "release", "upload", tag, *assets], args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
