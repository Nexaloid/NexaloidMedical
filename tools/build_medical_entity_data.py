#!/usr/bin/env python3
"""Turn a Chinese medical textbook corpus into a medical entity dataset.

The source is `shibing624/medical` (Apache-2.0), a public medical-book corpus. The
dictionary terms are the labels: a term that ends like a disease is a DISEASE, one
that ends like a dosage form is a DRUG, and a hospital suffix is an ORG. The model
therefore learns the boundaries around the vocabulary this project already ships,
which is exactly the runtime contract (the plugin predicts boundaries, not types).

The labels are weak: a dictionary match inside an unrelated phrase is a false
positive, and OCR errors in the source are not repaired. The gate thresholds are
pilot thresholds, not a claim of clinical-grade annotation.

    python tools/build_medical_entity_data.py --limit 3000
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "data" / "raw" / "medical_book_zh.json"
DEFAULT_OUT = ROOT / "data" / "tasks" / "entity_medical"
SOURCE_URL = "https://huggingface.co/datasets/shibing624/medical/resolve/main/pretrain/medical_book_zh.json"
SOURCE_LICENSE = "Apache-2.0"

ENTITY_TYPES = ("DISEASE", "DRUG", "ORG")
TYPE_PRIORITY = {"DISEASE": 0, "DRUG": 1, "ORG": 2}

DISEASE_SUFFIXES = (
    "综合征", "炎", "癌", "病", "症", "瘤", "感染", "溃疡", "结石", "畸形", "损伤",
    "衰竭", "梗死", "出血", "贫血", "中毒", "创伤", "骨折", "脱位", "疝", "痔", "瘘",
    "囊肿", "息肉", "增生", "肥大", "萎缩", "坏死", "变性", "缺陷", "障碍", "紊乱",
    "麻痹", "瘫痪", "痴呆", "癫痫", "哮喘", "痛风", "肥胖", "近视", "远视", "散光",
    "白内障", "青光眼", "耳鸣", "耳聋", "龋齿", "湿疹", "皮炎", "麻疹", "水痘",
    "流感", "结核", "疟疾", "霍乱", "痢疾", "伤寒", "百日咳", "破伤风", "狂犬病",
    "艾滋病", "梅毒", "淋病", "疱疹",
)
DRUG_SUFFIXES = (
    "软胶囊", "胶囊", "缓释片", "控释片", "肠溶片", "分散片", "泡腾片", "咀嚼片",
    "含片", "注射液", "注射剂", "口服液", "滴眼液", "滴耳液", "滴鼻液", "喷雾剂",
    "气雾剂", "混悬液", "糖浆", "乳膏", "软膏", "凝胶", "搽剂", "洗剂", "溶液",
    "颗粒", "片", "丸", "散", "膏", "栓", "贴", "膜", "酊", "乳剂", "素",
)
DISEASE_STOP = {"症状", "体征", "病因", "病理", "病人", "病症", "病情", "病程"}
ORG_RE = re.compile(
    r"[\u4e00-\u9fa5]{2,12}(?:疾病预防控制中心|医科大学|医学院|医学研究所|医院|卫生院|研究所)"
)
SENTENCE_RE = re.compile(r"[^。！？；\n]+[。！？；]?")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def classify(term: str) -> str | None:
    if term in DISEASE_STOP:
        return None
    if term.endswith(DRUG_SUFFIXES):
        return "DRUG"
    if term.endswith(DISEASE_SUFFIXES):
        return "DISEASE"
    return None


def load_terms(path: Path) -> dict[str, str]:
    terms: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        word = line.split("\t", 1)[0].strip()
        kind = classify(word)
        if kind and 2 <= len(word) <= 12:
            terms[word] = kind
    return terms


def build_trie(terms: dict[str, str]) -> dict:
    root: dict = {}
    for term, kind in terms.items():
        node = root
        for char in term:
            node = node.setdefault(char, {})
        node["$"] = kind
    return root


def match_terms(text: str, trie: dict) -> list[tuple[int, int, str]]:
    matches = []
    for index in range(len(text)):
        node = trie
        cursor = index
        while cursor < len(text) and text[cursor] in node:
            node = node[text[cursor]]
            cursor += 1
            if "$" in node:
                matches.append((index, cursor, node["$"]))
    return matches


def split_sentences(text: str) -> list[str]:
    sentences = []
    for match in SENTENCE_RE.finditer(text):
        stripped = match.group(0).strip()
        if 6 <= len(stripped) <= 400:
            sentences.append(stripped)
    return sentences


def resolve(spans: list[tuple[int, int, str]]) -> list[list[int | str]]:
    ordered = sorted(spans, key=lambda item: (item[0], -(item[1] - item[0]), TYPE_PRIORITY[item[2]]))
    kept: list[tuple[int, int, str]] = []
    cursor = 0
    for start, end, kind in ordered:
        if start < cursor:
            continue
        kept.append((start, end, kind))
        cursor = end
    return [[start, end, kind] for start, end, kind in kept]


def label_sentence(text: str, trie: dict) -> list[list[int | str]]:
    spans = list(match_terms(text, trie))
    for match in ORG_RE.finditer(text):
        spans.append((match.start(), match.end(), "ORG"))
    return resolve(spans)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--dictionary", type=Path, default=ROOT / "data" / "releases" / "domain_dicts" / "medical.tsv")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--limit", type=int, default=3000)
    parser.add_argument(
        "--sample-every",
        type=int,
        default=1,
        help="keep every Nth document, so a chapter-ordered book is not sampled from one chapter",
    )
    parser.add_argument("--train-percent", type=int, default=80)
    parser.add_argument("--dev-percent", type=int, default=10)
    args = parser.parse_args()
    if not args.source.is_file():
        raise SystemExit(f"source corpus not found: {args.source}")

    terms = load_terms(args.dictionary)
    trie = build_trie(terms)
    splits: dict[str, list[dict]] = {"train": [], "dev": [], "test": []}
    type_counts: Counter[str] = Counter()
    docs = 0
    selected = 0
    sentences = 0
    with args.source.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            text = row.get("text")
            if not isinstance(text, str) or len(text) < 20:
                continue
            docs += 1
            if args.sample_every > 1 and docs % args.sample_every:
                continue
            if args.limit and selected >= args.limit:
                break
            selected += 1
            bucket = int(hashlib.sha256(f"doc{docs}".encode()).hexdigest(), 16) % 100
            split = (
                "train"
                if bucket < args.train_percent
                else "dev"
                if bucket < args.train_percent + args.dev_percent
                else "test"
            )
            for sentence in split_sentences(text):
                spans = label_sentence(sentence, trie)
                if not spans:
                    continue
                sentences += 1
                for _start, _end, kind in spans:
                    type_counts[kind] += 1
                splits[split].append({"group_id": f"doc{docs}", "text": sentence, "spans": spans})

    if not splits["train"]:
        raise SystemExit("no labelled sentences were produced")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    for split, rows in splits.items():
        with (args.out_dir / f"{split}.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
    (args.out_dir / "holdout_frozen.jsonl").write_text(
        (args.out_dir / "test.jsonl").read_text(encoding="utf-8"), encoding="utf-8"
    )

    gazetteer = args.out_dir / "medical_gazetteer.txt"
    gazetteer.write_text("\n".join(sorted(terms)) + "\n", encoding="utf-8")

    manifest = {
        "task": "medical entity boundary (weak labels)",
        "source": SOURCE_URL,
        "license": SOURCE_LICENSE,
        "source_sha256": sha256(args.source),
        "documents": selected,
        "scanned_documents": docs,
        "sentences": sentences,
        "splits": {name: len(rows) for name, rows in splits.items()},
        "entities": dict(sorted(type_counts.items())),
        "entity_types": list(ENTITY_TYPES),
        "dictionary_terms": len(terms),
        "labeling": "dictionary matches classified by disease/dosage suffix, plus hospital-suffix organisations",
    }
    (args.out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({key: manifest[key] for key in ("documents", "sentences", "splits", "entities", "dictionary_terms")},
                     ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
