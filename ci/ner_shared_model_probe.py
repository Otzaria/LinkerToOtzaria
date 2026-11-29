#!/usr/bin/env python3
"""Replay a fixed normalized corpus, checking every result during a bounded soak.

The no-argument case remains a quick 800-line 1/2/4/8-concurrency canary. Real
qualification uses --corpus, --expected-output and a sustained --soak-seconds.
This client never changes the server, loads another model, or publishes links.
"""
from __future__ import annotations

import argparse
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import gzip
import hashlib
import json
from pathlib import Path
import sys
import time
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ner_handoff import load_json_strict, validate_ner_result, write_json_atomic


def _unique(items):
    value = {}
    for key, item in items:
        if key in value:
            raise ValueError(f"duplicate JSON key {key!r}")
        value[key] = item
    return value


def load_corpus(path):
    if path is None:
        texts = [f"עיין מסכת ברכות דף ב עמוד א בדיקת עומס {request}-{line}"
                 for request in range(8) for line in range(100)]
        raw = json.dumps(texts, ensure_ascii=False).encode("utf-8")
        return texts, None, hashlib.sha256(raw).hexdigest()
    raw = Path(path).read_bytes()
    decoded = gzip.decompress(raw) if str(path).endswith(".gz") else raw
    value = json.loads(decoded, object_pairs_hook=_unique)
    if isinstance(value, dict):
        value = value.get("texts", value.get("cases", value.get("rows")))
    if not isinstance(value, list) or not value:
        raise ValueError("corpus must contain a nonempty ordered list of texts/cases")
    if all(isinstance(item, str) for item in value):
        texts, expected = value, None
    else:
        if not all(isinstance(item, dict) and isinstance(item.get("normalized"), str) for item in value):
            raise ValueError("each corpus case must provide its exact normalized text")
        texts = [item["normalized"] for item in value]
        expected = [item["ner"] for item in value] if all("ner" in item for item in value) else None
        if expected is None and any("ner" in item for item in value):
            raise ValueError("partial golden corpus: some cases lack ner results")
    return texts, expected, hashlib.sha256(raw).hexdigest()


def get_json(base, path):
    with urlopen(base + path, timeout=20) as response:
        return json.loads(response.read(), object_pairs_hook=_unique)


def post(base, texts, lang):
    request = Request(base + "/bulk-recognize-entities",
                      data=json.dumps({"lang": lang, "texts": texts}, ensure_ascii=False).encode("utf-8"),
                      headers={"Content-Type": "application/json"}, method="POST")
    started = time.monotonic()
    with urlopen(request, timeout=600) as response:
        value = json.loads(response.read(), object_pairs_hook=_unique)
    if not isinstance(value, dict) or set(value) != {"results"} or not isinstance(value["results"], list) or len(value["results"]) != len(texts):
        raise RuntimeError("invalid NER bulk response shape/count")
    for index, (text, result) in enumerate(zip(texts, value["results"])):
        validate_ner_result(result, text, f"probe.results[{index}]")
    return value["results"], time.monotonic() - started


def replay(base, texts, lang, request_size, concurrency):
    """At most concurrency requests in flight; completion order cannot reorder rows."""
    batches = [texts[start:start + request_size] for start in range(0, len(texts), request_size)]
    output, durations = [None] * len(batches), []
    remaining = iter(enumerate(batches))
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        pending = {}
        def fill():
            while len(pending) < concurrency:
                item = next(remaining, None)
                if item is None:
                    break
                number, batch = item
                pending[pool.submit(post, base, batch, lang)] = number
        fill()
        while pending:
            completed, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in completed:
                number = pending.pop(future)
                output[number], duration = future.result()
                durations.append(duration)
            fill()
    return [row for batch in output for row in batch], sorted(durations), len(batches)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", nargs="?", default="http://127.0.0.1:5051")
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("--expected-output", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--service-id", help="require this exact live service identity")
    parser.add_argument("--lang", default="he")
    parser.add_argument("--concurrency", default="1,2,4,8")
    parser.add_argument("--request-size", type=int, default=100)
    parser.add_argument("--soak-seconds", type=float, default=0)
    args = parser.parse_args(argv)
    concurrencies = [int(value) for value in args.concurrency.split(",")]
    if not concurrencies or any(value < 1 or value > 32 for value in concurrencies) or args.request_size < 1 or args.soak_seconds < 0:
        parser.error("invalid concurrency, request size or soak duration")
    texts, expected, digest = load_corpus(args.corpus)
    if args.expected_output:
        golden = load_json_strict(args.expected_output)
        if golden.get("corpus_sha256") != digest or not isinstance(golden.get("results"), list):
            raise RuntimeError("golden output is not bound to this exact corpus")
        expected = golden["results"]
    if expected is not None:
        if len(expected) != len(texts):
            raise RuntimeError("golden output has a different row count")
        for index, (text, result) in enumerate(zip(texts, expected)):
            validate_ner_result(result, text, f"golden.results[{index}]")
    base = args.base.rstrip("/")
    ready = get_json(base, "/otzaria-ready")
    if ready.get("ready") is not True or ready.get("inference_thread_alive") is not True:
        raise RuntimeError("model service is not ready")
    service_id = ready.get("service_identity")
    if args.service_id is not None and service_id != args.service_id:
        raise RuntimeError("unexpected live model service identity")
    # Warmup is explicit and excluded from each timed window.
    post(base, texts[:args.request_size], args.lang)
    started_all, cases = time.monotonic(), []
    while True:
        for concurrency in concurrencies:
            before = get_json(base, "/otzaria-microbatch-metrics")
            started = time.monotonic()
            output, durations, request_count = replay(base, texts, args.lang, args.request_size, concurrency)
            elapsed = time.monotonic() - started
            after = get_json(base, "/otzaria-microbatch-metrics")
            if expected is None:
                expected = output
            elif output != expected:
                first = next((i for i, (actual, wanted) in enumerate(zip(output, expected)) if actual != wanted), None)
                raise RuntimeError(f"NER output drift at corpus row {first}, concurrency={concurrency}")
            delta = {key: after[key] - before[key] for key in
                     ("batches", "requests", "texts", "model_seconds", "queue_seconds", "failures", "timeouts")}
            if delta["requests"] != request_count or delta["texts"] != len(texts) or delta["failures"] or delta["timeouts"]:
                raise RuntimeError(f"failed/contaminated replay window: {delta!r}")
            current = get_json(base, "/otzaria-ready")
            if current.get("service_identity") != service_id or current.get("ready") is not True:
                raise RuntimeError("model service restarted/changed or became unhealthy during the replay")
            case = {"concurrency": concurrency, "elapsed_seconds": elapsed,
                    "since_start_seconds": time.monotonic() - started_all,
                    "texts_per_second": len(texts) / elapsed,
                    "characters_per_second": sum(map(len, texts)) / elapsed,
                    "request_p50_seconds": durations[(len(durations) - 1) // 2],
                    "request_p95_seconds": durations[int((len(durations) - 1) * .95)],
                    "request_p99_seconds": durations[int((len(durations) - 1) * .99)], "delta": delta,
                    "inference": after.get("inference", {})}
            cases.append(case)
            print(json.dumps({"window": case}, sort_keys=True), flush=True)
        if time.monotonic() - started_all >= args.soak_seconds:
            break
    result = {"schema_version": 1, "corpus_sha256": digest, "service_identity": service_id,
              "model_backends": ready.get("model_backends"), "results": expected}
    summary = {key: value for key, value in result.items() if key != "results"}
    summary.update(cases=cases, elapsed_seconds=time.monotonic() - started_all,
                   reference="external-golden" if args.expected_output else "corpus-golden" if args.corpus and load_corpus(args.corpus)[1] is not None else "first-replay")
    if args.output:
        write_json_atomic(args.output, result)
    if args.summary:
        write_json_atomic(args.summary, summary)
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    main()
