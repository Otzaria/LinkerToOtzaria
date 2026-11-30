#!/usr/bin/env python3
"""Compare the pinned upstream helper with candidate inference on real models.

This bounded, single-process replay deliberately makes no GPU throughput claim
when run on CPU. Install the production runtime and supply checksum-verified
model wheels extracted exactly as setup_stack.sh does. Production qualification
also requires ner_shared_model_probe.py against the target ROCm/CUDA service.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.metadata
import importlib
import json
import os
from pathlib import Path
import platform
import sys
import time
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from ci.gpu_inference import InferenceRunner
from ner_handoff import canonical_json, sha256_file, validate_ner_result, write_json_atomic


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpu-server", type=Path, required=True)
    parser.add_argument("--models-dir", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, action="append", required=True)
    parser.add_argument("--limit", type=int, default=64)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--http-probe", action="store_true", help="also exercise patched Flask routes and 1/2/4/8 concurrent requests")
    args = parser.parse_args()
    if not 1 <= args.limit <= 256:
        parser.error("--limit must be between 1 and 256 for a bounded replay")
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ.setdefault(name, "1")
    sys.path.insert(0, str(args.gpu_server / "app"))
    import spacy
    from named_entity_recognizer import SpacyNER
    from app_helper import make_bulk_recognize_entities_output

    texts, provenance = [], []
    for corpus in args.corpus:
        raw = corpus.read_bytes()
        rows = json.loads(gzip.decompress(raw) if corpus.suffix == ".gz" else raw)["cases"]
        provenance.append({"file": corpus.name, "sha256": hashlib.sha256(raw).hexdigest(), "cases": len(rows)})
        texts.extend(row["normalized"] for row in rows)
    texts = texts[:args.limit]
    if not texts:
        raise RuntimeError("replay corpus is empty")
    # Exact repeats exercise dedup and a warm cache; Unicode/no-entity boundaries
    # supplement the real captured corpus without changing its normalized content.
    texts += texts[:min(16, len(texts))]
    texts += ["", " ", "😀 בראשית א א ובראשית א א", "אבגדהוזחט"]
    corpus_bytes = canonical_json({"texts": texts})
    corpus_sha = hashlib.sha256(corpus_bytes).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    corpus_path = args.output.with_suffix(".corpus.json")
    corpus_path.write_bytes(corpus_bytes)
    paths = {
        "named_entity": args.models_dir / "he_ref_ner" / "he_ref_ner-1.0.0",
        "ref_part": args.models_dir / "he_subref_ner" / "he_subref_ner-1.0.0",
    }
    started = time.monotonic()
    models = {kind: {"he": SpacyNER(str(path.resolve()))} for kind, path in paths.items()}
    load_seconds = time.monotonic() - started
    ner, parts = models["named_entity"]["he"], models["ref_part"]["he"]
    make_bulk_recognize_entities_output(texts[:2], ner, parts)  # warmup, untimed
    started = time.monotonic()
    baseline = make_bulk_recognize_entities_output(texts, ner, parts)
    baseline_seconds = time.monotonic() - started
    # NESpan.serialize uses tuples; the HTTP JSON contract carries arrays. Compare
    # the actual wire representation, including cache hits decoded from JSON.
    baseline = json.loads(json.dumps(baseline, ensure_ascii=False))
    for index, (text, result) in enumerate(zip(texts, baseline["results"])):
        validate_ner_result(result, text, f"baseline[{index}]")
    profiles = [
        ("preserved-defaults", {}),
        ("exact-dedup", {"LINKER_NER_REF_PART_DEDUP": "1"}),
        ("byte-cache-cold", {"LINKER_NER_REF_PART_DEDUP": "1", "LINKER_NER_REF_CACHE_BYTES": "1048576"}),
        ("independent-budgets", {"LINKER_NER_ENTITY_BATCH_SIZE": "32", "LINKER_NER_REF_PART_BATCH_SIZE": "64", "LINKER_NER_MODEL_MAX_CHARS": "16000", "LINKER_NER_REF_PART_DEDUP": "1"}),
    ]
    keys = ("LINKER_NER_ENTITY_BATCH_SIZE", "LINKER_NER_REF_PART_BATCH_SIZE", "LINKER_NER_MODEL_MAX_CHARS", "LINKER_NER_REF_PART_DEDUP", "LINKER_NER_REF_CACHE_BYTES")
    clean = {key: value for key, value in os.environ.items() if key not in keys}
    measurements = []
    for name, config in profiles:
        with patch.dict(os.environ, {**clean, **config}, clear=True):
            runner = InferenceRunner(models)
        for replay in range(2 if name == "byte-cache-cold" else 1):
            started = time.monotonic()
            result = runner(texts, "he", False)
            seconds = time.monotonic() - started
            result = json.loads(json.dumps(result, ensure_ascii=False))
            different = [index for index, (old, new) in enumerate(zip(baseline["results"], result["results"])) if old != new]
            equal = len(result["results"]) == len(baseline["results"]) and not different
            measurements.append({"profile": "byte-cache-warm" if replay else name,
                "seconds": seconds, "exact_equal": equal, "different_indices": different,
                "metrics": runner.metrics()})
            print(json.dumps({key: value for key, value in measurements[-1].items() if key != "metrics"}), flush=True)
    model_identity = {kind: {
        "config_sha256": sha256_file(path / "config.cfg"),
        "meta_sha256": sha256_file(path / "meta.json"),
        "ner_model_sha256": sha256_file(path / "ner" / "model"),
        "tokenizer_sha256": sha256_file(path / "tokenizer"),
    } for kind, path in paths.items()}
    identity = {"models": model_identity, "spacy": spacy.__version__, "ne_span": importlib.metadata.version("ne-span")}
    report = {
        "schema_version": 1, "scope": "real spaCy models, single process parity; inspect recorded backend; not a GPU throughput qualification",
        "python": platform.python_version(), "platform": platform.platform(),
        "service_identity": identity, "model_backends": InferenceRunner(models).backends,
        "baseline_helper_sha256": sha256_file(args.gpu_server / "app" / "app_helper.py"),
        "candidate_helper_sha256": sha256_file(ROOT / "ci" / "gpu_inference.py"),
        "source_corpora": provenance, "corpus_sha256": corpus_sha,
        "texts": len(texts), "characters": sum(map(len, texts)), "longest_text": max(map(len, texts)),
        "load_seconds": load_seconds, "baseline_seconds": baseline_seconds, "profiles": measurements,
        "all_exact_equal": all(item["exact_equal"] for item in measurements),
    }
    write_json_atomic(args.output.with_suffix(".baseline.json"), {
        "schema_version": 1, "corpus_sha256": corpus_sha, "service_identity": identity,
        "model_backends": report["model_backends"], "results": baseline["results"],
    })
    if not any(value["gpu_enabled"] for value in report["model_backends"].values()):
        with patch.dict(os.environ, {"LINKER_REQUIRE_GPU": "1"}):
            try:
                SpacyNER(str(paths["named_entity"].resolve()))
            except RuntimeError as error:
                if "GPU required" not in str(error):
                    raise
                report["cpu_fallback_rejected_when_gpu_required"] = True
            else:
                raise RuntimeError("GPU requirement unexpectedly accepted a CPU model")
    if args.http_probe:
        from ci.ner_shared_model_probe import main as probe
        from werkzeug.serving import make_server
        sys.modules["otzaria_microbatch"] = importlib.import_module("ci.gpu_server_microbatch")
        sys.modules["otzaria_inference"] = importlib.import_module("ci.gpu_inference")
        app_module = importlib.import_module("app")
        probe_config = {**clean, "APP_CONFIG": str((args.gpu_server / "app/config.py").resolve()),
            "LINKER_NER_SERVICE_ID": "isolated-real-model-cpu-replay",
            "LINKER_NER_REF_PART_DEDUP": "1", "LINKER_NER_REF_CACHE_BYTES": "1048576",
            "LINKER_NER_MICROBATCH_CHARS": "12000"}
        with patch.dict(os.environ, probe_config, clear=True), patch.object(app_module, "create_models_from_config", return_value=models):
            server = make_server("127.0.0.1", 0, app_module.create_app(), threaded=True)
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                summary_path = args.output.with_suffix(".http.json")
                probe([f"http://127.0.0.1:{server.server_port}", "--corpus", str(corpus_path),
                    "--expected-output", str(args.output.with_suffix(".baseline.json")),
                    "--request-size", "7", "--concurrency", "1,2,4,8", "--summary", str(summary_path),
                    "--service-id", probe_config["LINKER_NER_SERVICE_ID"]])
                report["http_probe_summary"] = summary_path.name
                report["http_probe_exact_equal"] = True
            finally:
                server.shutdown()
                server.server_close()
                thread.join()
    write_json_atomic(args.output, report)
    if not report["all_exact_equal"]:
        raise SystemExit("raw NER parity failed; see report")


if __name__ == "__main__":
    main()
