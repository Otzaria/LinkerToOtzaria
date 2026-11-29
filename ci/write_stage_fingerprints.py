#!/usr/bin/env python3
"""Write a content-bound stage identity using the actual producer interpreter."""
from __future__ import annotations

import argparse
import ast
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from stage_identity import NORMALIZER_STEPS, build_stage_identities
from ner_handoff import write_json_atomic


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def function_sha(path, name):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    definitions = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and node.name == name]
    if len(definitions) != 1:
        raise RuntimeError(f"expected exactly one {name} definition in {path}")
    return hashlib.sha256(ast.dump(definitions[0], include_attributes=False).encode()).hexdigest()


def runtime_identity(require_gpu=False):
    # Freeze *all* distributions, including tokenizer/Unicode and native math
    # dependencies. A new unknown dependency is conservative invalidation.
    packages = sorted((dist.metadata["Name"].lower(), dist.version)
                      for dist in importlib.metadata.distributions() if dist.metadata["Name"])
    accelerator = {"backend": "cpu", "machine": platform.machine()}
    try:
        import torch
    except ImportError:
        torch = None
    if torch is not None and torch.cuda.is_available():
        device = torch.cuda.current_device()
        props = torch.cuda.get_device_properties(device)
        accelerator = {
            "backend": "rocm" if torch.version.hip else "cuda",
            "runtime": torch.version.hip or torch.version.cuda,
            "device": props.name, "capability": list(torch.cuda.get_device_capability(device)),
            "total_memory": props.total_memory,
        }
    if require_gpu and accelerator["backend"] == "cpu":
        raise RuntimeError("GPU was required but the producer runtime cannot use it")
    return {
        "python": platform.python_version(), "system": platform.system(),
        "machine": platform.machine(), "packages": packages, "accelerator": accelerator,
    }


def inference_settings(environ):
    """Bind numerical/model grouping settings, never run IDs or cache locations."""
    exact = {
        "NER_WORKERS", "NER_THREADS", "CUDA_VISIBLE_DEVICES",
        "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    }
    prefixes = (
        "LINKER_NER_ENTITY_", "LINKER_NER_REF_", "LINKER_NER_MODEL_",
        "LINKER_NER_MICROBATCH_", "CUBLAS_", "CUDNN_", "CUPY_",
        "HIP_", "ROCR_", "NVIDIA_",
    )
    settings = {key: value for key, value in sorted(environ.items())
                if key in exact or key.startswith(prefixes)}
    settings["hash_seed"] = environ.get("PYTHONHASHSEED", "unset")
    return settings


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True, type=Path)
    parser.add_argument("--sefaria-root", required=True, type=Path)
    parser.add_argument("--gpu-root", required=True, type=Path)
    parser.add_argument("--models-root", required=True, type=Path)
    parser.add_argument("--engine-components", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--require-gpu", action="store_true")
    args = parser.parse_args()
    components = {}
    for line in args.engine_components.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.partition("=")
        if not separator or not value or key in components:
            raise RuntimeError("invalid or duplicate engine component")
        components[key] = value
    weights = {}
    for name in ("he_ref_ner", "he_subref_ner"):
        paths = sorted(args.models_root.rglob(f"{name}-*.whl"))
        if len(paths) != 1:
            raise RuntimeError(f"expected exactly one immutable {name} wheel")
        weights[name] = sha(paths[0])
    runtime = runtime_identity(args.require_gpu)
    ner_sources = [
        "ci/gpu_server_microbatch.py", "ci/gpu_server_microbatch.patch",
        "ci/gpu_inference.py", "src/raw_ner_cache.py", "src/stage_identity.py",
        "ci/write_stage_fingerprints.py",
    ]
    resolution_sources = [
        "src/link_books.py", "src/ner_handoff.py", "src/line_baseline.py",
        "src/incremental.py", "src/plan_cache.py", "ci/sefaria_resolver.patch",
    ]
    # Include any maintained resolver helper even when the overlay is split later.
    resolution_sources.extend(str(path.relative_to(args.repo))
                              for path in sorted((args.repo / "src").glob("cpu_*.py")))
    settings = inference_settings(os.environ)
    document = build_stage_identities(
        normalization={
            "upstream": components["sefaria"],
            "source_sha256": sha(args.sefaria_root / "sefaria/helper/normalization.py"),
            "producer_normalizer": function_sha(args.repo / "src/precompute_ner.py", "build_producer_normalizer"),
            "producer_runtime": components["python_runtime"],
            "steps": list(NORMALIZER_STEPS), "runtime": runtime,
        },
        ner={
            "language": "he", "models": weights, "upstream": components["gpu-server"],
            "sources": {name: sha(args.repo / name) for name in ner_sources},
            "runtime": runtime, "settings": settings,
            "input_contract": "ordered-normalized-transport-batch-v1",
        },
        resolution={
            "dump": components["dump"], "upstream": components["sefaria"],
            "sources": {name: sha(args.repo / name) for name in resolution_sources},
            "policy": {"range": "drop", "bavli": False},
        },
        artifact={"source_sha256": sha(args.repo / "src/linker_artifact.py")},
    )
    write_json_atomic(args.output, document)
    print(json.dumps(document["fingerprints"], sort_keys=True))


if __name__ == "__main__":
    main()
