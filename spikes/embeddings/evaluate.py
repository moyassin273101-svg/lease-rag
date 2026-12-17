"""P-16 embedding spike, step 2 (throwaway): vector and hybrid recall, CPU throughput, latency.

Runs in a throwaway container with torch (CPU) and sentence-transformers, offline, on the JSON
written by ``dump.py`` (synthetic data only). Prints one markdown block per model.

    python evaluate.py DATA.json MODEL_DIR [MODEL_DIR ...]
"""

import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import torch
from sentence_transformers import SentenceTransformer

KS = (1, 3, 5, 10)
RRF_K = 60
THROUGHPUT_CHUNKS = 512
LATENCY_QUERIES = 300


def prefixes(model_dir: str) -> tuple[str, str]:
    # E5 models expect "query: " and "passage: "; bge-m3 dense vectors use none.
    return ("query: ", "passage: ") if "e5" in model_dir.lower() else ("", "")


def dedup(keys: list[tuple[str, int]]) -> list[tuple[str, int]]:
    seen: set[tuple[str, int]] = set()
    out = []
    for key in keys:
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out


WEIGHTS = ((1.0, 1.0), (1.0, 0.7), (1.0, 0.5))  # (keyword, vector)


def rrf(
    keyword: list[tuple[str, int]], vector: list[tuple[str, int]], weights=(1.0, 1.0)
) -> list[tuple[str, int]]:
    score: dict[tuple[str, int], float] = defaultdict(float)
    for weight, ranking in zip(weights, (keyword, vector)):
        for rank, key in enumerate(ranking, start=1):
            score[key] += weight / (RRF_K + rank)
    return sorted(score, key=lambda key: -score[key])


def recall(ranks: list[int | None]) -> dict[int, float]:
    return {k: sum(1 for r in ranks if r is not None and r <= k) / len(ranks) for k in KS}


def rank_of(ranking: list[tuple[str, int]], wanted: tuple[str, int]) -> int | None:
    return next((i for i, key in enumerate(ranking, start=1) if key == wanted), None)


def main(data_path: str, model_dirs: list[str]) -> None:
    torch.set_num_threads(max(1, torch.get_num_threads()))
    data = json.loads(Path(data_path).read_text(encoding="utf-8"))
    questions, chunks = data["questions"], data["chunks"]
    chunk_keys = [(c["contract_number"], c["page_from"]) for c in chunks]
    groups = {
        "all": lambda q: True,
        "lookup": lambda q: q["group"] == "lookup",
        "clause": lambda q: q["group"] == "clause",
        "paraphrase": lambda q: q["group"] == "paraphrase",
        "scanned (OCR)": lambda q: q["kind"] == "scanned",
    }
    keyword = {
        i: dedup([tuple(k) for k in q["keyword"]]) for i, q in enumerate(questions)
    }
    print(f"threads={torch.get_num_threads()} questions={len(questions)} chunks={len(chunks)}")
    print("\n## keyword only")
    for name, belongs in groups.items():
        ranks = [rank_of(keyword[i], (q["number"], q["page"]))
                 for i, q in enumerate(questions) if belongs(q)]
        r = recall(ranks)
        print(f"| {name} | {len(ranks)} | " + " | ".join(f"{r[k]:.2f}" for k in KS) + " |")

    for model_dir in model_dirs:
        query_prefix, passage_prefix = prefixes(model_dir)
        model = SentenceTransformer(model_dir, device="cpu")
        passages = [
            passage_prefix + (c["context"] or "") + "\n" + c["text"] for c in chunks
        ]
        vectors = model.encode(passages, batch_size=32, normalize_embeddings=True)
        # Throughput on passages of the corpus' own length, repeated to THROUGHPUT_CHUNKS.
        sample = (passages * (THROUGHPUT_CHUNKS // len(passages) + 1))[:THROUGHPUT_CHUNKS]
        start = time.perf_counter()
        model.encode(sample, batch_size=32, normalize_embeddings=True)
        throughput = THROUGHPUT_CHUNKS / (time.perf_counter() - start)
        # Query latency: one query at a time, as the API embeds it.
        timings = []
        texts = [q["text"] for q in questions]
        model.encode([query_prefix + texts[0]], normalize_embeddings=True)  # warm-up
        for position in range(LATENCY_QUERIES):
            text = query_prefix + texts[position % len(texts)]
            start = time.perf_counter()
            model.encode([text], normalize_embeddings=True)
            timings.append((time.perf_counter() - start) * 1000)
        timings.sort()
        p50 = statistics.median(timings)
        p95 = timings[int(0.95 * len(timings)) - 1]
        query_vectors = model.encode(
            [query_prefix + t for t in texts], normalize_embeddings=True
        )
        scores = np.asarray(query_vectors) @ np.asarray(vectors).T
        chars = statistics.mean(len(p) for p in passages)
        print(f"\n## {Path(model_dir).name}: dim={vectors.shape[1]} "
              f"throughput={throughput:.1f} chunks/s (mean {chars:.0f} chars) "
              f"50k chunks={50000 / throughput / 3600:.2f} h "
              f"query p50={p50:.0f} ms p95={p95:.0f} ms")
        for label in ["vector"] + [f"hybrid {w}" for w in WEIGHTS]:
            print(f"\n### {label}")
            for name, belongs in groups.items():
                ranks = []
                for i, q in enumerate(questions):
                    if not belongs(q):
                        continue
                    order = np.argsort(-scores[i])
                    vector = dedup([chunk_keys[j] for j in order[:50]])
                    ranking = (
                        vector if label == "vector"
                        else rrf(keyword[i], vector, WEIGHTS[[f"hybrid {w}" for w in WEIGHTS].index(label)])
                    )
                    ranks.append(rank_of(ranking, (q["number"], q["page"])))
                r = recall(ranks)
                print(f"| {name} | {len(ranks)} | "
                      + " | ".join(f"{r[k]:.2f}" for k in KS) + " |")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
