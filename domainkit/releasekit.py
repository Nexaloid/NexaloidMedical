"""Generic domain release builder (date-based).

Driven by ``domain.json`` in the domain repository root. The config describes how
to build and gate the dictionary and the entity artifact; this module assembles a
dated runtime bundle, writes release.json / SHA256SUMS, updates the release
index and optionally zips the result.

Gate commands receive placeholders substituted from the config and the build
state. Any non-zero exit aborts the release before a bundle is published.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

KIT_VERSION = "1.0.0"
ENTITY_GATE_DEFAULT_THRESHOLDS = {
    "min_decoder_f1": "0.78",
    "min_decoder_precision": "0.82",
    "min_runtime_precision": "0.90",
    "min_runtime_f1": "0.62",
}


def host_platform() -> str:
    """Platform key used by the C loader to pick a bundled provider binary."""
    system = platform.system().lower()
    os_name = {"windows": "windows", "darwin": "macos", "linux": "linux"}.get(system, system)
    machine = platform.machine().lower()
    arch = "arm64" if machine in {"arm64", "aarch64"} else "x64"
    return f"{os_name}-{arch}"


def platform_for_plugin(path: Path, declared: str | None) -> str:
    if declared:
        return declared
    suffix = path.suffix.lower()
    os_name = {".dll": "windows", ".dylib": "macos", ".so": "linux"}.get(suffix)
    if os_name is None:
        raise SystemExit(f"cannot infer the platform of {path}; use --plugin '<platform>=<path>'")
    return f"{os_name}-{host_platform().split('-', 1)[1]}"


def parse_plugin_specs(values: list[str]) -> list[tuple[str, Path]]:
    """Parse repeated ``--plugin`` values.

    Accepts a bare path (platform inferred from the file extension plus the host
    architecture) or an explicit ``<platform>=<path>`` pair, so a release can carry
    one binary per target.
    """
    specs: list[tuple[str, Path]] = []
    for raw in values:
        text = str(raw)
        declared = None
        if "=" in text:
            candidate, rest = text.split("=", 1)
            if not Path(text).exists() and rest and "-" in candidate and len(candidate) <= 32:
                declared = candidate
                text = rest
        path = Path(text).resolve()
        if not path.is_file():
            raise SystemExit(f"plugin binary not found: {path}")
        specs.append((platform_for_plugin(path, declared), path))
    return specs


def plugin_identity(path: Path) -> str:
    """Platform-independent provider name for a binary path.

    Unix binaries carry a ``lib`` prefix that Windows ones do not, so the same provider
    supplied for both platforms would otherwise become two manifest entries - and a loader
    that falls back to the only declared platform would pick the binary it cannot load.
    """
    stem = path.stem
    if str(path).endswith((".so", ".dylib")) and stem.startswith("lib"):
        stem = stem[3:]
    return stem


def bundled_plugin_entries(specs: list[tuple[str, Path]], artifact_reference: str, config: dict, abi_version: int) -> list[dict]:
    """Build the ``plugins`` manifest entries for the bundled provider binaries.

    One entry per provider with a platform map, so a consumer can either let the C
    loader pick the right binary or read the path itself. Binaries are grouped by
    ``plugin_identity`` so the same provider built for several platforms stays one entry.
    """
    by_name: dict[str, dict] = {}
    for platform_key, path in specs:
        name = plugin_identity(path)
        entry = by_name.setdefault(
            name,
            {
                "name": name,
                "kind": "candidate_provider",
                "abi_version": abi_version,
                "artifact": artifact_reference,
                "config": config,
                "platforms": {},
            },
        )
        entry["platforms"][platform_key] = {
            "path": f"lib/{platform_key}/{path.name}",
            "sha256": sha256(path),
        }
    return list(by_name.values())


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)



def resolve_dir(value: str | None, root: Path, env: str) -> Path | None:
    override = os.environ.get(env)
    if override:
        return Path(override).resolve()
    if not value:
        return None
    path = Path(value)
    return (path if path.is_absolute() else (root / path)).resolve()

def git_commit(repo: Path) -> str | None:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            text=True, capture_output=True, check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def render(command: list[str], values: dict[str, str]) -> list[str]:
    return [str(part).format(**values) for part in command]


def run(command: list[str], cwd: Path, capture: bool = False) -> str:
    result = subprocess.run(
        command, cwd=cwd, text=True, encoding="utf-8", errors="replace", capture_output=capture
    )
    if result.returncode != 0:
        output = (result.stdout or "") + (result.stderr or "")
        raise SystemExit(f"command failed ({result.returncode}): {' '.join(command)}\n{output[-4000:]}")
    return (result.stdout or "") if capture else ""


def parse_gate_metrics(text: str) -> dict:
    metrics: dict = {}
    decoder = re.search(r"decoder\s+P=([\d.]+)\s+R=([\d.]+)\s+F1=([\d.]+)", text)
    if decoder:
        metrics["decoder"] = {
            "precision": float(decoder.group(1)),
            "recall": float(decoder.group(2)),
            "f1": float(decoder.group(3)),
        }
    runtime = re.search(
        r"runtime\s+margin=(\d+)\s+tp=(\d+)\s+fp=(\d+)\s+fn=(\d+)\s+P=([\d.]+)\s+R=([\d.]+)\s+F1=([\d.]+)",
        text,
    )
    if runtime:
        metrics["runtime"] = {
            "margin": int(runtime.group(1)),
            "tp": int(runtime.group(2)),
            "fp": int(runtime.group(3)),
            "fn": int(runtime.group(4)),
            "precision": float(runtime.group(5)),
            "recall": float(runtime.group(6)),
            "f1": float(runtime.group(7)),
        }
    return metrics


def release_readme(config: dict, manifest: dict) -> str:
    name = config["name"]
    release_date = manifest["date"]
    dict_info = manifest["dict"]
    entity_info = manifest["entity"]
    compat = manifest["compat"]
    plugins = manifest.get("plugins") or []
    entity_manifest_path = entity_info.get("manifest")
    entity_manifest_row = (
        f"| `{entity_manifest_path}` | 产物清单 |\n" if entity_manifest_path else ""
    )
    if plugins:
        rows = []
        for entry in plugins:
            for platform_key, binary in sorted((entry.get("platforms") or {}).items()):
                rows.append(f"| `{binary['path']}` | 解码器插件（{platform_key}），SHA256 `{binary['sha256']}` |")
        plugin_table = "\n".join(rows)
        plugin_note = (
            "本包自带插件二进制，装载时无需另外提供插件路径。\n"
        )
    else:
        plugin_table = "| — | 本包未内置插件二进制，需另行提供 |"
        plugin_note = "本包未内置插件二进制，装载时需自行提供插件路径。\n"
    return f"""# {name} {release_date}

Nexaloid 领域发行包（运行时）。包含领域词典、实体产物，以及可选的插件二进制；不含训练数据。

## 内容

| 文件 | 说明 |
|---|---|
| `{dict_info['path']}` | 领域词典，{dict_info['terms']} 词，SHA256 `{dict_info['sha256']}` |
| `{entity_info['path']}` | 实体产物，SHA256 `{entity_info['sha256']}` |
{entity_manifest_row}{plugin_table}
| `release.json` | 版本、兼容性、校验和、指标、构建来源 |
| `SHA256SUMS` | 全部文件校验和 |

## 使用

一个调用即可装载词典与插件（校验文件、检查核心版本、按平台选插件）：

```c
NxStatus status = nx_load_domain_bundle(engine, "<release-dir>", NULL);
```

```python
tokenizer.load_domain_bundle("<release-dir>")
```

{plugin_note}- 下游服务：把发行包目录传给对应的 release 配置项（例如 `FINOWTH_NEXALOID_FINANCE_RELEASE`）。

## 兼容性

- 核心版本 `{compat['core']}`
- 插件 ABI `{compat['plugin_abi']}`
- 产物格式 `{compat['artifact_format']}`

不满足兼容性时加载会直接报错，不会静默降级。
"""


def error_line(result) -> str:
    """The one line of a traceback that says what went wrong.

    Taking the tail of stderr hands back a caret marker and a file path, which is the least
    informative part of the report; the exception line is what a reader needs.
    """
    output = (result.stderr or result.stdout or "").strip().splitlines()
    for line in reversed(output):
        stripped = line.strip()
        if not stripped or stripped.startswith(("^", "~", "File ", "Traceback")):
            continue
        if stripped.startswith(("raise ", "return ", "self.", "super(")):
            continue
        return stripped[:300]
    return "\n".join(output[-6:])[:300]


def load_bundle_with_core(release_dir: Path, config: dict, root: Path) -> None:
    """Load a freshly written bundle through the Python binding.

    A bundle that cannot be loaded is not a release, and the only way to know is to load it.
    """
    import subprocess
    import sys

    core = resolve_dir(config.get("core_dir"), root, "NEXALOID_CORE_DIR")
    script = (
        "import sys\n"
        "sys.path.insert(0, r'%s')\n"
        "from nexaloid import Tokenizer\n"
        "t = Tokenizer()\n"
        "try:\n"
        "    t.load_domain_bundle(r'%s')\n"
        "    print('bundle loaded:', [p['name'] for p in t.plugins()])\n"
        "finally:\n"
        "    t.close()\n"
    ) % ((core / "bindings" / "python" / "src"), release_dir)
    result = subprocess.run([sys.executable, "-c", script], text=True, capture_output=True)
    if result.returncode != 0:
        raise SystemExit(f"the release bundle cannot be loaded: {error_line(result)}")
    print(result.stdout.strip())


def main(default_config: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a domain release bundle from domain.json.")
    parser.add_argument("--config", type=Path, default=default_config or Path("domain.json"))
    parser.add_argument("--date", required=True, help="Release date, YYYY.MM.DD")
    parser.add_argument("--plugin", type=Path, action="append", default=[], help="provider binary to bundle; repeat once per platform, optionally as '<platform>=<path>'")
    parser.add_argument("--margin", type=float, default=None)
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--skip-dict-build", action="store_true", help="reuse the committed dictionary")
    parser.add_argument("--skip-gates", action="store_true")
    parser.add_argument("--out", type=Path, default=None, help="output directory (default: config output_dir)")
    parser.add_argument("--no-zip", action="store_true")
    args = parser.parse_args()

    config_path = args.config.resolve()
    root = config_path.parent
    config = json.loads(config_path.read_text(encoding="utf-8"))
    name = config["name"]
    short = name.split("-", 1)[1] if "-" in name else name
    out_dir = (args.out.resolve() if args.out else root / config.get("output_dir", "releases"))
    if re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", args.date) is None:
        raise SystemExit(f"release date must look like YYYY.MM.DD, got {args.date!r}")
    release_dir = out_dir / args.date
    if release_dir.exists():
        raise SystemExit(f"release directory already exists: {release_dir}")

    dict_cfg = config.get("dict", {})
    entity_cfg = config.get("entity", {})
    compat = config.get("compat", {"core": "0.1.30", "plugin_abi": 2, "artifact_format": "nxbmes.v3"})
    margin = args.margin if args.margin is not None else float(entity_cfg.get("min_margin", 90))

    model = (root / entity_cfg["model"]).resolve() if entity_cfg.get("model") else None
    dict_source = (root / dict_cfg["path"]).resolve() if dict_cfg.get("path") else None
    cases = (root / entity_cfg["cases"]).resolve() if entity_cfg.get("cases") else None
    bmes = resolve_dir(config.get("bmes_dir"), root, "NEXALOID_BMES_DIR")
    core = resolve_dir(config.get("core_dir"), root, "NEXALOID_CORE_DIR")
    work = Path(tempfile.mkdtemp(prefix=f"{name}-{args.date}-"))
    artifact = work / f"entity_bmes_{short}.nxbmes"
    artifact_manifest = work / f"entity_bmes_{short}.manifest.json"
    plugin_specs = parse_plugin_specs([str(item) for item in args.plugin])
    # Gates dlopen the provider, so they must use the binary for this host; a bundle can
    # carry several platforms and the first entry is not necessarily loadable here.
    host = host_platform()
    gate_spec = next((spec for spec in plugin_specs if spec[0] == host), None)
    plugin = (gate_spec or plugin_specs[0])[1] if plugin_specs else (
        Path(config["plugin"]).resolve() if config.get("plugin") else None
    )
    if plugin is not None and not plugin_specs:
        plugin_specs = [(platform_for_plugin(plugin, None), plugin)]

    values = {
        "root": str(root),
        "bmes": str(bmes or ""),
        "core": str(core or ""),
        "model": str(model or ""),
        "dict": str(dict_source or ""),
        "artifact": str(artifact),
        "artifact_manifest": str(artifact_manifest),
        "cases": str(cases or ""),
        "plugin": str(plugin or ""),
        "margin": str(margin),
        "date": args.date,
    }

    build_commands: list[str] = []
    if not args.skip_build:
        if not args.skip_dict_build:
            for key in ("build", "build_dict"):
                if dict_cfg.get(key):
                    command = render(dict_cfg[key], values)
                    build_commands.append(" ".join(command))
                    run(command, root)
        if entity_cfg.get("export"):
            command = render(entity_cfg["export"], values)
            build_commands.append(" ".join(command))
            run(command, root)

    metrics: dict = {}
    if not args.skip_gates:
        for key in ("gate", "gate_dict"):
            if dict_cfg.get(key):
                build_commands.append(" ".join(render(dict_cfg[key], values)))
                run(render(dict_cfg[key], values), root)
        if entity_cfg.get("gate"):
            if not plugin or not Path(plugin).is_file():
                raise SystemExit("entity gate requires --plugin (or config.plugin / NEXALOID_ENTITY_PLUGIN)")
            gate_command = render(entity_cfg["gate"], values)
            for key, flag in (
                ("min_decoder_f1", "--min-decoder-f1"),
                ("min_decoder_precision", "--min-decoder-precision"),
                ("min_runtime_precision", "--min-runtime-precision"),
                ("min_runtime_f1", "--min-runtime-f1"),
            ):
                threshold = entity_cfg.get(key, ENTITY_GATE_DEFAULT_THRESHOLDS[key])
                if flag in gate_command:
                    gate_command[gate_command.index(flag) + 1] = str(threshold)
                else:
                    gate_command.extend([flag, str(threshold)])
            build_commands.append(" ".join(gate_command))
            metrics = parse_gate_metrics(run(gate_command, root, capture=True))

    if not dict_source or not dict_source.is_file():
        raise SystemExit(f"dictionary not found: {dict_source}")
    if not artifact.is_file():
        raise SystemExit(f"entity artifact not produced: {artifact}")

    dict_sha = sha256(dict_source)
    entity_sha = sha256(artifact)
    lines = [line for line in dict_source.read_text(encoding="utf-8").splitlines() if line.strip()]
    terms = len(lines) - (1 if lines and lines[0].startswith("#") else 0)
    model_manifest_path = (root / entity_cfg["manifest"]).resolve() if entity_cfg.get("manifest") else None
    model_manifest = json.loads(model_manifest_path.read_text(encoding="utf-8")) if model_manifest_path and model_manifest_path.is_file() else {}
    artifact_info = model_manifest.get("artifact", {})

    staging = out_dir / f".staging-{args.date}"
    if staging.exists():
        shutil.rmtree(staging)
    (staging / "dict").mkdir(parents=True)
    (staging / "entity").mkdir(parents=True)
    shutil.copyfile(dict_source, staging / "dict" / dict_source.name)
    shutil.copyfile(artifact, staging / "entity" / artifact.name)
    if artifact_manifest.is_file():
        shutil.copyfile(artifact_manifest, staging / "entity" / artifact_manifest.name)
    # Bundle the provider binaries so the release is a self-contained runtime unit. Before
    # this, a consumer had to obtain the generic provider separately and pass its path, which
    # is why "install a domain" was a multi-step manual procedure.
    for platform_key, path in plugin_specs:
        destination = staging / "lib" / platform_key / path.name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
    (staging / "LICENSES").mkdir(parents=True, exist_ok=True)
    write_text(staging / "LICENSES" / "README.md", config.get("licenses", "内部使用；具体来源见 data/sources/README.md\n"))

    files = []
    for path in sorted(staging.rglob("*")):
        if path.is_file():
            files.append({
                "path": str(path.relative_to(staging)).replace("\\", "/"),
                "sha256": sha256(path),
                "bytes": path.stat().st_size,
            })

    manifest = {
        "schema": "nexaloid.domain.release.v2",
        "name": name,
        "domain": config.get("domain", short),
        "date": args.date,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "kit_version": KIT_VERSION,
        "compat": compat,
        "dict": {"path": f"dict/{dict_source.name}", "terms": terms, "sha256": dict_sha},
        "entity": {
            "path": f"entity/{artifact.name}",
            "sha256": entity_sha,
            "manifest": f"entity/{artifact_manifest.name}",
            "feature_count": artifact_info.get("feature_count"),
            "gate_groups": artifact_info.get("gate_first_groups"),
            "min_margin": margin,
        },
        "metrics": metrics,
        "plugins": bundled_plugin_entries(
            plugin_specs,
            f"entity/{artifact.name}",
            {"min_margin": margin},
            int(compat.get("plugin_abi", 2)),
        ),
        "build": {
            "source_commit": git_commit(root),
            "bmes_commit": git_commit(bmes) if bmes else None,
            "commands": build_commands,
        },
        "files": files,
    }
    write_text(staging / "README.md", release_readme(config, manifest))
    write_text(staging / "release.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    sums = "\n".join(f"{entry['sha256']}  {entry['path']}" for entry in files) + "\n"
    write_text(staging / "SHA256SUMS", sums)

    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.move(str(staging), str(release_dir))

    if not args.skip_gates:
        # Load what was just written, the way a consumer will. Without this the bundle is never
        # exercised: the entity gate dlopens the provider from `build/`, so a release could ship a
        # provider whose ABI the core rejects and every gate would still be green. That is exactly
        # what `releases/2026.12.02` did in the finance repository.
        verify_command = entity_cfg.get("bundle_gate")
        if verify_command:
            run(render(verify_command, {**values, "release_dir": str(release_dir)}), root)
        else:
            load_bundle_with_core(release_dir, config, root)

    index_path = out_dir / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else {"schema": "nexaloid.domain.release_index.v2", "releases": []}
    for entry in index["releases"]:
        entry["status"] = "archived"
    index["releases"].append({
        "date": args.date,
        "created": manifest["created"],
        "path": args.date,
        "dict_sha256": dict_sha,
        "entity_sha256": entity_sha,
        "status": "current",
    })
    write_text(index_path, json.dumps(index, ensure_ascii=False, indent=2) + "\n")

    if not args.no_zip:
        shutil.make_archive(str(out_dir / f"{name}-{args.date}"), "zip", str(release_dir))

    shutil.rmtree(work, ignore_errors=True)
    print(json.dumps({
        "name": name,
        "date": args.date,
        "release_dir": str(release_dir),
        "dict_terms": terms,
        "dict_sha256": dict_sha,
        "entity_sha256": entity_sha,
        "metrics": metrics,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
