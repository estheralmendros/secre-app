"""Hand-run search benchmark (not collected by pytest): python tests/bench_search.py <tmpdir>

Builds a search.db with 2,000 generated docs of about 50 KB each in <tmpdir> and times 20 runs of two
queries with limit=20. Target: p95 under 200 ms on the dev PC and under 1 s on the Pi 3B.
Self-contained: imports only app.search.*; run it from the backend/ directory.
"""

from __future__ import annotations

import datetime as dt
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # backend/, when run as a file

from app.search.query import parse_query
from app.search.store import DocRow, open_search_db, search, upsert_doc

DOCS = 2000
DOC_BYTES = 50 * 1024
RUNS = 20
NOW = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)
COMMON = ["de", "la", "el", "en", "que", "y", "a", "los", "se", "del", "las", "por", "un", "para", "con"]
SYLLABLES = [c + v for c in "bcdfglmnpqrstvz" for v in "aeiou"] + [
    "que",
    "con",
    "pre",
    "tra",
    "sin",
    "des",
    "ción",
    "mente",
    "ar",
    "er",
    "ir",
    "or",
    "al",
    "es",
]


def vocabulary(rng: random.Random, size: int = 20000) -> list[str]:
    words = {"".join(rng.choice(SYLLABLES) for _ in range(rng.randint(2, 5))) for _ in range(size * 2)}
    return sorted(words)[:size] + ["caldera", "presupuesto", "reunion"]


def make_text(rng: random.Random, vocab: list[str]) -> str:
    out, size = [], 0
    while size < DOC_BYTES:
        word = rng.choice(COMMON) if rng.random() < 0.4 else rng.choice(vocab)
        out.append(word)
        size += len(word) + 1
    return " ".join(out)


def p95(values: list[float]) -> float:
    return statistics.quantiles(values, n=20)[-1]


def main(tmpdir: Path) -> None:
    tmpdir.mkdir(parents=True, exist_ok=True)
    path = tmpdir / "bench-search.db"
    path.unlink(missing_ok=True)
    rng = random.Random(42)
    vocab = vocabulary(rng)
    conn = open_search_db(path)
    started = time.perf_counter()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for i in range(DOCS):
            row = DocRow(
                "doc", f"bench/f{i}.txt", f"documento {i} {rng.choice(vocab)}", make_text(rng, vocab), "",
                "2026-12-01T00:00:00Z", {}, root="bench", path=f"f{i}.txt",
            )  # fmt: skip
            upsert_doc(conn, row, NOW)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    print(f"built {DOCS} docs of ~{DOC_BYTES // 1024} KB in {time.perf_counter() - started:.1f}s")
    prefix = "con"  # a common 3-letter prefix: expands to many vocabulary words
    for text in ("de la caldera", prefix):
        parsed = parse_query(text)
        times = []
        for _ in range(RUNS):
            t0 = time.perf_counter()
            hits, _more = search(conn, parsed, kinds=frozenset({"doc"}), limit=20, offset=0)
            times.append((time.perf_counter() - t0) * 1000)
        print(
            f"{text!r:18} hits={len(hits):2} median={statistics.median(times):7.1f} ms "
            f"p95={p95(times):7.1f} ms max={max(times):7.1f} ms"
        )
    conn.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python tests/bench_search.py <tmpdir>")
    main(Path(sys.argv[1]))
