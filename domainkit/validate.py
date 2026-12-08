"""Validate a domain repository without building anything.

Checks the domain config, the vendored kit version, every tracked release
manifest, the SHA256SUMS files and the release index. Only tracked text files
are inspected, so this runs in CI where binary artifacts are absent.

    python tools/validate_repo.py
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SUPPORTED_SCHEMAS = {
    "nexaloid.domain.release.v2",
    "nexaloid.domain.release.v1",
    "nexaloid.finance.release.v1",
}
# v3 compresses the lexicon blobs; v2 stays accepted so published bundles keep validating.
SUPPORTED_ARTIFACT_FORMATS = {"nxbmes.v2", "nxbmes.v3"}
LEGACY_ARTIFACT_FORMATS = {"ES01"}
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
# ">=1.0,<2" style requirement, which is what new releases declare.
CORE_RANGE_RE = re.compile(r"^>=\d+(\.\d+){0,2}\s*,\s*<\d+(\.\d+){0,2}$")
# Release directories are dates now; the identifier carries no compatibility meaning.
RELEASE_DATE_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}$")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def parse_sums(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise ValueError(f"malformed SHA256SUMS line: {line!r}")
        entries[parts[1].strip()] = parts[0]
    return entries


def core_plugin_abi() -> int | None:
    """The plugin ABI the sibling core accepts, or None when the core is not checked out.

    This used to be the literal 2, so the validator kept approving a config the core had already
    moved past — the same staleness that let an ABI-2 provider ship in a release while every gate
    was green.
    """
    loader = (
        Path(__file__).resolve().parents[2] / "Nexaloid" / "core" / "src" / "plugin" / "loader.zig"
    )
    if not loader.is_file():
        return None
    text = loader.read_text(encoding="utf-8")
    minimum = re.search(r"const min_abi_version = (\d+);", text)
    maximum = re.search(r"const max_abi_version = (\d+);", text)
    if not minimum or not maximum:
        return None
    low, high = int(minimum.group(1)), int(maximum.group(1))
    # A release targets one ABI, so only a single-version window can be stated as one number.
    return low if low == high else high


def _require_working_range_parser(failures: list[str]) -> None:
    """A parser that cannot read a range makes every compatibility check a no-op.

    The regex used to be anchored at the start, so `>=2.0,<3` parsed to None and a bundle
    claiming any range loaded on any core. Validate it here rather than discovering it again.
    """
    from . import loader

    parsed = loader._parse_version(">=2.0,<3")
    if parsed != (2, 0, 0):
        failures.append(
            f"domainkit.loader._parse_version('>=2.0,<3') returned {parsed!r}; "
            "core compatibility checks would be no-ops"
        )


def validate(root: Path, config: dict) -> tuple[list[str], list[str]]:
    failures: list[str] = []
    warnings: list[str] = []
    _require_working_range_parser(failures)
    name = config.get("name", "")
    compat = config.get("compat") or {}
    declared_core = str(compat.get("core", ""))
    # From 1.0 the declared requirement is an explicit range (">=1.0,<2"); the older bare
    # form ("0.1.35", meaning that major line) is still accepted so a hand-written config
    # from before the switch does not fail validation for the wrong reason.
    core_ok = bool(VERSION_RE.match(declared_core)) or bool(
        CORE_RANGE_RE.match(declared_core)
    )
    if not core_ok:
        failures.append(
            "config.compat.core must be a semantic version or a range such as '>=1.0,<2'"
        )
    expected_abi = core_plugin_abi()
    if expected_abi is None:
        warnings.append(
            "cannot read the core's plugin ABI; config.compat.plugin_abi was not checked"
        )
    elif compat.get("plugin_abi") != expected_abi:
        failures.append(
            f"config.compat.plugin_abi must be {expected_abi} (the ABI this core accepts)"
        )
    if compat.get("artifact_format") not in SUPPORTED_ARTIFACT_FORMATS:
        failures.append(
            f"config.compat.artifact_format {compat.get('artifact_format')!r} is not supported "
            f"(expected one of {sorted(SUPPORTED_ARTIFACT_FORMATS)})"
        )

    kit_version_path = root / "domainkit" / "VERSION"
    init_path = root / "domainkit" / "__init__.py"
    if kit_version_path.is_file() and init_path.is_file():
        declared = kit_version_path.read_text(encoding="utf-8").strip()
        match = re.search(r'KIT_VERSION = "([^"]+)"', init_path.read_text(encoding="utf-8"))
        if match and match.group(1) != declared:
            failures.append(f"kit version mismatch: VERSION={declared} __init__={match.group(1)}")
    else:
        failures.append("domainkit/VERSION or domainkit/__init__.py missing")

    releases_dir = root / config.get("output_dir", "releases")
    release_dirs = sorted(path for path in releases_dir.glob("*/release.json"))

    for section, key in (("dict", "path"), ("entity", "model"), ("entity", "cases"), ("entity", "manifest")):
        relative = config.get(section, {}).get(key)
        if not relative:
            failures.append(f"config.{section}.{key} is missing")
            continue
        if not (root / relative).is_file():
            message = f"configured file missing: {relative}"
            if key in {"path", "model"} or not release_dirs:
                warnings.append(message)
            else:
                failures.append(message)
    if not release_dirs:
        warnings.append("no release manifests found")

    for manifest_path in release_dirs:
        release_dir = manifest_path.parent
        label = release_dir.name
        try:
            manifest = read_json(manifest_path)
        except ValueError as error:
            failures.append(f"{label}: invalid JSON: {error}")
            continue
        if manifest.get("schema") not in SUPPORTED_SCHEMAS:
            failures.append(f"{label}: unsupported schema {manifest.get('schema')!r}")
        if name and manifest.get("name") != name:
            failures.append(f"{label}: name mismatch ({manifest.get('name')!r} != {name!r})")
        if manifest.get("date") != label:
            failures.append(f"{label}: date {manifest.get('date')!r} does not match directory")
        if not isinstance(manifest.get("compat"), dict) or not manifest["compat"].get("core"):
            failures.append(f"{label}: compat.core missing")
        else:
            manifest_format = manifest["compat"].get("artifact_format")
            if manifest_format in LEGACY_ARTIFACT_FORMATS:
                warnings.append(
                    f"{label}: legacy artifact_format {manifest_format!r}; releases after 0.9.0 must use nxbmes.v2 or nxbmes.v3"
                )
            elif manifest_format not in SUPPORTED_ARTIFACT_FORMATS:
                failures.append(f"{label}: unsupported artifact_format {manifest_format!r}")
        files = manifest.get("files") or []
        if not files:
            failures.append(f"{label}: files list is empty")
        file_map = {entry["path"]: entry.get("sha256", "") for entry in files}
        for key in ("dict", "entity"):
            info = manifest.get(key) or {}
            path, digest = info.get("path"), info.get("sha256", "")
            if path not in file_map:
                failures.append(f"{label}: {key} path {path!r} not listed in files")
            elif file_map[path] != digest:
                failures.append(f"{label}: {key} sha256 differs from files entry")
            if not SHA_RE.match(digest):
                failures.append(f"{label}: {key} sha256 is not a 64-char hex digest")
        sums_path = release_dir / "SHA256SUMS"
        if not sums_path.is_file():
            failures.append(f"{label}: SHA256SUMS missing")
        else:
            try:
                sums = parse_sums(sums_path)
            except ValueError as error:
                failures.append(f"{label}: {error}")
                sums = {}
            if sums != file_map:
                failures.append(f"{label}: SHA256SUMS does not match release.json files")

    index_path = releases_dir / "index.json"
    if index_path.is_file():
        index = read_json(index_path)
        entries = index.get("releases") or []
        versions = [entry.get("date") for entry in entries]
        if len(versions) != len(set(versions)):
            failures.append("index.json: duplicate dates")
        on_disk = {path.parent.name for path in release_dirs}
        for version in versions:
            if version not in on_disk:
                failures.append(f"index.json: {version} has no release directory")
        for version in on_disk - set(versions):
            failures.append(f"index.json: release {version} is not indexed")
        current = [entry for entry in entries if entry.get("status") == "current"]
        if len(current) > 1:
            failures.append("index.json: more than one current release")
        if entries and not current:
            failures.append("index.json: no current release")
    return failures, warnings


def main(default_config: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a domain repository.")
    parser.add_argument("--config", type=Path, default=default_config or Path("domain.json"))
    args = parser.parse_args()
    config_path = args.config.resolve()
    root = config_path.parent
    config = read_json(config_path)
    failures, warnings = validate(root, config)
    print(json.dumps({
        "config": str(config_path),
        "releases": len(list((root / config.get("output_dir", "releases")).glob("*/release.json"))),
        "failures": failures,
        "warnings": warnings,
    }, ensure_ascii=False, indent=2))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
