#!/usr/bin/env python3
"""Fetch the CCKS 2019 Chinese medical NER rows as JSONL.

The dataset is served by the Hugging Face datasets server; the parquet files need
pyarrow, which this repository does not depend on, so the rows are paged instead.
The corpus is competition data with no declared licence: internal research only,
not redistributed. Only the derived dataset and the model stay local.

    $env:HTTPS_PROXY = "http://127.0.0.1:7890"
    python tools/fetch_medical_ner.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATASET = "doushabao4766/ccks_2019_ner_k_V3"
BASE = "https://datasets-server.huggingface.co/rows"
SOURCE = f"https://huggingface.co/datasets/{DATASET}"
LICENSE = "no declared licence; competition data, internal research only"


def fetch_page(split: str, offset: int, length: int, retries: int = 8) -> dict:
    query = urllib.parse.urlencode(
        {"dataset": DATASET, "config": "default", "split": split, "offset": offset, "length": length}
    )
    url = f"{BASE}?{query}"
    for attempt in range(retries):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "nexaloid-fetch-ner"})
            with urllib.request.urlopen(request, timeout=90) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            # The datasets server rate-limits a long page walk; honour Retry-After and slow down.
            if attempt + 1 == retries:
                raise SystemExit(f"{url}: HTTP {error.code}") from error
            wait = int(error.headers.get("Retry-After") or 0) or min(60, 5 * (attempt + 1))
            print(f"{split}\t{offset}\tHTTP {error.code}, retrying in {wait}s")
            time.sleep(wait)
        except (urllib.error.URLError, TimeoutError) as error:
            if attempt + 1 == retries:
                raise SystemExit(f"{url}: {error}") from error
            time.sleep(2 * (attempt + 1))
    raise SystemExit("unreachable")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out-dir", type=Path, default=ROOT / "data" / "raw" / "ccks2019")
    parser.add_argument("--page-size", type=int, default=100)
    parser.add_argument("--delay", type=float, default=0.5, help="seconds between pages")
    parser.add_argument("--splits", default="train,validation,test")
    args = parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)

    for split in args.splits.split(","):
        rows: list[dict] = []
        offset = 0
        total = None
        while total is None or offset < total:
            page = fetch_page(split, offset, args.page_size)
            total = int(page["num_rows_total"])
            for entry in page["rows"]:
                rows.append(entry["row"])
            offset += args.page_size
            print(f"{split}\t{min(offset, total)}/{total}")
            time.sleep(args.delay)
        target = args.out_dir / f"{split}.jsonl"
        with target.open("w", encoding="utf-8", newline="\n") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        print(f"{split}\trows={len(rows)}\tsha256={digest}")

    (args.out_dir / "source.json").write_text(
        json.dumps({"source": SOURCE, "licence": LICENSE, "dataset": DATASET}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
