#!/usr/bin/env python3
"""Paired, pinned-input relink benchmark and worker curve (plans by default).

Commands run as argv without a shell. The runner never changes production worker
defaults, clears shared caches, starts cloud machines, or runs an unrequested soak.
Every output is validated and compared before a timing ratio can be accepted.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
from pathlib import Path
import re
import resource
import signal
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ci.perf_contract import canonical_json, finite_number, read_json, relative_file, require_keys, sha256_file, write_json_atomic
from scripts.compare_linker_outputs import KINDS, compare_paths, load_corpus

PROFILES = ("cpu-fixed-ner", "gpu-raw", "end-to-end")
DEFAULT_WORKERS = {"local": [12], "oracle": [2], "server": [3], "development": [1]}
WORKER_CURVES = {"local": [1, 4, 8, 12], "oracle": [1, 2], "server": [1, 2, 3], "development": [1, 2]}
DIGEST_FIELDS = ("snapshot_sha256", "model_sha256", "tokenizer_sha256",
                 "normalizer_sha256", "resolver_dump_sha256")


def resource_profile(name, path=None):
    path = Path(path) if path else ROOT / "ci/relink_profiles.json"
    if path.exists():
        value = read_json(path)
        if value.get("schema_version") != 1 or not isinstance(value.get("profiles"), dict) or name not in value["profiles"]:
            raise ValueError("invalid resource profile catalog")
        profile = value["profiles"][name]
        workers = profile.get("workers")
        curve = profile.get("benchmark_workers")
        if type(workers) is not int or workers < 1 or type(curve) is not list or not curve or any(type(n) is not int or n < 1 for n in curve):
            raise ValueError("invalid resource profile worker counts")
        return {"path": str(path), "sha256": sha256_file(path), "config": profile}
    return {"path": None, "sha256": None,
            "config": {"workers": DEFAULT_WORKERS[name][0], "benchmark_workers": WORKER_CURVES[name],
                       "qualification": "catalog unavailable; benchmark defaults only"}}


def validate_manifest(value, root):
    require_keys(value, {"schema_version", "profile", "dataset_class", "cache_mode", "hardware_profile",
                        "identities", "files", "corpus", "output", "baseline", "candidate"},
                 {"workers", "repetitions", "timeout_seconds", "max_wall_ratio", "max_rss_bytes", "faults"}, where="benchmark manifest")
    if type(value["schema_version"]) is not int or value["schema_version"] != 1:
        raise ValueError("unsupported benchmark schema_version")
    if value["profile"] not in PROFILES or value["dataset_class"] not in {"fixture", "production"}:
        raise ValueError("invalid benchmark profile/dataset_class")
    if value["cache_mode"] not in {"process-cold", "warm", "explicit-reset"}:
        raise ValueError("cache_mode must describe an explicit reproducible protocol")
    if value["hardware_profile"] not in DEFAULT_WORKERS:
        raise ValueError("hardware_profile must be local, oracle, server or development")
    require_keys(value["identities"], set(DIGEST_FIELDS) | {"baseline_revision", "candidate_revision"}, where="identities")
    for name in DIGEST_FIELDS:
        digest = value["identities"][name]
        if type(digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"identities.{name} requires an immutable SHA-256")
    for name in ("baseline_revision", "candidate_revision"):
        if type(value["identities"][name]) is not str or not re.fullmatch(r"[0-9a-f]{40,64}", value["identities"][name]):
            raise ValueError(f"identities.{name} requires immutable code identity")
    if type(value["files"]) is not list or not value["files"]:
        raise ValueError("pinned files must be non-empty")
    seen = set()
    roles = set()
    for item in value["files"]:
        require_keys(item, {"path", "sha256", "role"}, where="pinned file")
        if type(item["path"]) is not str:
            raise ValueError("pinned file path must be a string")
        if item["path"] in seen:
            raise ValueError("duplicate pinned file path")
        seen.add(item["path"])
        roles.add(item["role"])
        if type(item["role"]) is not str or not item["role"]:
            raise ValueError("pinned file role is required")
        path = relative_file(root, item["path"])
        if type(item["sha256"]) is not str or sha256_file(path) != item["sha256"]:
            raise ValueError(f"pinned file digest mismatch: {item['path']}")
    if value["corpus"] not in seen or not {"baseline-code", "candidate-code"} <= roles:
        raise ValueError("corpus and both executed code identities must be pinned files")
    if value["profile"] == "cpu-fixed-ner" and "recorded-ner" not in roles:
        raise ValueError("CPU profile requires pinned recorded-ner input")
    require_keys(value["output"], {"kind", "path"}, {"allow_empty"}, where="output")
    output_path = value["output"]["path"]
    if (value["output"]["kind"] not in KINDS or type(output_path) is not str or not output_path
            or Path(output_path).is_absolute() or ".." in Path(output_path).parts):
        raise ValueError("output path must be relative to each isolated run directory")
    if "allow_empty" in value["output"] and type(value["output"]["allow_empty"]) is not bool:
        raise ValueError("allow_empty must be boolean")
    if value["profile"] == "gpu-raw" and value["output"]["kind"] not in {"raw-ner", "ner-batches"}:
        raise ValueError("GPU profile must compare raw NER")
    if value["profile"] != "gpu-raw" and value["output"]["kind"] != "artifacts":
        raise ValueError("CPU/end-to-end profiles must compare canonical artifacts")
    for label in ("baseline", "candidate"):
        command = value[label]
        require_keys(command, {"argv"}, {"cwd", "env"}, where=label)
        _argv(command["argv"])
        if not any("{output_dir}" in arg for arg in command["argv"]):
            raise ValueError(f"{label} command must use its isolated {{output_dir}}")
        if "cwd" in command and (type(command["cwd"]) is not str or not (Path(root) / command["cwd"]).is_dir()):
            raise ValueError(f"{label}.cwd does not exist")
        if type(command.get("env", {})) is not dict or any(type(k) is not str or type(v) is not str
                for k, v in command.get("env", {}).items()):
            raise ValueError(f"{label}.env must be string mappings")
    for name in ("workers",):
        values = value.get(name, DEFAULT_WORKERS[value["hardware_profile"]])
        if type(values) is not list or not values or any(type(n) is not int or n < 1 or n > 256 for n in values) or len(set(values)) != len(values):
            raise ValueError("workers must be distinct integers in 1..256")
    repetitions = value.get("repetitions", 3)
    if type(repetitions) is not int or not 1 <= repetitions <= 100:
        raise ValueError("repetitions must be in 1..100")
    if value["dataset_class"] == "production" and repetitions < 3:
        raise ValueError("production measurements require at least three paired repetitions")
    for name, default in (("timeout_seconds", 3600), ("max_wall_ratio", 1.1)):
        if not finite_number(value.get(name, default)) or value.get(name, default) <= 0:
            raise ValueError(f"{name} must be positive")
    if "max_rss_bytes" in value and (type(value["max_rss_bytes"]) is not int or value["max_rss_bytes"] <= 0):
        raise ValueError("max_rss_bytes must be a positive integer")
    faults = value.get("faults", [])
    if type(faults) is not list:
        raise ValueError("faults must be an array")
    for fault in faults:
        require_keys(fault, {"name", "kind", "resume_argv"}, {"after_seconds", "address_space_bytes"}, where="fault")
        if not isinstance(fault["name"], str) or not re.fullmatch(r"[a-z0-9_-]+", fault["name"]):
            raise ValueError("fault name must be a safe component")
        if fault["kind"] not in {"kill-process-group", "address-space-limit"}:
            raise ValueError("unsupported bounded fault kind")
        _argv(fault["resume_argv"])
        field = "after_seconds" if fault["kind"] == "kill-process-group" else "address_space_bytes"
        if not finite_number(fault.get(field)) or fault[field] <= 0:
            raise ValueError(f"fault requires positive {field}")
    return value


def _argv(value):
    if type(value) is not list or not value or any(type(arg) is not str or "\0" in arg for arg in value):
        raise ValueError("command must be a non-empty argv array of strings")
    return value


def expand(arguments, values):
    # Literal replacement, not format(): commands may contain ordinary JSON braces.
    result = []
    for argument in arguments:
        for key, value in values.items():
            argument = argument.replace("{" + key + "}", str(value))
        result.append(argument)
    return result


def command_environment(config, values, workers):
    env = dict(os.environ)
    env.update({key: expand([value], values)[0] for key, value in config.get("env", {}).items()})
    # Match the production deterministic seed; an explicit pinned experiment may
    # select another seed, but inherited interactive-shell state must not choose it.
    env["PYTHONHASHSEED"] = config.get("env", {}).get("PYTHONHASHSEED", "26")
    if not env["PYTHONHASHSEED"].isdecimal() or not 0 <= int(env["PYTHONHASHSEED"]) <= 4294967295:
        raise ValueError("benchmark PYTHONHASHSEED must be a fixed uint32")
    env["LINKER_BENCH_WORKERS"] = str(workers)
    return env


def run_command(argv, *, cwd, env, output_dir, timeout, kill_after=None, address_space=None):
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    log = output_dir / f"command-{time.time_ns()}.log"
    result = {"argv": argv, "cwd": str(cwd), "log": str(log), "exit_code": None,
              "wall_seconds": None, "user_cpu_seconds": None, "system_cpu_seconds": None,
              "max_reported_rss_bytes": None, "timed_out": False, "fault_injected": False,
              "orphaned_process_group": False, "status": "failed"}
    if address_space is not None and not sys.platform.startswith("linux"):
        result.update(status="unsupported", error="RLIMIT_AS fault is supported only on Linux")
        return result
    def limit_address_space():
        resource.setrlimit(resource.RLIMIT_AS, (int(address_space), int(address_space)))
    started = time.perf_counter()
    process = None
    try:
        with log.open("wb") as stream:
            process = subprocess.Popen(argv, cwd=cwd, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                       start_new_session=True,
                                       preexec_fn=limit_address_space if address_space is not None else None)
            result["fault_injected"] = address_space is not None
            while True:
                waited, status, usage = os.wait4(process.pid, os.WNOHANG)
                if waited:
                    process.returncode = os.waitstatus_to_exitcode(status)
                    result.update(exit_code=process.returncode, wall_seconds=time.perf_counter() - started,
                                  user_cpu_seconds=usage.ru_utime, system_cpu_seconds=usage.ru_stime,
                                  max_reported_rss_bytes=int(usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)))
                    break
                elapsed = time.perf_counter() - started
                if elapsed > timeout or (kill_after is not None and elapsed >= kill_after and not result["fault_injected"]):
                    result["timed_out"] = elapsed > timeout
                    result["fault_injected"] = result["fault_injected"] or not result["timed_out"]
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                time.sleep(.02)
            # Commands must own and reap their work, not leave a detached service
            # whose cost is missing from the paired timing. The GPU service itself
            # is an explicitly pre-existing fixture of gpu-raw experiments.
            try:
                os.killpg(process.pid, 0)
            except ProcessLookupError:
                pass
            else:
                result["orphaned_process_group"] = True
                os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError) as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["wall_seconds"] = time.perf_counter() - started
    finally:
        if process is not None and process.returncode is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
    if result["exit_code"] == 0 and not result["timed_out"] and not result["orphaned_process_group"]:
        result["status"] = "passed"
    return result


def benchmark(manifest_path, output_dir, *, execute=False, allow_production=False,
              worker_curve=False, run_faults=False, soak_seconds=0, profiles_path=None):
    manifest_path = Path(manifest_path).resolve()
    root = manifest_path.parent
    manifest = validate_manifest(read_json(manifest_path), root)
    corpus = load_corpus(root / manifest["corpus"])
    profile = resource_profile(manifest["hardware_profile"], profiles_path)
    workers = profile["config"]["benchmark_workers"] if worker_curve else manifest.get("workers", [profile["config"]["workers"]])
    report = {"schema_version": 1, "status": "not_run", "profile": manifest["profile"],
              "dataset_class": manifest["dataset_class"], "manifest_sha256": sha256_file(manifest_path),
              "identities": manifest["identities"], "cache_mode": manifest["cache_mode"],
              "hardware_profile": manifest["hardware_profile"], "workers": workers,
              "observed_host": {"platform": platform.platform(), "machine": platform.machine(),
                                "python": platform.python_version(), "logical_cpu_count": os.cpu_count()},
              "resource_profile": profile,
              "corpus_sha256": corpus["sha256"], "corpus_lines": len(corpus["texts"]),
              "repetitions": manifest.get("repetitions", 3), "runs": [], "comparisons": [], "curves": [],
              "faults": [], "gates": {"executed": False, "all_commands_succeeded": None,
                "canonical_equality": None, "baseline_deterministic": None,
                "input_files_unchanged": None, "wall_regression": None, "memory_limit": None,
                "fault_recovery": "not_run", "soak": "not_run", "full_production_relink": "not_run"},
              "resource_basis": {"cpu": "wait4 child + descendants it reaped; excludes pre-existing GPU/DB services",
                "rss": "wait4 maximum reported RSS; not simultaneous total process-tree PSS",
                "cache": "declared protocol; runner never clears OS or shared caches",
                "worker_curve": "explicit benchmark only; production configuration unchanged"}}
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    report_path = output_dir / "benchmark_report.json"
    if not execute:
        write_json_atomic(report_path, report)
        return report
    if manifest["dataset_class"] == "production" and not allow_production:
        raise ValueError("production benchmark needs --execute --allow-production; the saved manifest is the reviewable plan")
    if run_faults and not manifest.get("faults"):
        raise ValueError("--run-faults requires concrete fault/resume commands in the pinned manifest")
    if soak_seconds and not all(any("{soak_seconds}" in a for a in manifest[label]["argv"]) for label in ("baseline", "candidate")):
        raise ValueError("soak requires both commands to consume {soak_seconds}")
    report["status"] = "running"
    report["gates"]["executed"] = True
    write_json_atomic(report_path, report)
    baseline_digest = None
    first_baseline = None
    deterministic = True
    timeout = manifest.get("timeout_seconds", 3600)
    for count in workers:
        for repeat in range(report["repetitions"]):
            run_pair = {}
            # Alternate paired order to expose, not systematically favour, warm OS
            # caches. Warm model/resolver protocols belong to the pinned commands.
            order = ("baseline", "candidate") if repeat % 2 == 0 else ("candidate", "baseline")
            for label in order:
                directory = output_dir / f"workers-{count}" / f"repeat-{repeat + 1}" / label
                if directory.exists():
                    raise ValueError(f"refusing to certify stale output directory: {directory}")
                config = manifest[label]
                values = {"output_dir": directory, "workers": count, "repeat": repeat + 1,
                          "manifest_dir": root, "corpus": root / manifest["corpus"], "soak_seconds": soak_seconds}
                env = command_environment(config, values, count)
                run = run_command(expand(config["argv"], values), cwd=(root / config.get("cwd", ".")).resolve(),
                                  env=env, output_dir=directory, timeout=timeout)
                run.update(label=label, workers=count, repeat=repeat + 1, output_dir=str(directory),
                           corpus_lines_per_second=len(corpus["texts"]) / run["wall_seconds"] if run["wall_seconds"] else None)
                report["runs"].append(run)
                run_pair[label] = run
                write_json_atomic(report_path, report)
            before = Path(run_pair["baseline"]["output_dir"]) / manifest["output"]["path"]
            after = Path(run_pair["candidate"]["output_dir"]) / manifest["output"]["path"]
            comparison = compare_paths(before, after, kind=manifest["output"]["kind"], corpus=corpus,
                                       allow_empty=manifest["output"].get("allow_empty", False))
            comparison.update(workers=count, repeat=repeat + 1)
            report["comparisons"].append(comparison)
            current = comparison["baseline"]["sha256"] if comparison["baseline"] else None
            if baseline_digest is None and current is not None:
                baseline_digest, first_baseline = current, before
            elif current != baseline_digest:
                deterministic = False
            write_json_atomic(report_path, report)
    gates = report["gates"]
    gates["all_commands_succeeded"] = all(run["status"] == "passed" for run in report["runs"])
    gates["canonical_equality"] = all(comparison["equal"] for comparison in report["comparisons"])
    gates["baseline_deterministic"] = deterministic and baseline_digest is not None
    gates["input_files_unchanged"] = all(sha256_file(root / item["path"]) == item["sha256"] for item in manifest["files"])
    gates["memory_limit"] = all(run["max_reported_rss_bytes"] is not None and run["max_reported_rss_bytes"] <= manifest["max_rss_bytes"]
                                for run in report["runs"]) if "max_rss_bytes" in manifest else "not_configured"
    if soak_seconds:
        gates["soak"] = all(run["status"] == "passed" and run["wall_seconds"] >= soak_seconds for run in report["runs"])
    for count in workers:
        paired = [r for r in report["runs"] if r["workers"] == count]
        before = [r["wall_seconds"] for r in paired if r["label"] == "baseline" and r["status"] == "passed"]
        after = [r["wall_seconds"] for r in paired if r["label"] == "candidate" and r["status"] == "passed"]
        valid = all(gates[name] is True for name in ("all_commands_succeeded", "canonical_equality", "baseline_deterministic", "input_files_unchanged"))
        ratio = statistics.median(after) / statistics.median(before) if valid and before and after and statistics.median(before) else None
        report["curves"].append({"workers": count, "baseline_wall_median_seconds": statistics.median(before) if before else None,
                                 "candidate_wall_median_seconds": statistics.median(after) if after else None,
                                 "candidate_to_baseline_wall_ratio": ratio,
                                 "accepted_measurement": valid,
                                 "scope": "fixture harness only" if manifest["dataset_class"] == "fixture" else "this pinned corpus/environment only"})
    gates["wall_regression"] = all(row["candidate_to_baseline_wall_ratio"] is not None and
                                  row["candidate_to_baseline_wall_ratio"] <= manifest.get("max_wall_ratio", 1.1) for row in report["curves"])
    if run_faults and manifest.get("faults") and first_baseline is not None:
        for fault in manifest["faults"]:
            directory = output_dir / "faults" / fault["name"]
            if directory.exists():
                raise ValueError(f"stale fault output: {directory}")
            config = manifest["candidate"]
            values = {"output_dir": directory, "workers": workers[-1], "repeat": 0,
                      "manifest_dir": root, "corpus": root / manifest["corpus"], "soak_seconds": 0}
            env = command_environment(config, values, workers[-1])
            options = {"kill_after": fault.get("after_seconds")} if fault["kind"] == "kill-process-group" else {"address_space": fault.get("address_space_bytes")}
            failed = run_command(expand(config["argv"], values), cwd=root / config.get("cwd", "."), env=env,
                                 output_dir=directory, timeout=timeout, **options)
            recovered = run_command(expand(fault["resume_argv"], values), cwd=root / config.get("cwd", "."), env=env,
                                    output_dir=directory, timeout=timeout) if failed["fault_injected"] and failed["exit_code"] not in (None, 0) else None
            equality = compare_paths(first_baseline, directory / manifest["output"]["path"], kind=manifest["output"]["kind"],
                                     corpus=corpus, allow_empty=manifest["output"].get("allow_empty", False)) if recovered else None
            passed = bool(recovered and recovered["status"] == "passed" and equality["equal"])
            report["faults"].append({"name": fault["name"], "kind": fault["kind"], "injected_run": failed,
                                     "recovery_run": recovered, "comparison": equality, "passed": passed})
            write_json_atomic(report_path, report)
        gates["fault_recovery"] = all(item["passed"] for item in report["faults"])
    gates["input_files_unchanged"] = all(sha256_file(root / item["path"]) == item["sha256"] for item in manifest["files"])
    mandatory = ("all_commands_succeeded", "canonical_equality", "baseline_deterministic", "input_files_unchanged", "wall_regression")
    report["status"] = "passed" if all(gates[name] is True for name in mandatory) and all(gates[name] is not False for name in ("memory_limit", "fault_recovery", "soak")) else "failed"
    write_json_atomic(report_path, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--allow-production", action="store_true")
    parser.add_argument("--worker-curve", action="store_true")
    parser.add_argument("--resource-profiles", type=Path, help="defaults to ci/relink_profiles.json; read-only")
    parser.add_argument("--run-faults", action="store_true")
    parser.add_argument("--soak-seconds", type=float, default=0)
    args = parser.parse_args()
    if not finite_number(args.soak_seconds) or args.soak_seconds < 0:
        parser.error("--soak-seconds must be finite and non-negative")
    try:
        report = benchmark(args.manifest, args.output_dir, execute=args.execute, allow_production=args.allow_production,
                           worker_curve=args.worker_curve, run_faults=args.run_faults, soak_seconds=args.soak_seconds,
                           profiles_path=args.resource_profiles)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(2, f"benchmark refused: {exc}\n")
    print(f"benchmark: {report['status']} ({report['dataset_class']}); {args.output_dir / 'benchmark_report.json'}")
    return 1 if report["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
