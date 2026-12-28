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
sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_identity import NORMALIZER_STEPS, build_stage_identities, raw_ner_content_document
from ner_handoff import write_json_atomic
from model_identity import verify_models


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def function_sha(path, name):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    definitions = [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                   and node.name == name]
    if len(definitions) != 1:
        raise RuntimeError(f"expected exactly one {name} definition in {path}")
    return hashlib.sha256(ast.dump(definitions[0], include_attributes=False).encode()).hexdigest()


def accelerator_identity(require_gpu=False):
    # These pinned models execute through spaCy/Thinc's CuPy backend. A working
    # torch.cuda device does not prove that the actual model backend is usable.
    accelerator = {"backend": "cpu", "machine": platform.machine()}
    try:
        import cupy
        runtime = cupy.cuda.runtime
        if runtime.getDeviceCount() > 0:
            probe = cupy.zeros(1, dtype=cupy.uint8)
            runtime.deviceSynchronize()
            if cupy.asnumpy(probe).tolist() != [0]:
                raise RuntimeError("CuPy device round-trip returned invalid data")
            props = runtime.getDeviceProperties(runtime.getDevice())
            def text(value):
                return value.decode("utf-8", "replace") if isinstance(value, bytes) else value
            accelerator = {
                "backend": "rocm" if runtime.is_hip else "cuda", "execution": "cupy",
                "runtime": runtime.runtimeGetVersion(), "driver": runtime.driverGetVersion(),
                "device": text(props["name"]), "capability": [props["major"], props["minor"]],
                "architecture": text(props.get("gcnArchName")), "total_memory": props["totalGlobalMem"],
            }
            # CUDA build/runtime API versions and the host shared runtime are
            # distinct. HIP builds may not expose the optional latter accessor.
            local_runtime = getattr(cupy.cuda, "get_local_runtime_version", None)
            try:
                accelerator["local_runtime"] = local_runtime() if local_runtime else None
            except Exception:
                accelerator["local_runtime"] = None
    except Exception as error:
        if require_gpu:
            raise RuntimeError("GPU was required but the CuPy model runtime cannot use it") from error
    if require_gpu and accelerator["backend"] == "cpu":
        raise RuntimeError("GPU was required but the CuPy model runtime cannot use it")
    return accelerator


def runtime_identity(require_gpu=False):
    # Freeze *all* distributions, including tokenizer/Unicode and native math
    # dependencies. A new unknown dependency is conservative invalidation.
    packages = sorted((dist.metadata["Name"].lower(), dist.version)
                      for dist in importlib.metadata.distributions() if dist.metadata["Name"])
    return {
        "python": platform.python_version(), "system": platform.system(),
        "machine": platform.machine(), "packages": packages,
        "accelerator": accelerator_identity(require_gpu),
    }


def inference_settings(environ):
    """Bind numerical/model grouping settings, never run IDs or cache locations."""
    exact = {
        "NER_WORKERS", "NER_THREADS", "LINKER_NER_LANES", "CUDA_VISIBLE_DEVICES",
        "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS", "BLIS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
    }
    prefixes = (
        "LINKER_NER_ENTITY_", "LINKER_NER_REF_", "LINKER_NER_MODEL_",
        "LINKER_NER_MICROBATCH_", "CUBLAS_", "CUDNN_", "CUPY_",
        "HIP_", "ROCR_", "ROCM_", "HSA_", "CUDA_", "NVIDIA_", "THINC_",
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
    verified_models = verify_models(args.models_root)
    weights = {name: {key: value[key] for key in ("wheel_sha256", "tree_sha256")}
               for name, value in verified_models.items()}
    runtime = runtime_identity(args.require_gpu)
    ner_sources = [
        "ci/gpu_server_microbatch.py", "ci/gpu_server_microbatch.patch",
        "ci/gpu_inference.py", "src/raw_ner_cache.py", "src/stage_identity.py",
        "ci/write_stage_fingerprints.py", "ci/model_identity.py",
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
    # The strict DAG above still binds the normalizer for everything downstream. Only
    # the raw-output cache, whose keys hold the normalized texts, uses this one.
    document["raw_ner_content"] = raw_ner_content_document(
        document["stages"]["ner"]["inputs"], components["python_runtime"])
    write_json_atomic(args.output, document)
    print(json.dumps(document["fingerprints"], sort_keys=True))


if __name__ == "__main__":
    main()
