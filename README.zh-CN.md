# NexaloidMedical

[Nexaloid](https://github.com/Nexaloid/Nexaloid) 的医疗健康领域词表：7,092 个带运行时分数的
中文医学术语、它们来自的受审表格，以及一个「验证不了就拒绝发布」的门禁。

Nexaloid 用通用词典切分中文。临床文本需要更多：`社区获得性肺炎`、`血液透析`、`窦性心律`、
`不良反应` 这类词，要么不在基础词典里，要么在最短路径决策中输给一个看起来合理的切分。本仓库
保留这些词、给它们能让分词器优先选择的分数，并逐词证明它们确实被选中。

[English](README.md) · **中文**

## 内容

| 路径 | 内容 |
|---|---|
| `data/releases/domain_dicts/medical.tsv` | 词典：`word`、`score`、`pos`，共 7,092 条 |
| `data/reviewed/` | 由评审人负责的表格：核心词、停用表、分数下限、术语基线 |
| `data/regression/medical_cases.tsv` | 16 条真实医疗句子，钉住期望切分 |
| `tools/` | 词典构建、发布门禁、bundle 打包 |
| `domainkit/` | 内置的领域发布/校验工具 |

## 使用

把词典加载到基础词典旁边：

```python
from nexaloid import Tokenizer

tokenizer = Tokenizer()
tokenizer.load_userdict("data/releases/domain_dicts/medical.tsv")

text = "患者接受血液透析治疗，每周三次。"
print(" ".join(token.text for token in tokenizer.tokenize(text)))
# 患者 接受 血液透析 治疗 ， 每周 三次 。
```

分数是在领域内归一化的对数频率，所以这个文件表现为**一部连贯的词典**，而不是一堆互不相干的
覆盖项。格式与核心其它地方接受的三列 TSV 一致，带注释头；核心也可以通过
`NxConfig.domain_dict_path` 加载专用的领域 trie。

## 什么样的词能入选

一个词要按顺序通过这几关：

1. **质量** —— 2 到 12 字，无空格、无 URL、无纯数字。
2. **形态** —— 机构（`…医院`、`…研究所`、`…大学`）、期刊、公司、文书（`…许可证`、
   `…办法`、`…规范`）一律拒绝：它们是**关于**医学的组织与法规，不是医学词汇。
3. **领域** —— 带有医学锚点（`诊断`、`手术`、`免疫`、`血糖`……），或以疾病结尾
   （`…综合征`、`…炎`、`…癌`、`…出血`），或以剂型结尾（`…注射液`、`…胶囊`、`…片`）。
4. **增量** —— 基础词典已经能正确切分的词不带来任何信息，丢掉。
5. **组合** —— 药名若等于一个已知词加一个剂型，而短形式已是术语，则长的那个去掉。

18,749 个种子候选中，6,956 个通过，11,700 个被拒绝并记录原因：10,379 个领域置信度不足、
1,118 个已在基础词典、145 个属组合式、36 个专名、18 个行政用语、4 个过长。另有 136 个核心词
由人工整理，种子列表里从来没有的词汇（以及那些绝不能拆开的词）就来自这里。

## 发布门禁

四条断言，全部成立才能发布：

| 断言 | 为什么 |
|---|---|
| **术语集合冻结** —— 数量与 SHA-256 对照 `medical_baseline.json` | 词典变更不可能未经评审落地 |
| **每个术语是一个 token** —— Accurate 与 Search 两种模式、在自身跨度上 | 有分数却从不获胜的词只是装饰 |
| **基础词典无回归** | 领域词典不能破坏原本可用的切分 |
| **语料回归** —— 16 句逐字节一致 | 修一个词不能伤到另一个 |

一个词若被切成完整的词（组合式短语里的 `肺` + `炎`），记为**组合式**而不算失败：信息仍在。
若被切成单字，则是硬失败，因为那是真正的信息丢失；这类问题靠**校准分数下限**解决，不靠手工
改词典。

当前状态：7,092 个词、0 个硬失败、0 个回归、16/16 语料用例通过。

## 构建与验证

```powershell
# 种子表不随仓库分发：指向一份 THUOCL 检出（见「来源」）
$env:NEXALOID_THUOCL_DIR = "<path>/THUOCL/data"

python tools/build_medical_dict.py --base-dict <path>/Nexaloid/data/dict/nexaloid.tsv
python tools/check_medical_release.py --nexaloid-dir <path>/Nexaloid
python tools/validate_repo.py
```

构建是确定性的：同样的输入产生逐字节一致的输出。

门禁报硬失败时，**校准分数下限**而不是手工改词典：

```powershell
python tools/check_medical_release.py --write-score-floors data/reviewed/medical_score_floors.tsv
python tools/build_medical_dict.py --base-dict <path>/Nexaloid/data/dict/nexaloid.tsv
```

CI 在没有种子表、没有核心检出的情况下检查它能检查的部分：入库的词典必须仍与受审基线一致
（`--baseline-only`）。

## 目录

```text
data/reviewed/      受审表格、分数下限、术语基线
data/releases/      词典输出（medical.tsv 入库，派生物重建）
data/regression/    句子级切分回归
tools/              构建、门禁、bundle 打包
domainkit/          内置的领域发布工具
domain.json         领域发布配置
releases/           领域发布 bundle（尚未发布）
docs/               发布流程
```

## 来源与许可

- 种子词表：[THUOCL](https://github.com/thunlp/THUOCL) 的 `THUOCL_medical` —— MIT。
- 受审表格、工具与本仓库：Apache-2.0，见 `LICENSE` 与 `NOTICE.md`。

病历、需要授权的数据库、以及许可不清的输入一律不进入这部词典，这也是它可以原样分发的原因。

## 状态

词典是第一个交付物。医疗实体模型（疾病、药物、检查、剂量）与自包含的领域发布 bundle 在计划
中；两者都还没有发布，本仓库不会假装它们存在。
