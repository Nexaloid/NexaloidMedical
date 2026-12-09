"""Release gate for the medical domain dictionary.

Three independent assertions, all of which must hold:

1. **Term set is frozen.** ``data/reviewed/medical_baseline.json`` records the count and
   the SHA-256 of the sorted term list. Any addition, removal or rename changes the
   digest, so a dictionary change cannot slip in unnoticed: the reviewer either accepts
   it by re-running with ``--write-baseline`` or fixes the build.
2. **Every term survives the runtime.** Loaded as a domain dictionary, each term must
   come back as a single token at its own span in both Accurate and Search mode. A term
   the base dictionary already handled but the domain dictionary breaks counts as a
   regression and fails the gate. A term that splits into whole words is reported as
   compositional; a term that splits into single characters is a hard failure.
3. **The corpus still segments as recorded.** ``data/regression/medical_cases.tsv`` pins
   real medical sentences to their expected segmentation, so a score tweak that fixes one
   term cannot quietly damage another.

The entity half of a release bundle is not gated here: there is no medical entity model
yet. See README, "Status".
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DICT = ROOT / "data" / "releases" / "domain_dicts" / "medical.tsv"
DEFAULT_BASELINE = ROOT / "data" / "reviewed" / "medical_baseline.json"
DEFAULT_CASES = ROOT / "data" / "regression" / "medical_cases.tsv"
DEFAULT_CORE_TERMS = ROOT / "data" / "reviewed" / "medical_core_terms.tsv"

REQUIRED_TERMS = {
    "并发症", "血液透析", "抗生素", "心电图", "心脑血管疾病", "高血压", "糖尿病",
    "疫苗", "麻醉", "手术",
}


def load_dictionary(path: Path) -> list[tuple[str, float]]:
    rows: list[tuple[str, float]] = []
    seen: set[str] = set()
    with path.open(encoding="utf-8", newline="") as file:
        for row in csv.reader(file, delimiter="\t"):
            if not row or row[0].startswith("#"):
                continue
            if len(row) < 2 or not row[0] or row[0] in seen:
                raise ValueError(f"invalid medical dictionary row: {row}")
            score = float(row[1])
            if not math.isfinite(score):
                raise ValueError(f"invalid medical score: {row}")
            seen.add(row[0])
            rows.append((row[0], score))
    return rows


def term_digest(words: set[str]) -> str:
    return hashlib.sha256("".join(f"{word}\n" for word in sorted(words)).encode("utf-8")).hexdigest()


def check_baseline(rows: list[tuple[str, float]], path: Path, write: bool) -> dict:
    words = {word for word, _ in rows}
    current = {"count": len(words), "sha256": term_digest(words)}
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"baseline_written": str(path), **current}, separators=(",", ":")))
        return current
    if not path.is_file():
        raise AssertionError(
            f"baseline missing: {path} (run with --write-baseline once, then review every change)"
        )
    recorded = json.loads(path.read_text(encoding="utf-8"))
    if recorded != current:
        raise AssertionError(
            f"medical term set changed: baseline={recorded} current={current}. "
            "Review the new terms, then refresh with --write-baseline."
        )
    return current


def load_nexaloid(nexaloid_dir: Path):
    sys.path.insert(0, str(nexaloid_dir / "bindings" / "python" / "src"))
    if sys.platform == "win32":
        library = nexaloid_dir / "core" / "zig-out" / "bin" / "nexaloid.dll"
    elif sys.platform == "darwin":
        library = nexaloid_dir / "core" / "zig-out" / "lib" / "libnexaloid.dylib"
    else:
        library = nexaloid_dir / "core" / "zig-out" / "lib" / "libnexaloid.so"
    os.environ["NEXALOID_LIB"] = str(library)

    from nexaloid import Mode, Tokenizer

    return Mode, Tokenizer


def load_core_words(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    words: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        word = line.split("\t", 1)[0].strip()
        if word:
            words.add(word)
    return words


def has_full_span(tokens, word: str) -> bool:
    return any(
        token.text == word and token.start_char == 0 and token.end_char == len(word)
        for token in tokens
    )


def split_is_damaging(tokens) -> bool:
    """A term that breaks into whole words is compositional; one that breaks into single
    characters lost information. Only the second case is a gate failure."""
    return any(len(token.text) == 1 and "\u3400" <= token.text <= "\u9fff" for token in tokens)


def check_spans(rows, dictionary: Path, Tokenizer, Mode, core_words: set[str]) -> dict:
    base = Tokenizer()
    overlay = Tokenizer()
    overlay.load_userdict(dictionary)
    failures: list[dict] = []
    compositional: list[dict] = []
    regressions = 0
    try:
        for word, score in rows:
            before = base.tokenize(word, Mode.ACCURATE)
            after = overlay.tokenize(word, Mode.ACCURATE)
            search = overlay.tokenize(word, Mode.SEARCH)
            if has_full_span(after, word) and has_full_span(search, word):
                continue
            if has_full_span(before, word):
                regressions += 1
            record = {
                "word": word,
                "score": round(score, 8),
                "accurate": [token.text for token in after],
                "search": [token.text for token in search],
                "base_full_span": has_full_span(before, word),
                "core": word in core_words,
            }
            if word in core_words or split_is_damaging(after):
                record["competitor_score"] = round(sum(token.score for token in after), 8)
                failures.append(record)
            else:
                compositional.append(record)
    finally:
        base.close()
        overlay.close()
    return {
        "failures": failures,
        "compositional": compositional,
        "base_regressions": regressions,
    }


def write_floors(path: Path, failures: list[dict]) -> None:
    """Pin each damaged term to a score that beats the competing path."""
    floors = [entry["competitor_score"] + 0.5 for entry in failures]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as file:
        file.write("# word\tminimum_score\n")
        for entry, floor in sorted(zip(failures, floors), key=lambda item: item[0]["word"]):
            file.write(f"{entry['word']}\t{floor:.8f}\n")


def check_cases(path: Path, dictionary: Path, Tokenizer, Mode) -> tuple[list[dict], int]:
    if not path.is_file():
        raise AssertionError(f"regression cases missing: {path}")
    tokenizer = Tokenizer()
    tokenizer.load_userdict(dictionary)
    mismatches: list[dict] = []
    total = 0
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#"):
                continue
            text, expected = line.split("\t", 1)
            total += 1
            actual = " ".join(token.text for token in tokenizer.tokenize(text, Mode.ACCURATE))
            if actual != expected:
                mismatches.append({"text": text, "expected": expected, "actual": actual})
    finally:
        tokenizer.close()
    return mismatches, total


def check_bundle(bundle_dir: Path, Tokenizer) -> dict:
    """Load a release bundle the way a consumer would.

    The dictionary gate loads the committed TSV, so it never exercises the bundle the
    repository ships. The manifest is checked against the providers it declares first:
    a bundle edited to claim a newer ABI than its binaries carry must fail here.
    """
    manifest_path = bundle_dir / "release.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        declared = manifest.get("compat", {}).get("plugin_abi")
        contradicting = [
            f"{entry.get('name')} is ABI {entry.get('abi_version')}"
            for entry in manifest.get("plugins", [])
            if declared is not None and entry.get("abi_version") != declared
        ]
        if contradicting:
            return {
                "bundles": 1,
                "failures": 1,
                "detail": f"{bundle_dir.name}: manifest says plugin_abi {declared} but "
                + "; ".join(contradicting),
            }

    tokenizer = Tokenizer()
    try:
        tokenizer.load_domain_bundle(str(bundle_dir))
        return {"bundles": 1, "failures": 0, "detail": str(bundle_dir.name)}
    except Exception as error:  # noqa: BLE001
        return {"bundles": 1, "failures": 1, "detail": f"{bundle_dir.name}: {str(error)[:200]}"}
    finally:
        tokenizer.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Gate the medical dictionary before release.")
    parser.add_argument("--dict", type=Path, default=DEFAULT_DICT)
    parser.add_argument("--baseline", type=Path, default=DEFAULT_BASELINE)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--nexaloid-dir", type=Path, default=ROOT.parent / "Nexaloid")
    parser.add_argument("--core-terms", type=Path, default=DEFAULT_CORE_TERMS)
    parser.add_argument("--bundle", type=Path, help="load this release bundle the way a consumer would")
    parser.add_argument("--write-baseline", action="store_true")
    parser.add_argument("--write-score-floors", type=Path)
    parser.add_argument(
        "--baseline-only",
        action="store_true",
        help="check the committed dictionary against the baseline and exit; needs no core checkout",
    )
    args = parser.parse_args()

    rows = load_dictionary(args.dict)
    words = {word for word, _ in rows}
    missing = REQUIRED_TERMS - words
    if missing:
        raise AssertionError(f"required medical terms missing: {sorted(missing)}")

    baseline = check_baseline(rows, args.baseline, args.write_baseline)
    if args.write_baseline or args.baseline_only:
        return 0

    Mode, Tokenizer = load_nexaloid(args.nexaloid_dir)
    if args.bundle is not None:
        # The dictionary span gate is its own releasekit step; this mode only asks whether
        # the bundle about to be published loads the way a consumer would.
        bundle = check_bundle(args.bundle, Tokenizer)
        print(json.dumps({"bundle": bundle}, ensure_ascii=False))
        return 1 if bundle["failures"] else 0
    spans = check_spans(rows, args.dict, Tokenizer, Mode, load_core_words(args.core_terms))

    if args.write_score_floors:
        write_floors(args.write_score_floors, spans["failures"])
        print(
            json.dumps(
                {
                    "score_floors_written": str(args.write_score_floors),
                    "entries": len(spans["failures"]),
                },
                separators=(",", ":"),
            )
        )
        return 0

    mismatches, case_total = check_cases(args.cases, args.dict, Tokenizer, Mode)

    for failure in spans["failures"][:20]:
        print(json.dumps(failure, ensure_ascii=False, separators=(",", ":")))
    for entry in spans["compositional"][:5]:
        print(json.dumps({"compositional": entry["word"], "accurate": entry["accurate"]}, ensure_ascii=False, separators=(",", ":")))
    for mismatch in mismatches:
        print(json.dumps(mismatch, ensure_ascii=False, separators=(",", ":")))

    summary = {
        "terms": len(rows),
        "baseline_sha256": baseline["sha256"],
        "span_failures": len(spans["failures"]),
        "compositional": len(spans["compositional"]),
        "base_regressions": spans["base_regressions"],
        "cases": case_total,
        "case_failures": len(mismatches),
    }
    print(json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
    failed = bool(spans["failures"] or spans["base_regressions"] or mismatches)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
