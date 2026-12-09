# NexaloidMedical

Medical and health vocabulary for [Nexaloid](https://github.com/Nexaloid/Nexaloid): 7,092 Chinese
medical terms with runtime scores, the reviewed tables they come from, and the gate that refuses a
release it cannot verify.

**English** · [中文](README.zh-CN.md)

Nexaloid segments Chinese text with a general-purpose dictionary. Clinical text needs more. Terms
such as `社区获得性肺炎`, `血液透析`, `窦性心律` and `不良反应` are either absent from the base
dictionary or lose the shortest-path decision to a plausible split. This repository keeps those
terms, gives them scores that make the tokenizer prefer them, and proves per term that they survive.

## What is here

| Path | Contents |
|---|---|
| `data/releases/domain_dicts/medical.tsv` | the dictionary: `word`, `score`, `pos` — 7,092 terms |
| `data/reviewed/` | the tables a reviewer owns: core terms, stop list, score floors, term baseline |
| `data/regression/medical_cases.tsv` | 16 real medical sentences pinned to their expected segmentation |
| `tools/` | dictionary build, release gate, bundle packaging |
| `domainkit/` | vendored domain release/validation tooling |

## Use it

Load the dictionary next to the base one:

```python
from nexaloid import Tokenizer

tokenizer = Tokenizer()
tokenizer.load_userdict("data/releases/domain_dicts/medical.tsv")

text = "患者接受血液透析治疗，每周三次。"
print(" ".join(token.text for token in tokenizer.tokenize(text)))
# 患者 接受 血液透析 治疗 ， 每周 三次 。
```

Scores are log frequencies normalised inside the domain, so the file behaves as one coherent
dictionary rather than a pile of unrelated overrides. The format is the same three-column TSV the
core accepts everywhere else, with a commented header; the core also loads a dedicated domain trie
through `NxConfig.domain_dict_path`.

## What makes a term eligible

A term has to earn its place, in this order:

1. **Quality** — 2 to 12 characters, no spaces, no URLs, no bare numbers.
2. **Shape** — institutions (`…医院`, `…研究所`, `…大学`), journals, companies and paperwork
   (`…许可证`, `…办法`, `…规范`) are rejected: they are organisations and regulations *about*
   medicine, not medical vocabulary.
3. **Domain** — it carries a medical anchor (`诊断`, `手术`, `免疫`, `血糖`, …) or ends as a disease
   (`…综合征`, `…炎`, `…癌`, `…出血`) or a dosage form (`…注射液`, `…胶囊`, `…片`).
4. **Increment** — a term the base dictionary already segments contributes nothing and is dropped.
5. **Composition** — a drug name that is the same as a known word plus a dosage form is dropped when
   the shorter form is already a term.

Of 18,749 seed candidates, 6,956 survive and 11,700 are rejected with a recorded reason: 10,379 low
domain confidence, 1,118 already in the base dictionary, 145 compositional, 36 proper names, 18
administrative, 4 too long. A further 136 core terms are curated by hand, which is where the
dictionary gets vocabulary the seed list never had (and where it gets terms that must never split).

## The release gate

Four assertions, all of which must hold before a release:

| Assertion | Why |
|---|---|
| **Term set is frozen** — count and SHA-256 against `medical_baseline.json` | a dictionary change cannot land unreviewed |
| **Every term is one token** — Accurate and Search, at its own span | a scored term that never wins is decoration |
| **No base-dictionary regressions** | the domain dictionary must not break what already worked |
| **Corpus regression** — 16 sentences byte-identical | fixing one term must not damage another |

A term that splits into whole words (`肺` + `炎` inside a compositional phrase) is reported as
*compositional* and does not fail: the information is still there. A term that splits into single
characters is a hard failure, because that is real information loss; those are fixed by calibrating
a score floor, not by hand-editing the dictionary.

Current state: 7,092 terms, 0 hard failures, 0 regressions, 16/16 corpus cases.

## Build and verify

```powershell
# The seed list is not vendored: point at a THUOCL checkout (see Sources).
$env:NEXALOID_THUOCL_DIR = "<path>/THUOCL/data"

python tools/build_medical_dict.py --base-dict <path>/Nexaloid/data/dict/nexaloid.tsv
python tools/check_medical_release.py --nexaloid-dir <path>/Nexaloid
python tools/validate_repo.py
```

The build is deterministic: the same inputs produce byte-identical output.

When the gate reports a hard failure, calibrate the score floor rather than editing the dictionary
by hand:

```powershell
python tools/check_medical_release.py --write-score-floors data/reviewed/medical_score_floors.tsv
python tools/build_medical_dict.py --base-dict <path>/Nexaloid/data/dict/nexaloid.tsv
```

CI checks what it can without the seed list or a core checkout: the committed dictionary must still
match its reviewed baseline (`--baseline-only`).

## Layout

```text
data/reviewed/      reviewed tables, score floors, term baseline
data/releases/      dictionary output (medical.tsv tracked, derivatives rebuilt)
data/regression/    sentence-level segmentation regression
tools/              build, gate, bundle packaging
domainkit/          vendored domain release tooling
domain.json         domain release configuration
releases/           domain release bundles (not yet published)
docs/               release process
```

## Sources and licensing

- Seed word list: [THUOCL](https://github.com/thunlp/THUOCL) `THUOCL_medical` — MIT.
- Reviewed tables, tooling and this repository: Apache-2.0, see `LICENSE` and `NOTICE.md`.

No clinical records, no licensed database and no input with an unclear licence is part of this
dictionary, which is why it can be distributed as-is.

## Status

The dictionary is the shipped deliverable. A medical entity **pilot** now exists:
`tools/fetch_medical_ner.py` and `tools/build_medical_ner_data.py` use the CCKS 2019
medical NER labels (internal research data, not redistributed), the generic BMES trainer
produces a perceptron, and `tools/check_medical_entity_quality.py` gates it. Measured on
the frozen holdout: decoder P 0.762 / R 0.721 / F1 0.741; runtime through the entity
plugin at margin 35: P 0.748 / R 0.499 / F1 0.599. The bundle builds and loads, but
**nothing is released**: the corpus has no declared licence and the model is an internal
pilot.

The earlier dictionary-as-labels experiment (decoder 0.987, runtime 0.0095) is kept in
[`docs/entity-experiment.md`](docs/entity-experiment.md): it explains why the labels must
be independent of the dictionary.

The release is blocked on the corpus licence, not on the build. [`docs/release-blockers.md`](docs/release-blockers.md)
records which sources were checked (CCKS/CMeEE/CBLUE: research-only; CMB: Apache-2.0 but QA,
not spans), what would unblock a release, and the steps that follow.
