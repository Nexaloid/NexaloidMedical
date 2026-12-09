#!/usr/bin/env python3
"""Convert the CCKS 2019 medical NER rows into the BMES boundary format.

The source rows are character tokens with BIO tags. The runtime model predicts
boundaries, not types, so every entity is written as `DISEASE` and the original
tag id is kept in the manifest. The type is a placeholder, not a claim about the
CCKS label set.

The split follows the source: train -> train, validation -> dev, test -> test.

    python tools/build_medical_ner_data.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RAW = ROOT / "data" / "raw" / "ccks2019"
DEFAULT_OUT = ROOT / "data" / "tasks" / "entity_medical_ner"
PLACEHOLDER_TYPE = "DISEASE"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def decode_spans(tags: list[int]) -> list[list[int | str]]:
    spans: list[list[int | str]] = []
    index = 0
    while index < len(tags):
        tag = tags[index]
        if tag == 0:
            index += 1
            continue
        start = index
        index += 1
        while index < len(tags) and tags[index] == tag + 1:
            index += 1
        if index - start >= 2:
            spans.append([start, index, PLACEHOLDER_TYPE])
    return spans


def convert(path: Path) -> tuple[list[dict], Counter[int]]:
    rows: list[dict] = []
    tags_seen: Counter[int] = Counter()
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            tokens = row.get("tokens") or []
            tags = row.get("ner_tags") or []
            if not tokens or len(tokens) != len(tags):
                continue
            text = "".join(str(token) for token in tokens)
            spans = decode_spans([int(tag) for tag in tags])
            if not spans:
                continue
            tags_seen.update(int(tag) for tag in tags if int(tag) != 0)
            rows.append({"group_id": f"row{row.get('id')}", "text": text, "spans": spans})
    return rows, tags_seen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--dictionary", type=Path, default=ROOT / "data" / "releases" / "domain_dicts" / "medical.tsv")
    args = parser.parse_args()

    splits = {"train": "train", "dev": "validation", "test": "test"}
    converted: dict[str, list[dict]] = {}
    tag_counts: Counter[int] = Counter()
    for target, source in splits.items():
        path = args.raw_dir / f"{source}.jsonl"
        if not path.is_file():
            raise SystemExit(f"missing split: {path}")
        rows, tags = convert(path)
        converted[target] = rows
        tag_counts.update(tags)

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for target, rows in converted.items():
        with (args.out_dir / f"{target}.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    (args.out_dir / "holdout_frozen.jsonl").write_text(
        (args.out_dir / "test.jsonl").read_text(encoding="utf-8"), encoding="utf-8"
    )

    words = [
        line.split("\t", 1)[0].strip()
        for line in args.dictionary.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    (args.out_dir / "medical_gazetteer.txt").write_text("\n".join(words) + "\n", encoding="utf-8")

    manifest = {
        "task": "medical entity boundary (CCKS 2019 labels)",
        "source": "https://huggingface.co/datasets/doushabao4766/ccks_2019_ner_k_V3",
        "license": "no declared licence; competition data, internal research only",
        "source_sha256": {name: sha256(args.raw_dir / f"{source}.jsonl") for name, source in splits.items()},
        "splits": {name: len(rows) for name, rows in converted.items()},
        "tag_counts": {str(tag): count for tag, count in sorted(tag_counts.items())},
        "entity_type": PLACEHOLDER_TYPE,
        "note": "the runtime predicts boundaries; the CCKS type ids are not preserved",
    }
    (args.out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"splits": manifest["splits"], "tags": manifest["tag_counts"]}, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
