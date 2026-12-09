# Medical release blockers

The medical dictionary ships. The medical **entity bundle** does not, and the reason is
licensing, not code: the bundle builds, loads and passes its gate, but the only annotated
corpus behind it is competition data with no redistribution licence.

This page records what was checked, so the question is not re-litigated from memory.

## Current artifact state

| Item | State |
|---|---|
| Entity model (CCKS labels) | decoder F1 0.741, runtime F1 0.599 at margin 35 |
| Bundle build | `python tools/release.py --date <date> --skip-dict-build --plugin ...` succeeds |
| Bundle gate | `check_medical_release.py --bundle` loads it; PASS |
| Release | **none** |

## Licence findings (checked 2026-12-10)

| Source | Declared licence | Usable for a released model? |
|---|---|---|
| CCKS 2019/2020 medical NER (CMeEE) | none; competition data, registration terms | No. Research use only; no redistribution or derivative release. |
| CBLUE (`CBLUEbenchmark/CBLUE`) | repository has no licence; data hosted by Tianchi under its terms | No. Same research-only problem. |
| CMeKG / Chinese medical knowledge graph | not found at the expected repository; no clear licence | No. |
| CMB (`FreedomIntelligence/CMB`) | Apache-2.0 | No. It is a medical **exam QA** benchmark, not entity spans. |
| Huatuo-26M (`FreedomIntelligence/Huatuo-26M`) | none | No. |
| `shibing624/medical` | Apache-2.0 text | Text only, no entity labels. Could carry **our own** labels, but then the labels are not human-annotated. |

## What would unblock a release

One of:

1. **A licensed annotated clinical NER corpus.** A Chinese clinical corpus with spans and a
   licence that permits derivative model release (Apache-2.0, CC BY, CC0, or written
   permission from the CCKS/CBLUE organisers).
2. **Human-reviewed labels on the Apache-2.0 text.** A reviewer annotates a frozen split of
   `shibing624/medical`; the gate then measures human gold instead of silver.
3. **Written permission from the CCKS organisers** to release a model trained on their data,
   with the terms recorded in `NOTICE.md`.

An LLM-labelled split of the Apache-2.0 text is a fourth option, but it is machine-generated
and must be labelled as such; it would not clear the human-review bar by itself.

## Steps once unblocked

1. Rebuild the dataset with the licensed source (`build_medical_ner_data.py`), keep the
   frozen holdout, record the source SHA-256 and licence in `sources`/`NOTICE.md`.
2. Retrain with the generic BMES trainer, export the artifact, run
   `check_medical_entity_quality.py` and `check_medical_release.py --bundle`.
3. Raise the pilot thresholds only to the measured values; do not inflate the gate.
4. `release.py --date <date> --skip-dict-build --plugin ...`, then `publish.py`.
5. Update `check_documented_state.py` (Medical must then have a bundle) and the READMEs.
