#!/usr/bin/env python3
"""Opt-in whole-book overlap qualification; never publishes a linker baseline.

Runs the real producer/resolver CLIs in fixed groups, with one GPU producer group
and one CPU pool at a time. The production workflow remains sequential. A group
reloads Sefaria, so report total wall time including that cost. Use a small pinned
full-book plan, run sequential first, then overlap with --baseline-output.
"""
from __future__ import annotations

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from linker_artifact import BookKey, book_key_to_relpath, read_artifact
from link_books import BATCH_CHARS, BATCH_LINES, book_lines, claim_id, transport_batches, validate_snapshot_contract
from ner_handoff import NerBundle, canonical_json, load_json_strict, sha256_file, validate_batch, validate_plan, write_json_atomic
from precompute_ner import build_producer_normalizer, _prepare_root, _raw_cache, finalize


class ReadyQueue:
    """Bound completed, immutable handoffs by both count and actual file bytes.

    One producer working directory and one active consumer are outside this queue;
    their resource reservations are explicit. Oversized groups fail before admission.
    """
    def __init__(self, count, max_bytes, cancel):
        if count < 1 or max_bytes < 1:
            raise ValueError("queue limits must be positive")
        self.count, self.max_bytes, self.cancel = count, max_bytes, cancel
        self.items, self.bytes = deque(), 0
        self.high_count = self.high_bytes = 0
        self.wait_seconds = 0.0
        self.closed, self.error = False, None
        self.condition = threading.Condition()

    def put(self, value, size):
        if size > self.max_bytes or size < 0:
            raise RuntimeError("completed group exceeds the ready-queue byte budget")
        started = time.monotonic()
        with self.condition:
            while len(self.items) >= self.count or self.bytes + size > self.max_bytes:
                if self.cancel.is_set():
                    raise RuntimeError("pipeline cancelled while applying backpressure")
                self.condition.wait(.1)
            if self.cancel.is_set():
                raise RuntimeError("pipeline cancelled before queue admission")
            self.wait_seconds += time.monotonic() - started
            self.items.append((value, size))
            self.bytes += size
            self.high_count = max(self.high_count, len(self.items))
            self.high_bytes = max(self.high_bytes, self.bytes)
            self.condition.notify_all()

    def get(self):
        with self.condition:
            while not self.items:
                if self.error:
                    raise self.error
                if self.closed:
                    return None
                if self.cancel.is_set():
                    raise RuntimeError("pipeline cancelled while waiting for a handoff")
                self.condition.wait(.1)
            if self.error:
                raise self.error
            value, size = self.items.popleft()
            self.bytes -= size
            self.condition.notify_all()
            return value

    def close(self, error=None):
        with self.condition:
            self.closed, self.error = True, error
            self.condition.notify_all()


def schedule(groups, produce, consume, *, mode, max_ready_groups, max_ready_bytes, cancel):
    """Callbacks own subprocess cancellation; exceptions prevent the final barrier."""
    started = time.monotonic()
    queue = ReadyQueue(max_ready_groups, max_ready_bytes, cancel)
    completed = []
    if mode == "sequential":
        ready = [produce(group, cancel)[0] for group in groups]
        for group in ready:
            completed.append(consume(group, cancel))
    elif mode == "overlap":
        def producer():
            try:
                for group in groups:
                    if cancel.is_set():
                        return
                    value, size = produce(group, cancel)
                    queue.put(value, size)
                queue.close()
            except BaseException as error:
                cancel.set()
                queue.close(error)
        thread = threading.Thread(target=producer, name="whole-book-producer")
        thread.start()
        try:
            while True:
                group = queue.get()
                if group is None:
                    break
                completed.append(consume(group, cancel))
        finally:
            cancel.set()
            thread.join()
    else:
        raise ValueError("unknown pipeline mode")
    if len(completed) != len(groups):
        raise RuntimeError("final pipeline barrier has missing groups")
    return {"elapsed_seconds": time.monotonic() - started, "completed_groups": completed,
            "ready_queue_high_groups": queue.high_count, "ready_queue_high_bytes": queue.high_bytes,
            "producer_backpressure_seconds": queue.wait_seconds}


@contextmanager
def inherited_lease(path, fd):
    """Require the actual inherited locked descriptor, never a metadata assertion."""
    expected, actual = os.stat(path), os.fstat(fd)
    if (expected.st_dev, expected.st_ino) != (actual.st_dev, actual.st_ino):
        raise RuntimeError("inherited lease descriptor points at a different file")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    # A distinct open description must see contention. No second lease is taken.
    with open(path, "a") as independent:
        try:
            fcntl.flock(independent, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            fcntl.flock(independent, fcntl.LOCK_UN)
            raise RuntimeError("cannot prove exclusive host lease ownership")
    yield fd  # caller retains ownership; do not unlock the parent's descriptor


def _group_exists(pgid):
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False


def _stop_owned_group(process, grace_seconds):
    """Reap the leader and stop its group even when the leader died first.

    A surviving worker may retain the inherited lease after an OOM/SIGKILL of its
    master. Leader exit must never disable escalation for that same owned group.
    """
    if _group_exists(process.pid):
        try:
            os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + grace_seconds
        while _group_exists(process.pid) and time.monotonic() < deadline:
            process.poll()
            time.sleep(.05)
        if _group_exists(process.pid):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    process.wait(timeout=5)


def run_command(command, log_path, cancel, lease_fd, env, *, terminate_grace_seconds=25):
    """Only terminate the exact child/session started by this invocation."""
    started = time.monotonic()
    with open(log_path, "wb") as log:
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True, pass_fds=(lease_fd,), env=env)
        try:
            while process.poll() is None:
                if cancel.wait(.1):
                    raise RuntimeError("pipeline cancelled while a child was active")
            if process.returncode:
                raise RuntimeError(f"pipeline child exited {process.returncode}; see {log_path}")
        finally:
            # Also handles a successful leader that forgot an owned descendant.
            # Never discover processes by name or a reusable metadata PID file.
            _stop_owned_group(process, terminate_grace_seconds)
    return time.monotonic() - started


def freeze_group(produced, frozen, plan, snapshot, normalizer, max_bytes):
    """Copy only verified final files, then check exact snapshot/batch/NER coverage."""
    manifest = load_json_strict(produced / "ner_manifest.json")
    hashes = {(item["source_name"], item["canonical_he_title"]): item["hash"] for item in plan["current_books"]}
    kwargs = dict(request_id=plan["relink_request_id"], snapshot_sha256=plan["snapshot_sha256"],
        engine_fingerprint=plan["engine_fingerprint"], changed_books=plan["changed"],
        expected_book_hashes=hashes, expected_batch_lines=BATCH_LINES, expected_batch_chars=BATCH_CHARS)
    bundle = NerBundle(produced, **kwargs)
    files = {"ner_manifest.json"}
    for descriptor in manifest["books"]:
        files.add(descriptor["manifest_path"])
    for book_manifest in bundle.books.values():
        files.update(item["path"] for item in book_manifest["batches"])
    total = sum((produced / relative).stat().st_size for relative in files)
    if total > max_bytes:
        raise RuntimeError("completed group exceeds the ready-queue byte budget")
    temporary = frozen.with_name(frozen.name + ".tmp")
    temporary.mkdir()
    try:
        for relative in sorted(files):
            source, target = produced / relative, temporary / relative
            if source.is_symlink() or any(parent.is_symlink() for parent in source.parents if parent.is_relative_to(produced)):
                raise RuntimeError("handoff cannot contain symlinks")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            target.chmod(0o444)
        frozen_bundle = NerBundle(temporary, **kwargs)
        with sqlite3.connect(f"file:{snapshot}?mode=ro", uri=True) as con:
            validate_snapshot_contract(con)
            for key, book_manifest in frozen_bundle.books.items():
                book = BookKey(*key)
                lines = book_lines(con, book)
                selected = {i for start, end in book_manifest["ner_ranges"] for i in range(start, end)}
                if selected != {index for index, _, _ in lines}:
                    raise RuntimeError("overlap qualification requires complete whole-book NER plans")
                descriptors = {item["batch_start"]: item for item in book_manifest["batches"]}
                seen, eligible = set(), 0
                for start, batch in transport_batches(lines, selected):
                    if start not in descriptors:
                        raise RuntimeError("completed handoff is missing a snapshot batch")
                    normalized = normalizer._normalize_input([text for _, text, _ in batch])
                    validate_batch(load_json_strict(temporary / descriptors[start]["path"]),
                        expected_book=key, expected_start=start,
                        normalized_lines=list(zip((index for index, _, _ in batch), normalized)))
                    seen.add(start)
                    eligible += len(batch)
                if seen != set(descriptors) or eligible != book_manifest["eligible_line_count"] or len(lines) != book_manifest["line_count"]:
                    raise RuntimeError("completed handoff coverage/count differs from the fixed snapshot")
        os.replace(temporary, frozen)
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    return total


def validate_budget(value, producer_workers, cpu_workers):
    fields = {"cpu_slots", "model_cpu_slots", "memory_bytes", "host_reserve_bytes", "model_bytes",
              "mongo_bytes", "producer_worker_bytes", "resolver_worker_bytes", "resolver_master_bytes"}
    if not isinstance(value, dict) or set(value) != fields or any(type(v) is not int or v < 0 for v in value.values()):
        raise RuntimeError("invalid combined resource-budget document")
    slots = producer_workers + cpu_workers + value["model_cpu_slots"]
    memory = (value["host_reserve_bytes"] + value["model_bytes"] + value["mongo_bytes"]
        + producer_workers * value["producer_worker_bytes"] + cpu_workers * value["resolver_worker_bytes"]
        + value["resolver_master_bytes"])
    if slots > value["cpu_slots"] or memory > value["memory_bytes"]:
        raise RuntimeError("combined GPU/CPU reservations exceed the explicit host budget")
    if value["memory_bytes"] == 0 or value["resolver_worker_bytes"] == 0:
        raise RuntimeError("memory and resolver reservations must be nonzero")
    return {"reserved_cpu_slots": slots, "reserved_memory_bytes": memory, **value}


def artifact_inventory(output, books):
    """Validate all result files, including the absence of unplanned artifacts."""
    planned = {book_key_to_relpath(BookKey(item["source_name"], item["canonical_he_title"])):
               BookKey(item["source_name"], item["canonical_he_title"]) for item in books}
    for path in output.rglob("*"):
        if path.is_symlink():
            raise RuntimeError("result inventory cannot contain symlinks")
        if not path.is_dir() and (not path.is_file() or path.relative_to(output).as_posix() not in planned):
            raise RuntimeError("result inventory contains an unplanned artifact")
    result = {}
    for relative, book in planned.items():
        path = output / relative
        if path.exists():
            for record in read_artifact(str(path)):
                if record.book_key != book:
                    raise RuntimeError("artifact book identity mismatch")
        result[relative] = sha256_file(path) if path.exists() else None
    return result


def verify_input_hashes(paths, identities):
    for key, path in paths.items():
        if sha256_file(path) != identities[key]:
            raise RuntimeError(f"experiment input changed before its final barrier: {key}")


def finish_report(report, path, cancel, handlers, cache, lease_verified):
    """Always restore signals/write the report, preserving a primary exception."""
    cancel.set()
    cleanup_error = None
    try:
        if lease_verified and cache is not None:
            try:
                cache.prune()
            except BaseException as error:
                cleanup_error = error
                report["cache_cleanup_error"] = f"{type(error).__name__}: {error}"
                report["complete"] = False
                report.setdefault("error", report["cache_cleanup_error"])
    finally:
        try:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)
        finally:
            write_json_atomic(path, report)
    return cleanup_error


def main(argv=None):
    experiment_started = time.monotonic()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True, help="new empty experiment directory")
    parser.add_argument("--mode", choices=("sequential", "overlap"), default="sequential")
    parser.add_argument("--baseline-output", type=Path)
    parser.add_argument("--budget-json", type=Path, required=True)
    parser.add_argument("--runtime-manifest", type=Path, required=True, help="pinned model/runtime/dump identities used by both replays")
    parser.add_argument("--lease-path", type=Path, required=True)
    parser.add_argument("--lease-fd", type=int, default=9)
    parser.add_argument("--group-books", type=int, default=16)
    parser.add_argument("--producer-workers", type=int, default=2)
    parser.add_argument("--cpu-workers", type=int, default=1)
    parser.add_argument("--max-ready-groups", type=int, default=1)
    parser.add_argument("--max-ready-bytes", type=int, default=512 * 1024 ** 2)
    parser.add_argument("--ner-url", default="http://127.0.0.1:5051")
    parser.add_argument("--bavli-convention", action="store_true")
    args = parser.parse_args(argv)
    if min(args.group_books, args.producer_workers, args.cpu_workers, args.max_ready_groups, args.max_ready_bytes) < 1 or args.producer_workers > 8:
        parser.error("invalid group/worker/queue bounds")
    args.snapshot, args.output = args.snapshot.resolve(), args.output.resolve()
    input_paths = {"plan_sha256": args.plan, "snapshot_sha256": args.snapshot,
                   "runtime_manifest_sha256": args.runtime_manifest}
    input_identities = {key: sha256_file(path) for key, path in input_paths.items()}
    raw = load_json_strict(args.plan)
    plan = validate_plan(raw, request_id=raw["relink_request_id"], snapshot_sha256=input_identities["snapshot_sha256"], engine_fingerprint=raw["engine_fingerprint"])
    if not plan["changed"] or plan["removed"] or any("context_ranges" in book for book in plan["changed"]):
        raise RuntimeError("qualification requires a nonempty full-book plan without removals/context probes")
    if plan["changed"] != sorted(plan["changed"], key=lambda book: (book["source_name"], book["canonical_he_title"])):
        raise RuntimeError("fixed plan must follow canonical snapshot book order")
    budget = validate_budget(load_json_strict(args.budget_json), args.producer_workers, args.cpu_workers)
    hashes = {(book["source_name"], book["canonical_he_title"]): book["hash"] for book in plan["current_books"]}
    cancel = threading.Event()
    normalizer = build_producer_normalizer()
    env = dict(os.environ)
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        env[name] = "1"
    env["LINKER_HEAVY_BOOK_SLOTS"] = "1"
    env["LINKER_POOL_MEMORY_GOVERNOR"] = "1"
    env["LINKER_WORKER_ADDRESS_SPACE_BYTES"] = str(budget["resolver_worker_bytes"])
    env["LINKER_HEAVY_WORKER_ADDRESS_SPACE_BYTES"] = str(budget["resolver_worker_bytes"])
    args.output.mkdir(parents=True, exist_ok=False)
    groups = []
    for start in range(0, len(plan["changed"]), args.group_books):
        changed = plan["changed"][start:start + args.group_books]
        group = args.output / f"group-{len(groups):05d}"
        group.mkdir()
        subset = {**plan, "changed": changed, "current_books": [{**{k: book[k] for k in ("source_name", "canonical_he_title")}, "hash": hashes[(book["source_name"], book["canonical_he_title"])]} for book in changed]}
        write_json_atomic(group / "plan.json", subset)
        write_json_atomic(group / "only-books.json", [{**book, "hash": hashes[(book["source_name"], book["canonical_he_title"])], "reuse": []} for book in changed])
        groups.append((group, subset))
    timings = {}
    def produce(item, stopped):
        group, subset = item
        producer_args = SimpleNamespace(snapshot=str(args.snapshot), plan=str(group / "plan.json"),
            output=str(group / "produced"), relink_request_id=plan["relink_request_id"],
            engine_fingerprint=plan["engine_fingerprint"], checkpoint_engine_fingerprint=None)
        books = [BookKey(book["source_name"], book["canonical_he_title"]) for book in subset["changed"]]
        ranges = {(book["source_name"], book["canonical_he_title"]): tuple(map(tuple, book["ner_ranges"])) for book in subset["changed"]}
        _prepare_root(producer_args, books, hashes, ranges)
        command = [sys.executable, str(ROOT / "src/precompute_ner.py"), "--snapshot", str(args.snapshot),
            "--plan", str(group / "plan.json"), "--output", str(group / "produced"),
            "--relink-request-id", plan["relink_request_id"], "--engine-fingerprint", plan["engine_fingerprint"],
            "--ner-url", args.ner_url]
        started = time.monotonic()
        # Own every worker directly: no nested driver sessions can outlive a killed
        # producer driver. Model serving still uses exactly one external process.
        with ThreadPoolExecutor(max_workers=args.producer_workers) as pool:
            futures = [pool.submit(run_command, command + ["--worker-label", f"overlap-{number}"],
                group / f"producer-{number}.log", stopped, args.lease_fd, env) for number in range(args.producer_workers)]
            try:
                for future in as_completed(futures):
                    future.result()
            except BaseException:
                stopped.set()
                raise
        finalize(producer_args)
        timings[group.name] = {"producer_seconds": time.monotonic() - started}
        started = time.monotonic()
        size = freeze_group(group / "produced", group / "frozen", subset, args.snapshot, normalizer, args.max_ready_bytes)
        timings[group.name].update(freeze_seconds=time.monotonic() - started, handoff_bytes=size,
            handoff_sha256=sha256_file(group / "frozen/ner_manifest.json"))
        timings[group.name]["raw_cache_workers"] = [load_json_strict(path)
            for path in sorted((group / "produced/cache-metrics").glob("*.json"))]
        shutil.rmtree(group / "produced")
        return item, size
    def consume(item, stopped):
        group, subset = item
        command = [sys.executable, str(ROOT / "src/link_books.py"), "--snapshot", str(args.snapshot),
            "--repo", str(args.output / "result"), "--run-dir", str(group / "cpu-run"),
            "--only-books", str(group / "only-books.json"), "--ner-bundle-dir", str(group / "frozen"),
            "--expected-relink-request-id", plan["relink_request_id"], "--expected-engine-fingerprint", plan["engine_fingerprint"]]
        if args.cpu_workers > 1:
            command += ["--pool-workers", str(args.cpu_workers)]
        if args.bavli_convention:
            command += ["--bavli-convention"]
        timings[group.name]["resolver_seconds"] = run_command(command, group / "resolver.log", stopped, args.lease_fd, env)
        if any((group / "cpu-run/failed").iterdir()):
            raise RuntimeError("resolver returned with failed books")
        for item in subset["changed"]:
            book = BookKey(item["source_name"], item["canonical_he_title"])
            if not (group / "cpu-run/done" / claim_id(book)).is_file():
                raise RuntimeError("resolver final barrier is missing a completed book")
        shutil.rmtree(group / "frozen")
        return group.name
    old_handlers = {}
    def terminate(signum, frame):
        cancel.set()
        raise KeyboardInterrupt(f"pipeline interrupted by signal {signum}")
    for sig in (signal.SIGINT, signal.SIGTERM):
        old_handlers[sig] = signal.signal(sig, terminate)
    report = {"schema_version": 1, "mode": args.mode, **input_identities,
        "budget": budget, "group_books": args.group_books,
        "producer_workers": args.producer_workers, "cpu_workers": args.cpu_workers,
        "bavli_convention": args.bavli_convention,
        "runtime_identity_verification": "external-attestation",
        "cache_protocol": "external-attestation", "raw_cache_enabled": False,
        "timings": timings, "complete": False, "artifact_equal": None}
    cache = None
    lease_verified, primary_failed = False, False
    try:
        with inherited_lease(args.lease_path, args.lease_fd):
            lease_verified = True
            cache = _raw_cache()
            report["raw_cache_enabled"] = cache is not None
            if cache is not None:
                cache.prune()
            report.update(schedule(groups, produce, consume, mode=args.mode, max_ready_groups=args.max_ready_groups,
                max_ready_bytes=args.max_ready_bytes, cancel=cancel))
        artifacts = artifact_inventory(args.output / "result", plan["changed"])
        report["artifacts"] = artifacts
        if args.baseline_output:
            baseline = load_json_strict(args.baseline_output / "report.json")
            if (baseline.get("complete") is not True or baseline.get("mode") != "sequential"
                    or any(baseline.get(key) != report[key] for key in (
                        "plan_sha256", "group_books", "budget", "runtime_manifest_sha256",
                        "producer_workers", "cpu_workers", "bavli_convention",
                        "cache_protocol", "raw_cache_enabled"))):
                raise RuntimeError("baseline is not a completed replay of the exact plan/grouping")
            if artifact_inventory(args.baseline_output / "result", plan["changed"]) != baseline.get("artifacts"):
                raise RuntimeError("baseline artifact bytes changed after its final barrier")
            report["artifact_equal"] = artifacts == baseline.get("artifacts")
            if not report["artifact_equal"]:
                raise RuntimeError("overlap output differs from the sequential baseline")
        verify_input_hashes(input_paths, report)
        report["complete"] = True
    except BaseException as error:
        primary_failed = True
        report["error"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        report["experiment_elapsed_seconds"] = time.monotonic() - experiment_started
        cleanup_error = finish_report(report, args.output / "report.json", cancel, old_handlers, cache, lease_verified)
        if cleanup_error is not None and not primary_failed:
            raise RuntimeError("experiment cache cleanup failed; see report") from cleanup_error


if __name__ == "__main__":
    main()
