"""Scaffold a new Nexaloid domain repository.

The kit is vendored into the generated repository so the domain repo builds,
ships and publishes from a clean checkout (including CI) without depending on
sibling checkouts.

    python domainkit/scaffold.py --name Finance --out ../NexaloidFinance
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

KIT_DIR = Path(__file__).resolve().parent

DOMAIN_TEMPLATE = """{
  "schema": "nexaloid.domain.config.v1",
  "name": "nexaloid-{short}",
  "domain": "{short}",
  "output_dir": "releases",
  "bmes_dir": "../NexaloidBMES",
  "compat": {"core": "0.1.30", "plugin_abi": 2, "artifact_format": "nxbmes.v3"},
  "dict": {
    "path": "data/releases/domain_dicts/{short}.tsv",
    "build": ["python", "tools/build_dict.py"],
    "gate": ["python", "tools/check_dict.py"]
  },
  "entity": {
    "model": "data/tasks/entity_{short}/model.json",
    "cases": "data/tasks/entity_{short}/holdout.jsonl",
    "manifest": "data/tasks/entity_{short}/manifest.json",
    "min_margin": 90,
    "export": ["python", "{bmes}/tools/export_nxbmes.py", "--model", "{model}",
               "--out", "{artifact}", "--manifest", "{artifact_manifest}",
               "--distribution", "internal"],
    "gate": ["python", "tools/check_entity_quality.py", "--model", "{model}",
             "--cases", "{cases}", "--artifact", "{artifact}", "--plugin", "{plugin}",
             "--margin", "{margin}"]
  },
  "licenses": "TODO: record data sources and licenses\\n"
}
"""

RELEASE_WRAPPER = '''"""Thin wrapper around the vendored domainkit release builder."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from domainkit.releasekit import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(default_config=Path(__file__).resolve().parents[1] / "domain.json"))
'''

LOADER_WRAPPER = '''"""Thin wrapper exposing the vendored domainkit runtime loader."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from domainkit.loader import load_manifest, load_release_tokenizer  # noqa: E402,F401
'''

GITIGNORE = """# Generated release artifacts (rebuildable; SHA recorded in release manifests)
releases/*/dict/*.tsv
releases/*/entity/*.nxbmes
releases/*/entity/*.manifest.json
releases/*.zip
releases/.staging-*

__pycache__/
*.pyc
"""

README = """# Nexaloid{name}

Nexaloid 的 {name} 领域仓库。通用能力留在 `Nexaloid` / `NexaloidData` / `NexaloidBMES`；
本仓库只放 {name} 专属数据、标注、产物与工具。

## 发行

```powershell
python tools/release.py --version 0.9.0 --plugin <nexaloid_plugin_entity_bmes.dll>
python tools/publish.py --version 0.9.0          # 需要 gh CLI 且已登录
```

产物在 `releases/<version>/`，索引在 `releases/index.json`。详见 `docs/release-process.md`。

## 目录

```text
data/       源清单、复核词表、任务数据、报告
tools/      领域脚本（release.py 调用 vendored domainkit）
runtime/    运行时加载器（转发 domainkit.loader）
domainkit/  本仓库固定的通用发布与加载工具（来自 NexaloidData/domainkit）
domain.json 发行配置
manifests/  依赖与发布矩阵
```

## 依赖

- `Nexaloid`：分词核心与 Python 绑定
- `NexaloidBMES`：通用实体训练/导出/评测工具（路径见 domain.json 的 bmes_dir）
"""

RELEASE_PROCESS = """# 发行流程

1. `python tools/release.py --version <x.y.z> --plugin <plugin.dll>`
   - 根据 `domain.json` 重建词典、跑词典门禁、导出实体产物、跑实体门禁
   - 任一门禁失败即中止，不留半成品
2. 产物：`releases/<version>/`、`releases/index.json`、`releases/<name>-<version>.zip`
3. 发布：`python tools/publish.py --version <x.y.z>`（打 tag、创建 GitHub Release、上传资产）
4. 校验：`release.json` + `SHA256SUMS`；`runtime/loader.py` 与下游加载器都会校验
5. 回滚：把 `releases/index.json` 中目标版本标为 `current`

## 版本约定

- 版本号语义化；内容一致性由 `dict.sha256` / `entity.sha256` 保证
- `compat.core` 必须与运行中的 Nexaloid 核心版本一致
"""

VALIDATE_WRAPPER = '''"""Thin wrapper around the vendored domainkit repository validator."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from domainkit.validate import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(default_config=Path(__file__).resolve().parents[1] / "domain.json"))
'''

AUDIT_WRAPPER = '''"""Thin wrapper around the vendored domainkit release auditor."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from domainkit.audit import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main(default_config=Path(__file__).resolve().parents[1] / "domain.json"))
'''

CI_WORKFLOW = """name: CI

on:
  push:
  pull_request:
  workflow_dispatch:

permissions:
  contents: read

jobs:
  validate:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Compile Python
        run: python -m py_compile domainkit/*.py tools/*.py runtime/*.py

      - name: Validate config, kit and release manifests
        run: python tools/validate_repo.py
"""

RELEASE_WORKFLOW = """name: Release Audit

# 发版在本地执行（tools/publish.py），因为构建依赖外部词典源。
# 本工作流用于发布后审计：下载 GitHub Release 资产并对照 SHA256SUMS 与仓库内 release.json 校验。

on:
  workflow_dispatch:
    inputs:
      version:
        description: Release version, for example 0.9.0
        required: true

permissions:
  contents: read

jobs:
  audit:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout
        uses: actions/checkout@v4

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.11"

      - name: Download published assets
        env:
          GH_TOKEN: ${{ github.token }}
          VERSION: ${{ inputs.version }}
        run: |
          set -euo pipefail
          TAG="v${VERSION}"
          gh release view "$TAG" >/dev/null
          mkdir -p dist
          gh release download "$TAG" --dir dist

      - name: Verify checksums and manifest
        env:
          VERSION: ${{ inputs.version }}
        run: python tools/audit_release.py --release-dir dist --version "$VERSION"
"""
PUBLISH = '''"""Publish a built release to GitHub (tag + release assets).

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
'''


def main() -> int:
    parser = argparse.ArgumentParser(description="Scaffold a Nexaloid domain repository.")
    parser.add_argument("--name", required=True, help="domain name, e.g. Finance")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    short = args.name.strip().lower()
    out = args.out.resolve()
    if out.exists() and any(out.iterdir()) and not args.force:
        raise SystemExit(f"target is not empty: {out} (use --force to scaffold anyway)")

    for directory in ("tools", "runtime", "data/releases/domain_dicts", "data/tasks", "manifests", "docs"):
        (out / directory).mkdir(parents=True, exist_ok=True)

    shutil.copytree(
        KIT_DIR, out / "domainkit", dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
    )
    (out / "domain.json").write_text(DOMAIN_TEMPLATE.replace("{short}", short), encoding="utf-8")
    (out / "tools" / "release.py").write_text(RELEASE_WRAPPER, encoding="utf-8")
    (out / "tools" / "publish.py").write_text(PUBLISH, encoding="utf-8")
    (out / "tools" / "validate_repo.py").write_text(VALIDATE_WRAPPER, encoding="utf-8")
    (out / "tools" / "audit_release.py").write_text(AUDIT_WRAPPER, encoding="utf-8")
    (out / ".github" / "workflows").mkdir(parents=True, exist_ok=True)
    (out / ".github" / "workflows" / "ci.yml").write_text(CI_WORKFLOW, encoding="utf-8")
    (out / ".github" / "workflows" / "release.yml").write_text(RELEASE_WORKFLOW, encoding="utf-8")
    (out / "runtime" / "loader.py").write_text(LOADER_WRAPPER, encoding="utf-8")
    (out / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    (out / "README.md").write_text(README.format(name=args.name), encoding="utf-8")
    (out / "docs" / "release-process.md").write_text(RELEASE_PROCESS, encoding="utf-8")
    (out / "manifests" / "repos.json").write_text(
        '{\n  "schema": "nexaloid.domain.repos.v1",\n  "name": "nexaloid-' + short + '",\n  "kit_version": "1.0.0"\n}\n',
        encoding="utf-8",
    )
    print(f"scaffolded {out}")
    print("next: edit domain.json (build/gate commands and paths), add data, then run tools/release.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
