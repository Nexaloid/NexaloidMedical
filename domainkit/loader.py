"""Load a Nexaloid domain release bundle into a Nexaloid tokenizer.

Usage:

    import sys
    sys.path.insert(0, "path/to/domain-repo")          # so ``domainkit`` is importable
    from domainkit.loader import load_release_tokenizer

    tokenizer, manifest = load_release_tokenizer(
        release_dir=Path("path/to/domain-repo/releases/2026.12.01"),
        nexaloid_dir=Path("path/to/Nexaloid"),
    )

The bundle must be self-contained: the provider binary ships under ``lib/<platform>/`` and
no external plugin path is accepted, so there is exactly one way to install a release.

The loader verifies, before configuring the tokenizer:

* the release schema and every file hash listed in ``release.json``;
* the entity artifact magic (``NXBMES01``) and, when the artifact manifest is
  available, that its recorded ``artifact_sha256`` matches the artifact;
* the declared ``compat.artifact_format`` against the artifact manifest;
* the native core version against ``compat.core`` via the core's own
  ``nx_core_satisfies`` (which accepts a range such as ``>=1.0,<2``). Source builds
  that report a ``dev`` version are exempt.

Loading then goes through the native one-call loader, so the domain dictionary carries
``domain_dict`` provenance rather than ``user_dict`` - the two differ in the lattice, where
only ``base_dict`` and ``domain_dict`` spans take part in the same-span score comparison.

A mismatch raises instead of silently falling back. A plugin that fails to load
is reported with the artifact's proposal-gate size and the minimum plugin
source revision, because artifacts produced after 2026-11-25 need a plugin with
a dynamic proposal gate; release packages built before that revision reject
artifacts with more than 256 gate groups with a bare "plugin error".
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import sys
from pathlib import Path

SUPPORTED_SCHEMAS = {
    "nexaloid.domain.release.v2",
    "nexaloid.domain.release.v1",
    "nexaloid.finance.release.v1",
}
ARTIFACT_MAGIC = b"NXBMES01"
# ``ES01`` is the value used by the 0.9.0 release metadata; it never matched the
# real artifact format. Accept it for published bundles, but require new
# releases to declare ``nxbmes.v2``.
LEGACY_ARTIFACT_FORMATS = {"ES01"}
PLUGIN_REVISION_HINT = "Nexaloid commit 3c167da (2026-11-25) or newer"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(release_dir: Path, verify: bool = True) -> dict:
    manifest = json.loads((release_dir / "release.json").read_text(encoding="utf-8"))
    if manifest.get("schema") not in SUPPORTED_SCHEMAS:
        raise ValueError(f"unsupported release schema: {manifest.get('schema')}")
    if verify:
        for entry in manifest.get("files", []):
            path = release_dir / entry["path"]
            if not path.is_file():
                raise FileNotFoundError(
                    f"release file missing: {path}. Release bundles do not track binaries; "
                    "download and extract the GitHub release zip first."
                )
            actual = sha256(path)
            if actual != entry["sha256"]:
                raise ValueError(
                    f"release file hash mismatch: {entry['path']} expected {entry['sha256']} got {actual}"
                )
    return manifest


def _native_library(nexaloid_dir: Path) -> Path:
    override = os.environ.get("NEXALOID_LIB")
    if override:
        return Path(override)
    if sys.platform == "win32":
        return nexaloid_dir / "core" / "zig-out" / "bin" / "nexaloid.dll"
    if sys.platform == "darwin":
        return nexaloid_dir / "core" / "zig-out" / "lib" / "libnexaloid.dylib"
    return nexaloid_dir / "core" / "zig-out" / "lib" / "libnexaloid.so"


def native_runtime_version(nexaloid_dir: Path) -> str | None:
    """Return the native ``nx_runtime_version()`` string, or None if unavailable."""
    library = _native_library(nexaloid_dir)
    if not library.is_file():
        return None
    try:
        native = ctypes.CDLL(str(library))
        native.nx_runtime_version.restype = ctypes.c_char_p
        return native.nx_runtime_version().decode("utf-8")
    except (OSError, AttributeError):
        return None


def _parse_version(text: str) -> tuple[int, int, int] | None:
    """Read the lower bound out of a version or range string.

    Release manifests declare ranges (`>=2.0,<3`), so anchoring the match at the start
    silently returned None and turned the compatibility check into a no-op -- a bundle could
    claim `>=1.0,<2` and still load on a 2.0 runtime. Find the first version anywhere.
    """
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text.strip())
    if not match:
        return None
    major, minor = int(match.group(1)), int(match.group(2))
    patch = int(match.group(3)) if match.group(3) is not None else 0
    return (major, minor, patch)


def native_core_satisfies(nexaloid_dir: Path, required: str) -> bool | None:
    """Ask the native core whether it satisfies ``required``.

    Returns None when the library or the symbol is unavailable, letting the caller decide
    how strict to be. Delegating here is deliberate: the rule used to be re-implemented in
    Python, Zig and Rust, and the three had drifted apart.
    """
    library = _native_library(nexaloid_dir)
    if not library.is_file():
        return None
    try:
        native = ctypes.CDLL(str(library))
        native.nx_core_satisfies.restype = ctypes.c_int
        native.nx_core_satisfies.argtypes = [ctypes.c_char_p]
        return bool(native.nx_core_satisfies(required.encode("utf-8")))
    except (OSError, AttributeError):
        return None


def check_core_compat(manifest: dict, nexaloid_dir: Path) -> None:
    """Raise when the native core does not satisfy the declared requirement."""
    required_text = (manifest.get("compat") or {}).get("core")
    if not required_text:
        return
    actual_text = native_runtime_version(nexaloid_dir)
    if not actual_text:
        return
    verdict = native_core_satisfies(nexaloid_dir, str(required_text))
    if verdict is None:
        # An older core that predates the symbol: fall back to the legacy comparison rather
        # than silently accepting a bundle it may not be able to load.
        required = _parse_version(str(required_text).split(",")[0].lstrip(">="))
        actual = _parse_version(actual_text)
        if required is None or actual is None or "dev" in actual_text:
            return
        verdict = actual[0] == required[0] and actual >= required
    if not verdict:
        raise RuntimeError(
            f"release requires core {required_text}, native runtime is {actual_text}"
            + _unreleased_line_hint(required_text, actual_text)
        )


def _unreleased_line_hint(required_text: str, actual_text: str) -> str:
    """Explain a dated-vs-semver mismatch instead of printing two unexplained version strings.

    A dated runtime (2026.1202.9) and a semver runtime (2.4.0) are different lines, and the dated
    one is what a release publishes today. Without this, a reader cannot tell whether the bundle or
    the installation is wrong.
    """
    required = _parse_version(str(required_text))
    actual = _parse_version(str(actual_text))
    if required is None or actual is None:
        return ""
    if actual[0] >= 2000 and required[0] < 2000:
        return (
            "; the published runtime reports the dated release line, so this bundle needs the "
            "2.x line: build the core from source (cd core; zig build -Doptimize=ReleaseFast) "
            "or use a bundle whose compat.core accepts the dated runtime"
        )
    return ""


def _artifact_manifest(release_dir: Path, manifest: dict) -> dict:
    relative = (manifest.get("entity") or {}).get("manifest")
    if not relative:
        return {}
    path = release_dir / relative
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def check_artifact(release_dir: Path, manifest: dict, artifact: Path) -> None:
    """Verify the artifact magic, its manifest hash, and the declared format."""
    with artifact.open("rb") as handle:
        magic = handle.read(len(ARTIFACT_MAGIC))
    if magic != ARTIFACT_MAGIC:
        raise ValueError(f"unsupported entity artifact magic {magic!r} in {artifact.name}")

    artifact_manifest = _artifact_manifest(release_dir, manifest)
    recorded = artifact_manifest.get("artifact_sha256")
    if recorded:
        actual_sha = sha256(artifact)
        if recorded != actual_sha:
            raise ValueError(
                f"artifact manifest does not describe {artifact.name}: expected {recorded} got {actual_sha}"
            )

    declared = (manifest.get("compat") or {}).get("artifact_format")
    actual = artifact_manifest.get("artifact_format")
    if declared and actual and declared != actual and declared not in LEGACY_ARTIFACT_FORMATS:
        raise ValueError(f"release declares artifact format {declared!r}; artifact is {actual!r}")


def _plugin_failure_hint(release_dir: Path, manifest: dict) -> str:
    artifact_manifest = _artifact_manifest(release_dir, manifest)
    gate = artifact_manifest.get("proposal_gate") or {}
    gate_parts = [
        f"{key}={gate[key]}"
        for key in ("capacity", "pair_count", "triple_count")
        if key in gate
    ]
    gate_text = f" (proposal gate: {', '.join(gate_parts)})" if gate_parts else ""
    return (
        f"entity plugin failed to load{gate_text}. This artifact needs a plugin built from "
        f"{PLUGIN_REVISION_HINT}; older packages reject artifacts whose proposal gate has "
        "more than 256 groups with a bare 'plugin error'."
    )


def _import_nexaloid(nexaloid_dir: Path):
    sys.path.insert(0, str(nexaloid_dir / "bindings" / "python" / "src"))
    library = _native_library(nexaloid_dir)
    os.environ.setdefault("NEXALOID_LIB", str(library))
    from nexaloid import Tokenizer  # noqa: PLC0415

    return Tokenizer


def _host_platform() -> str:
    import platform

    system = platform.system().lower()
    os_name = {"windows": "windows", "darwin": "macos", "linux": "linux"}.get(system, system)
    machine = platform.machine().lower()
    arch = "arm64" if machine in {"arm64", "aarch64"} else "x64"
    return f"{os_name}-{arch}"


def bundled_plugin(release_dir: Path, manifest: dict, platform_key: str | None = None) -> Path | None:
    """Return the provider binary shipped inside the bundle, if any.

    Bundles built with a bundled provider are self-contained; older ones are not and the
    caller must still pass `plugin_path`.
    """
    key = platform_key or _host_platform()
    for entry in manifest.get("plugins") or []:
        platforms = entry.get("platforms") or {}
        binary = platforms.get(key)
        if binary is None and len(platforms) == 1:
            binary = next(iter(platforms.values()))
        if binary is None:
            continue
        path = release_dir / binary["path"]
        if path.is_file():
            return path
    return None


def load_release_tokenizer(release_dir: Path, nexaloid_dir: Path, base_dict: Path | None = None):
    """Load a published bundle through the native one-call loader.

    The domain dictionary goes through the native domain path rather than ``load_userdict``.
    That is not cosmetic: only ``base_dict`` and ``domain_dict`` spans take part in the
    lattice's same-span score comparison, so a word loaded as a user entry can be replaced
    by a plugin candidate that does not actually beat it. Loading a released bundle as user
    words therefore produced different segmentation from every other consumer of the same
    bundle.

    Verification stays here, ahead of the load, because this module validates every declared
    hash (dictionary, artifact, provider) while the native loader only checks the provider it
    loads. ``verify=False`` communicates that split instead of repeating a weaker check.

    A provider from outside the bundle is no longer accepted: every current release ships
    its own under ``lib/<platform>/``, and mixing an external binary with a bundled
    dictionary is what made the two install paths disagree in the first place.
    """
    manifest = load_manifest(release_dir)
    artifact = release_dir / manifest["entity"]["path"]
    check_artifact(release_dir, manifest, artifact)
    check_core_compat(manifest, nexaloid_dir)
    if not manifest.get("plugins"):
        raise RuntimeError(
            f"{release_dir.name}: release.json declares no bundled provider; rebuild the "
            "release with --plugin so the bundle is self-contained"
        )

    tokenizer_class = _import_nexaloid(nexaloid_dir)
    base = base_dict or (nexaloid_dir / "data" / "dict" / "nexaloid.tsv")
    tokenizer = tokenizer_class(dict_path=base)
    try:
        tokenizer.load_domain_bundle(release_dir, {"verify": False})
    except Exception as error:  # noqa: BLE001 - re-raised with the release context
        tokenizer.close()
        raise RuntimeError(f"{_plugin_failure_hint(release_dir, manifest)} Original error: {error}") from error
    return tokenizer, manifest
