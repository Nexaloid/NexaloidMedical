# Medical entity experiment: dictionary-as-labels is circular

Date: 2026-12-09

## What was tried

`tools/build_medical_entity_data.py` turns the public `shibing624/medical` book corpus
(Apache-2.0) into a boundary dataset. The labels are the shipped medical dictionary:
a term that ends like a disease is `DISEASE`, a term that ends like a dosage form is
`DRUG`, a hospital suffix is `ORG`. The generic BMES perceptron then trains on 15,287
sentences and `tools/check_medical_entity_quality.py` measures it.

## What it measured

| layer | P | R | F1 |
|---|---:|---:|---:|
| decoder, frozen holdout | 0.9890 | 0.9856 | **0.9873** |
| runtime plugin, margin 35 | 0.3684 | 0.0048 | **0.0095** |

The decoder looks excellent and the runtime is almost dead. The gap is not a tuning
problem: the plugin emits candidates, but the engine already has every labelled span as
a `user_dict` token, so the provider has nothing left to add. The gate counts only
`source == "plugin"`, correctly, and finds almost none.

## Why

A domain entity model earns its place by finding spans the dictionary does not cover.
The legal pilot works because defendant names, places and organisations are not legal
dictionary entries. Disease and drug names **are** the dictionary. Training a model to
predict them and then loading it next to the dictionary is circular: the dictionary
wins first, and the provider is suppressed by design.

## What a real medical model needs

- an annotation source independent of the shipped dictionary (CMeKG, a reviewed clinical
  NER set, or LLM-labelled clinical text), and
- a target that is not a dictionary lookup: modified disease names (`2型糖尿病伴酮症酸中毒`),
  drug brand names, examination values, or typed output rather than boundaries.

The tooling stays in the repository as an experiment. It is not wired into `domain.json`
and no medical bundle is produced.

## Follow-up: independent labels make it work

The CCKS 2019 medical NER set (6 entity types, BIO tags, 7,754 train / 2,001 dev / 2,795
test rows) is independent of the dictionary. The same pipeline with those labels gives:

| layer | P | R | F1 |
|---|---:|---:|---:|
| decoder, frozen holdout | 0.7619 | 0.7212 | **0.7410** |
| runtime plugin, margin 35 | 0.7477 | 0.4992 | **0.5987** |

The runtime now adds 2,066 correct spans that the dictionary did not cover. The pilot is
still not released: the corpus has no declared licence and the model is internal.
`tools/fetch_medical_ner.py` + `tools/build_medical_ner_data.py` reproduce it.
