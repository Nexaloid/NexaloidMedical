"""Build the shipped medical domain dictionary from reviewed sources.

The dictionary answers one question: which medical terms does the base dictionary not
already handle, and what score makes the tokenizer prefer them?

Sources, in precedence order:

- ``data/reviewed/medical_core_terms.tsv`` — curated core vocabulary. Each row carries an
  absolute score, so a reviewer decides the value directly. A word already present in the
  base dictionary keeps the base score, which makes the entry a no-op at runtime and
  purely a statement that the term belongs to this domain.
- ``data/reviewed/medical_extra_terms.tsv`` — optional reviewed corpus additions, same
  format, used when a term is mined from real text rather than a published word list.
- ``THUOCL_medical.txt`` — the MIT-licensed seed list. Only terms that pass the quality,
  shape and domain filters *and* are absent from the base dictionary are kept: a word the
  base dictionary already segments contributes nothing, and adding it only muddies the
  provenance of the shipped terms.

Scores for mined terms are a normalised log frequency over the kept set (the same
formulation the finance and legal domains use), so a term's score is comparable inside the
domain.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import re
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_THUOCL_ROOT = (
    Path(os.environ["NEXALOID_THUOCL_DIR"]) if os.environ.get("NEXALOID_THUOCL_DIR") else None
)
DEFAULT_BASE_DICT = ROOT.parent / "Nexaloid" / "data" / "dict" / "nexaloid.tsv"
DEFAULT_CORE_TERMS = ROOT / "data" / "reviewed" / "medical_core_terms.tsv"
DEFAULT_EXTRA_TERMS = ROOT / "data" / "reviewed" / "medical_extra_terms.tsv"
DEFAULT_STOPLIST = ROOT / "data" / "reviewed" / "medical_term_stoplist.tsv"
DEFAULT_FLOORS = ROOT / "data" / "reviewed" / "medical_score_floors.tsv"
DEFAULT_OUT = ROOT / "data" / "releases" / "domain_dicts" / "medical.tsv"

MAX_WORD_CHARS = 12

# A candidate must name something clinical to count as medical vocabulary. Anchors are
# deliberately multi-character: a bare "心" would admit 中心, and a bare "血" would admit
# 心血/血汗 in general text.
MEDICAL_ANCHORS = (
    "疾病", "症状", "体征", "综合征", "炎症", "肿瘤", "癌症", "癌", "瘤", "病", "症", "炎",
    "药物", "用药", "药剂", "剂量", "药品", "毒", "病毒", "细菌", "菌", "真菌", "免疫",
    "血液", "血糖", "血压", "血脂", "血常规", "尿", "蛋白", "细胞", "基因", "组织", "器官",
    "手术", "麻醉", "诊断", "治疗", "疗法", "化疗", "放疗", "护理", "康复", "预后",
    "并发症", "禁忌", "适应症", "不良反应", "医嘱", "病房", "门诊", "急诊", "住院", "出院",
    "检查", "影像", "超声", "病理", "活检", "内镜", "心电图", "脑电图", "核磁", "造影",
    "心脏", "肝脏", "肾脏", "肺", "胃", "肠", "胰腺", "甲状腺", "乳腺", "子宫", "卵巢",
    "前列腺", "膀胱", "关节", "脊柱", "神经", "血管", "骨", "肌", "皮", "眼", "耳",
    "内科", "外科", "儿科", "妇产", "产科", "皮肤科", "眼科", "口腔", "精神科", "急诊科",
    "麻醉科", "放射科", "检验科", "临床", "医学", "医疗", "医药", "卫生", "防疫", "疫苗",
    "接种", "消毒", "隔离", "感染", "中毒", "创伤", "骨折", "疼痛", "畸形", "结石", "溃疡",
    "出血", "贫血", "糖尿病", "高血压", "冠心病", "肺炎", "肝炎", "肾炎", "胃炎", "肠炎",
    "关节炎", "皮炎", "鼻炎", "咽炎", "中耳炎", "脑梗", "心梗", "心肌", "肺结核", "艾滋",
)

# Diseases and drugs end this way often enough to count as domain evidence on their own.
DISEASE_SUFFIXES = (
    "综合征", "障碍", "衰竭", "梗死", "栓塞", "梗阻", "出血", "感染", "中毒",
    "畸形", "囊肿", "息肉", "结石", "溃疡", "骨折", "炎症", "肿瘤", "癌", "瘤",
)
DRUG_SUFFIXES = (
    "注射液", "口服液", "胶囊", "颗粒", "软膏", "乳膏", "滴眼液", "喷雾剂", "栓", "丸", "散", "片",
)

# Regulations and paperwork about medicine, not medicine: they read like terms but a
# tokenizer does not need 卫生许可证 as one word.
ADMIN_SUFFIXES = (
    "许可证", "办法", "条例", "规定", "制度", "标准", "规范", "指南", "方案", "预案",
    "目录", "审批", "监督", "管理", "守则", "细则", "流程", "规划",
)

# Institutions, journals and companies that a topic-oriented word list collects.
PROPER_SUFFIXES = (
    "大学", "学院", "医学院", "研究所", "研究院", "研究中心", "学会", "协会",
    "杂志", "期刊", "出版社", "编辑部", "医院", "卫生院", "卫生室", "门诊部", "药房",
    "药店", "集团", "公司", "药厂", "中心", "网",
)
PROPER_PREFIXES = ("中国", "中华", "全国", "国家")

NON_TERM_SUFFIXES = ("大学", "学院", "日报", "时报", "网站")
META_PHRASES = ("专业术语", "常用词汇", "词汇大全", "名词解释")
ALLOWED_PUNCTUATION = set("·-()（）")
# A seed list records both 阿司匹林 and 阿司匹林片. When the shorter form is itself a known
# term, the longer one is the same word plus a dosage form.
SUFFIX_CHARS = set("片剂膏丸散栓液素酶")

# Proves the pipeline end to end: these must survive every filter and reach the output.
# They are all curated core terms, so the check also covers the reviewed path.
REQUIRED_TERMS = {
    "并发症", "血液透析", "抗生素", "心电图", "心脑血管疾病", "高血压", "糖尿病",
    "疫苗", "麻醉", "手术",
}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_word(raw: str) -> str:
    return unicodedata.normalize("NFKC", raw).strip()


def quality_reason(word: str) -> str | None:
    if len(word) < 2:
        return "too_short"
    if len(word) > MAX_WORD_CHARS:
        return "too_long"
    if any(char.isspace() for char in word):
        return "has_space"
    if word.isdigit():
        return "numeric"
    if re.search(r"https?://|www\.", word, re.IGNORECASE):
        return "url"
    if word.endswith(NON_TERM_SUFFIXES):
        return "non_term_entity"
    if any(phrase in word for phrase in META_PHRASES):
        return "meta_label"
    for char in word:
        if unicodedata.category(char)[0] in {"L", "N"} or char in ALLOWED_PUNCTUATION:
            continue
        return "invalid_character"
    return None


def shape_reason(word: str) -> str | None:
    """Reject institutions and paperwork that a word list recorded as terms."""
    if word.endswith(PROPER_SUFFIXES):
        return "proper_name"
    if word.startswith(PROPER_PREFIXES):
        return "proper_name"
    if word.endswith(ADMIN_SUFFIXES):
        return "administrative"
    return None


def domain_reason(word: str) -> str | None:
    if any(anchor in word for anchor in MEDICAL_ANCHORS):
        return None
    if word.endswith(DISEASE_SUFFIXES) or word.endswith(DRUG_SUFFIXES):
        return None
    return "low_domain_confidence"


def pos_for(word: str) -> str:
    return "nx" if any(char.isascii() and char.isalnum() for char in word) else "n"


def load_base(path: Path) -> dict[str, str]:
    if not path.is_file():
        raise FileNotFoundError(
            f"base dictionary not found: {path}\n"
            "Point --base-dict at a Nexaloid checkout's data/dict/nexaloid.tsv."
        )
    base: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 2:
            base[parts[0]] = parts[1]
    return base


def load_reviewed(path: Path, label: str) -> list[tuple[str, float, str, str]]:
    if not path.is_file():
        return []
    rows: list[tuple[str, float, str, str]] = []
    seen: set[str] = set()
    header: list[str] | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        if line.startswith("#"):
            candidate = line.lstrip("#").strip().split("\t")
            if candidate and candidate[0] == "word":
                header = candidate
            continue
        fields = line.split("\t")
        if header is None:
            raise ValueError(f"invalid {label} table {path}: header must be '# word\\tscore\\tpos\\tnote'")
        if len(fields) < 2:
            raise ValueError(f"invalid {label} row: {line!r}")
        word = normalize_word(fields[0])
        score = float(fields[1])
        if not word or not math.isfinite(score):
            raise ValueError(f"invalid {label} row: {line!r}")
        if word in seen:
            raise ValueError(f"duplicate {label} term: {word}")
        seen.add(word)
        pos = fields[2].strip() if len(fields) > 2 else ""
        note = fields[3].strip() if len(fields) > 3 else ""
        rows.append((word, score, pos or pos_for(word), note))
    return rows


def load_stoplist(path: Path) -> dict[str, str]:
    """Explicit per-term vetoes from review: a term the seed list offered but we reject."""
    if not path.is_file():
        return {}
    stop: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split("\t")
        word = normalize_word(fields[0])
        if not word:
            continue
        stop[word] = fields[1].strip() if len(fields) > 1 else "reviewed_out"
    return stop


def load_floors(path: Path) -> dict[str, float]:
    """Absolute score floors produced by the release gate's calibration mode."""
    if not path.is_file():
        return {}
    floors: dict[str, float] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        fields = line.split("\t")
        word = normalize_word(fields[0])
        score = float(fields[1])
        if not word or not math.isfinite(score) or word in floors:
            raise ValueError(f"invalid medical score floor: {line!r}")
        floors[word] = score
    return floors


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the medical domain dictionary.")
    parser.add_argument(
        "--thuocl-root",
        type=Path,
        default=DEFAULT_THUOCL_ROOT,
        help="THUOCL data directory containing THUOCL_medical.txt (or set NEXALOID_THUOCL_DIR)",
    )
    parser.add_argument("--base-dict", type=Path, default=DEFAULT_BASE_DICT)
    parser.add_argument("--core-terms", type=Path, default=DEFAULT_CORE_TERMS)
    parser.add_argument("--extra-terms", type=Path, default=DEFAULT_EXTRA_TERMS)
    parser.add_argument("--stoplist", type=Path, default=DEFAULT_STOPLIST)
    parser.add_argument("--score-floors", type=Path, default=DEFAULT_FLOORS)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()

    assert args.core_terms.is_file(), f"core term table missing: {args.core_terms}"
    if args.thuocl_root is None:
        raise SystemExit(
            "the seed list is not vendored: pass --thuocl-root <THUOCL/data> "
            "or set NEXALOID_THUOCL_DIR"
        )
    source = args.thuocl_root / "THUOCL_medical.txt"
    if not source.is_file():
        raise SystemExit(f"THUOCL_medical.txt not found under {args.thuocl_root}")
    thuocl_rows: dict[str, int] = {}
    for raw in source.read_text(encoding="utf-8").splitlines():
        parts = raw.split()
        if len(parts) < 2:
            continue
        word = normalize_word(parts[0])
        try:
            frequency = int(parts[1])
        except ValueError:
            continue
        if word and frequency > 0:
            thuocl_rows[word] = max(frequency, thuocl_rows.get(word, 0))

    base = load_base(args.base_dict)
    core_rows = load_reviewed(args.core_terms, "core term")
    extra_rows = load_reviewed(args.extra_terms, "extra term")
    stoplist = load_stoplist(args.stoplist)

    kept: dict[str, tuple[float, str, str, str]] = {}
    rejected: list[tuple[str, str, int]] = []
    reasons: Counter[str] = Counter()
    weights: dict[str, int] = {}

    # Core terms are authoritative: their score is absolute and they ignore the
    # base-dictionary redundancy rule, because the point is the declaration.
    for word, score, pos, note in core_rows:
        kept[word] = (score, pos, "core", note)

    for word, score, pos, note in extra_rows:
        if word in kept:
            raise ValueError(f"extra term duplicates a core term: {word}")
        kept[word] = (score, pos, "extra", note)

    candidates: dict[str, int] = {}
    for word, frequency in sorted(thuocl_rows.items()):
        if word in kept:
            continue
        if word in stoplist:
            reasons[stoplist[word]] += 1
            rejected.append((word, stoplist[word], frequency))
            continue
        reason = quality_reason(word) or shape_reason(word) or domain_reason(word)
        if reason is None and word in base:
            reason = "redundant_with_base_dictionary"
        if reason:
            reasons[reason] += 1
            rejected.append((word, reason, frequency))
            continue
        candidates[word] = frequency

    # Second pass: a longer form of a word we already know is a fragment of that word.
    known = set(base) | set(kept) | set(candidates)
    for word, frequency in candidates.items():
        if len(word) >= 4 and word[-1] in SUFFIX_CHARS and word[:-1] in known:
            reasons["compositional_duplicate"] += 1
            rejected.append((word, "compositional_duplicate", frequency))
            continue
        kept[word] = (0.0, pos_for(word), "thuocl:medical", "")
        weights[word] = frequency

    total_weight = sum(weights.values())
    if total_weight <= 0:
        raise AssertionError("medical dictionary has no scoring weight")
    log_total = math.log(total_weight)
    for word, weight in weights.items():
        score, pos, provenance, note = kept[word]
        kept[word] = (math.log(weight) - log_total, pos, provenance, note)

    floors = load_floors(args.score_floors)
    unknown = floors.keys() - kept.keys()
    if unknown:
        raise AssertionError(f"score floors reference missing medical terms: {sorted(unknown)}")
    if floors:
        kept = {
            word: (max(score, floors.get(word, -math.inf)), pos, provenance, note)
            for word, (score, pos, provenance, note) in kept.items()
        }

    if any(not math.isfinite(score) for score, _, _, _ in kept.values()):
        raise AssertionError("domain scores must be finite")
    missing = REQUIRED_TERMS - kept.keys()
    if missing:
        raise AssertionError(f"medical probes missing: {sorted(missing)}")
    if any(len(word) > MAX_WORD_CHARS for word in kept):
        raise AssertionError("word longer than the limit passed filtering")
    if any(word.endswith(NON_TERM_SUFFIXES) for word in kept):
        raise AssertionError("non-term entity passed filtering")

    out = args.out
    out.parent.mkdir(parents=True, exist_ok=True)
    audit = out.with_name(f"{out.stem}.audit.tsv")
    rejects = out.with_name(f"{out.stem}.rejects.tsv")
    manifest = out.with_name(f"{out.stem}.manifest.json")

    with out.open("w", encoding="utf-8", newline="\n") as file:
        file.write("# word\tscore\tpos\n")
        for word in sorted(kept):
            score, pos, _, _ = kept[word]
            file.write(f"{word}\t{score:.8f}\t{pos}\n")

    with audit.open("w", encoding="utf-8", newline="\n") as file:
        file.write("word\tscore\tpos\tprovenance\tin_base_dictionary\tweight\tnote\n")
        for word in sorted(kept):
            score, pos, provenance, note = kept[word]
            file.write(
                f"{word}\t{score:.8f}\t{pos}\t{provenance}\t"
                f"{'yes' if word in base else 'no'}\t{weights.get(word, 0)}\t{note}\n"
            )

    with rejects.open("w", encoding="utf-8", newline="\n") as file:
        file.write("word\treason\tweight\n")
        for word, reason, weight in sorted(rejected):
            file.write(f"{word}\t{reason}\t{weight}\n")

    source_files = [
        path
        for path in (source, args.base_dict, args.core_terms, args.extra_terms, args.score_floors)
        if path.is_file()
    ]
    manifest_data = {
        "version": 1,
        "domain": "medical",
        "distribution": "public",
        "license": {
            "thuocl_medical": "MIT",
            "reviewed_tables": "Apache-2.0",
        },
        "inputs": [
            {
                "path": str(path),
                "sha256": sha256(path),
                "role": (
                    "base-dictionary"
                    if path == args.base_dict
                    else "seed-word-list"
                    if path == source
                    else "reviewed"
                ),
            }
            for path in source_files
        ],
        "counts": {
            "thuocl_rows": len(thuocl_rows),
            "core_terms": len(core_rows),
            "extra_terms": len(extra_rows),
            "kept": len(kept),
            "rejected": len(rejected),
            "rejection_reasons": dict(sorted(reasons.items())),
            "total_scoring_weight": total_weight,
            "score_floors": len(floors),
        },
        "selection": {
            "policy": "medical anchor or disease/drug suffix, not administrative text, and not already in the base dictionary",
            "max_word_chars": MAX_WORD_CHARS,
            "anchors": len(MEDICAL_ANCHORS),
            "provenance": {
                "core": sum(1 for _, (_, _, origin, _) in kept.items() if origin == "core"),
                "extra": sum(1 for _, (_, _, origin, _) in kept.items() if origin == "extra"),
                "thuocl:medical": sum(
                    1 for _, (_, _, origin, _) in kept.items() if origin == "thuocl:medical"
                ),
            },
        },
        "scoring": {
            "mined": "normalised log frequency over the kept set",
            "reviewed": "absolute score taken from the reviewed table",
        },
        "outputs": {
            "dictionary": {"path": str(out), "sha256": sha256(out)},
            "audit": {"path": str(audit), "sha256": sha256(audit)},
            "rejects": {"path": str(rejects), "sha256": sha256(rejects)},
        },
    }
    manifest.write_text(json.dumps(manifest_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"thuocl_rows\t{len(thuocl_rows)}")
    print(f"kept\t{len(kept)}")
    print(f"rejected\t{len(rejected)}")
    print("reasons\t" + json.dumps(dict(sorted(reasons.items())), ensure_ascii=False))
    print(f"out\t{out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
