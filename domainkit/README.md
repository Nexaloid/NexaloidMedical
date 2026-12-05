# domainkit

Nexaloid 领域仓库的通用发布与加载工具。主副本在 `NexaloidData/domainkit`；本目录是
vendored 副本，领域仓库可脱离兄弟仓库独立构建与发布。升级时从 `NexaloidData` 整体复制，
并保持 `VERSION` 与 `__init__.py` 的 `KIT_VERSION` 一致。

## 组成

| 文件 | 作用 |
|---|---|
| `releasekit.py` | 按 `domain.json` 重建词典/产物、跑门禁、组装发行包、写索引与 zip |
| `loader.py` | 运行时加载器：校验全部文件 SHA256、产物 magic/格式、核心版本，并给出插件版本提示 |
| `audit.py` | 发布后审计：比对 SHA256SUMS、`release.json` 的 `files` 清单与仓库追踪副本 |
| `validate.py` | 不构建的仓库校验：配置、kit 版本、发行清单与索引 |
| `scaffold.py` | 生成新的领域仓库骨架（含 vendored 副本） |
| `VERSION` | kit 版本 |

## 新领域仓库

```powershell
cd NexaloidData
python domainkit/scaffold.py --name Finance --out ..\NexaloidFinance
```

生成后编辑 `domain.json`：

- `name` / `domain`
- `dict.path`、`dict.build`、`dict.gate`
- `entity.model`、`entity.cases`、`entity.manifest`、`entity.min_margin`、
  `entity.export`、`entity.gate`
- `bmes_dir`：通用训练/导出工具所在仓库
- `compat`：核心版本、插件 ABI、产物格式

命令里可用占位符：`{root}` `{bmes}` `{model}` `{dict}` `{artifact}` `{artifact_manifest}`
`{cases}` `{plugin}` `{margin}` `{version}`。

## 发版

```powershell
python tools/release.py --version 0.9.0 --plugin <nexaloid_plugin_entity_bmes.dll>
```

门禁失败不产出半成品；成功后写 `releases/<version>/`、`releases/index.json`、`<name>-<version>.zip`。

## 升级 kit

把本目录整体复制到领域仓库的 `domainkit/` 覆盖即可；`release.json` 会记录 `kit_version`。
