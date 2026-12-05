# Release process

## Dictionary

The dictionary is the release artifact today. Build it, gate it, review the diff, commit it.

```powershell
python tools/build_medical_dict.py --base-dict <path>/Nexaloid/data/dict/nexaloid.tsv
python tools/check_medical_release.py --nexaloid-dir <path>/Nexaloid
```

Changing the dictionary has exactly one supported path:

1. Edit a table under `data/reviewed/` — never `medical.tsv` itself.
2. Rebuild.
3. The gate fails, because the term set no longer matches `medical_baseline.json`. That failure is
   the review prompt: explain every added and removed term.
4. Refresh the baseline once the change is understood:
   `python tools/check_medical_release.py --write-baseline`.
5. Re-run the gate; everything green, then commit.

Score floors follow the same loop. When the gate reports a hard span failure:

```powershell
python tools/check_medical_release.py --write-score-floors data/reviewed/medical_score_floors.tsv
python tools/build_medical_dict.py --base-dict <path>/Nexaloid/data/dict/nexaloid.tsv
```

The floor file is reviewed and committed like any other table.

## Domain bundle

Not released yet. It needs a medical entity model, which needs an annotated corpus; `domain.json`
carries the entity section as a placeholder and `tools/validate_repo.py` reports the missing model as
a warning rather than pretending the bundle is ready.

Once a model exists:

```powershell
python tools/release.py --date 2026.12.10 --plugin build/nexaloid_plugin_entity_bmes.dll
python tools/audit_release.py --release-dir <download-dir> --date 2026.12.10
```

`release.py` rebuilds the dictionary, runs the dictionary gate, exports the entity artifact, runs the
entity gate, and writes `releases/<date>/` with the dictionary, the artifact, the platform plugins,
`release.json` and `SHA256SUMS`.

## Versioning

Release directories are dated (`YYYY.MM.DD`) and independent of the core version. `release.json` must
declare `compat.core`, `plugin_abi` and `artifact_format`, and the gate checks all three.
