# Sources and licences

`data/releases/domain_dicts/medical.tsv` is generated from the inputs below.

## Seed word list

`THUOCL_medical` from [THUOCL](https://github.com/thunlp/THUOCL) (THUNLP). MIT licensed. The list is
not vendored here; the build reads it from a checkout named by `--thuocl-root` or
`NEXALOID_THUOCL_DIR`.

## No clinical data

This repository contains no patient records, no hospital corpus and no licensed drug database. The
seed list is a published word list; the reviewed tables are written by hand.

## Reviewed tables

| File | Terms |
|---|---|
| `data/reviewed/medical_core_terms.tsv` | Apache-2.0 |
| `data/reviewed/medical_extra_terms.tsv` | Apache-2.0 |
| `data/reviewed/medical_term_stoplist.tsv` | Apache-2.0 |
| `data/reviewed/medical_score_floors.tsv` | Apache-2.0 |
| `data/regression/medical_cases.tsv` | Apache-2.0 |

## What is distributed

The dictionary is derived from the inputs above and carries their terms. If you redistribute the
dictionary, keep this notice with it.
