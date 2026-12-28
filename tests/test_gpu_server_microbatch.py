import gc
import importlib.util
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
import weakref


def _module():
    path = Path(__file__).parents[1] / "ci" / "gpu_server_microbatch.py"
    spec = importlib.util.spec_from_file_location("gpu_server_microbatch", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _batcher(module, runner, *, maximum=150, wait_ms=8, timeout=2, lanes=1):
    values = {
        "LINKER_NER_LANES": str(lanes),
        "LINKER_NER_MICROBATCH_TEXTS": str(maximum),
        "LINKER_NER_MICROBATCH_WAIT_MS": str(wait_ms),
        "LINKER_NER_REQUEST_TIMEOUT_SECONDS": str(timeout),
    }
    with patch.dict(os.environ, values):
        return module.OrderedMicroBatcher(runner)


class OrderedMicroBatcherTest(unittest.TestCase):
    def test_character_budget_routes_concurrent_partial_tickets_exactly(self):
        module = _module()
        calls = []
        def runner(texts, *_):
            calls.append(list(texts))
            return {"results": [{"text": text} for text in texts]}
        with patch.dict(os.environ, {"LINKER_NER_MICROBATCH_CHARS": "5"}):
            batcher = _batcher(module, runner, maximum=10, wait_ms=30)
        requests = [["אב", "גד", "הוז"], ["ח", "ט", "י", "כ" * 9, ""]]
        results = {}
        gate = threading.Barrier(2)
        def send(index):
            gate.wait(timeout=1)
            results[index] = batcher.submit(requests[index], "he", False)
        threads = [threading.Thread(target=send, args=(index,)) for index in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
        for index, inputs in enumerate(requests):
            self.assertEqual(results[index], {"results": [{"text": text} for text in inputs]})
        self.assertTrue(all(sum(map(len, batch)) <= 5 or len(batch) == 1 for batch in calls))
        self.assertEqual(sum(map(len, calls)), sum(map(len, requests)))

    def test_readiness_checks_identity_and_stalled_inference(self):
        module = _module()
        entered, release = threading.Event(), threading.Event()
        def runner(texts, *_):
            entered.set()
            release.wait(timeout=1)
            return {"results": [{"text": text} for text in texts]}
        batcher = _batcher(module, runner, maximum=1, wait_ms=0)
        with patch.dict(os.environ, {"LINKER_NER_SERVICE_ID": "test-engine"}):
            self.assertEqual(batcher.readiness()["service_identity"], "test-engine")
            thread = threading.Thread(target=batcher.submit, args=(["אב"], "he", False))
            thread.start()
            self.assertTrue(entered.wait(timeout=1))
            with batcher._metrics_lock:
                batcher._active_since[0] -= batcher._request_timeout_seconds + 1
            self.assertFalse(batcher.readiness()["ready"])
            release.set()
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
            self.assertTrue(batcher.readiness()["ready"])

    def test_concurrent_requests_share_one_ordered_model_without_reordering(self):
        module = _module()
        calls = []

        def runner(texts, lang, with_span_text):
            calls.append((list(texts), lang, with_span_text))
            return {"results": [{"text": text} for text in texts]}

        batcher = _batcher(module, runner, maximum=4, wait_ms=100)
        outputs = {}
        gate = threading.Barrier(2)

        def submit(name, texts):
            gate.wait(timeout=1)
            outputs[name] = batcher.submit(texts, "he", False)

        first = threading.Thread(target=submit, args=("first", ["a", "b", "c"]))
        second = threading.Thread(target=submit, args=("second", ["d", "e", "f"]))
        first.start()
        second.start()
        first.join(timeout=2)
        second.join(timeout=2)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(outputs["first"], {"results": [{"text": x} for x in "abc"]})
        self.assertEqual(outputs["second"], {"results": [{"text": x} for x in "def"]})
        self.assertEqual(sorted(len(call[0]) for call in calls), [2, 4])
        self.assertTrue(all(call[1:] == ("he", False) for call in calls))

    def test_full_queued_batch_skips_coalescing_delay(self):
        module = _module()
        first_entered = threading.Event()
        release_first = threading.Event()
        full_batch_entered = threading.Event()
        calls = []

        def runner(texts, *_):
            calls.append(list(texts))
            if texts == ["block-1", "block-2", "block-3", "block-4"]:
                first_entered.set()
                release_first.wait(timeout=1)
            else:
                full_batch_entered.set()
            return {"results": [{"text": text} for text in texts]}

        batcher = _batcher(module, runner, maximum=4, wait_ms=500)
        threads = [
            threading.Thread(
                target=batcher.submit,
                args=(["block-1", "block-2", "block-3", "block-4"], "he", False),
            )
        ]
        threads[0].start()
        self.assertTrue(first_entered.wait(timeout=1))
        for texts in (["a", "b"], ["c", "d"]):
            thread = threading.Thread(target=batcher.submit, args=(texts, "he", False))
            thread.start()
            threads.append(thread)
        time.sleep(0.03)
        started = time.monotonic()
        release_first.set()
        self.assertTrue(full_batch_entered.wait(timeout=0.2))
        self.assertLess(time.monotonic() - started, 0.2)
        for thread in threads:
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
        self.assertEqual(calls[1], ["a", "b", "c", "d"])

    def test_failed_partial_ticket_is_not_requeued(self):
        module = _module()
        calls = []

        def runner(texts, *_):
            calls.append(list(texts))
            if len(calls) == 2:
                raise ValueError("model failed")
            return {"results": [{"text": text} for text in texts]}

        batcher = _batcher(module, runner, maximum=4, wait_ms=0)
        with self.assertRaisesRegex(ValueError, "model failed"):
            batcher.submit(list("abcdef"), "he", False)
        time.sleep(0.05)
        self.assertEqual(calls, [list("abcd"), list("ef")])
        self.assertEqual(batcher.metrics()["failures"], 1)

    def test_timed_out_queued_ticket_is_removed(self):
        module = _module()
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def runner(texts, *_):
            calls.append(list(texts))
            entered.set()
            release.wait(timeout=1)
            return {"results": [{"text": text} for text in texts]}

        batcher = _batcher(module, runner, maximum=1, wait_ms=0, timeout=1)
        first = threading.Thread(target=batcher.submit, args=(["first"], "he", False))
        first.start()
        self.assertTrue(entered.wait(timeout=1))
        batcher._request_timeout_seconds = 0.05
        with self.assertRaisesRegex(TimeoutError, "exceeded"):
            batcher.submit(["second"], "he", False)
        release.set()
        first.join(timeout=2)
        self.assertFalse(first.is_alive())
        time.sleep(0.05)
        self.assertEqual(calls, [["first"]])
        self.assertEqual(batcher.metrics()["timeouts"], 1)

    def test_model_is_never_called_concurrently(self):
        module = _module()
        active = 0
        maximum_active = 0
        lock = threading.Lock()

        def runner(texts, *_):
            nonlocal active, maximum_active
            with lock:
                active += 1
                maximum_active = max(maximum_active, active)
            time.sleep(0.01)
            with lock:
                active -= 1
            return {"results": [{"text": text} for text in texts]}

        batcher = _batcher(module, runner, maximum=3, wait_ms=20)
        threads = [
            threading.Thread(target=batcher.submit, args=([str(number)], "he", False))
            for number in range(12)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
        self.assertEqual(maximum_active, 1)

    def test_incompatible_requests_do_not_share_a_model_call(self):
        module = _module()
        calls = []

        def runner(texts, lang, with_span_text):
            calls.append((list(texts), lang, with_span_text))
            return {"results": [{"text": text} for text in texts]}

        batcher = _batcher(module, runner)
        self.assertEqual(batcher.submit(["a"], "he", False), {"results": [{"text": "a"}]})
        self.assertEqual(batcher.submit(["b"], "en", False), {"results": [{"text": "b"}]})
        self.assertEqual(calls, [(["a"], "he", False), (["b"], "en", False)])

    def test_empty_request_matches_upstream_shape(self):
        module = _module()
        batcher = _batcher(module, lambda *_: self.fail("runner called"))
        self.assertEqual(batcher.submit([], "he", False), {"results": []})


def _echo(texts, *_):
    return {"results": [{"text": text} for text in texts]}


class InferenceLanesTest(unittest.TestCase):
    def send(self, batcher, requests):
        """Submit every request at once; return answers (or errors) in order."""
        answers = [None] * len(requests)
        gate = threading.Barrier(len(requests))
        def one(index):
            gate.wait(timeout=5)
            try:
                answers[index] = batcher.submit(requests[index], "he", False)
            except BaseException as error:
                answers[index] = error
        threads = [threading.Thread(target=one, args=(index,)) for index in range(len(requests))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        return answers

    def test_lanes_overlap_and_each_call_is_exactly_one_request(self):
        module = _module()
        lock, calls, state = threading.Lock(), [], {"active": 0, "most": 0}
        def runner(texts, *_):
            with lock:
                calls.append(list(texts))
                state["active"] += 1
                state["most"] = max(state["most"], state["active"])
            time.sleep(0.02)
            with lock:
                state["active"] -= 1
            return _echo(texts)
        batcher = _batcher(module, runner, maximum=4, lanes=2)
        # Smaller, equal and larger than the coalescing size: none is merged or split.
        requests = [[f"{number}-{line}" for line in range(1 + number % 7)] for number in range(20)]
        self.assertEqual(self.send(batcher, requests), [_echo(request) for request in requests])
        self.assertEqual(sorted(calls), sorted(requests))
        self.assertEqual(state["most"], 2)
        metrics = batcher.metrics()
        self.assertEqual((metrics["lanes"], metrics["batches"], metrics["failures"]), (2, 20, 0))
        self.assertTrue(batcher.readiness()["ready"])
        self.assertIsNone(batcher.readiness()["active_seconds"])

    def test_out_of_memory_is_repeated_alone(self):
        module = _module()
        lock, state = threading.Lock(), {"active": 0, "crowded": 0}
        def runner(texts, *_):
            with lock:
                state["active"] += 1
            try:
                time.sleep(0.01)
                with lock:
                    if texts[0].startswith("big") and state["active"] > 1:
                        state["crowded"] += 1
                        raise MemoryError("device pool limit")
                    if state["active"] > 1 and state.get("alone"):
                        raise AssertionError("another lane ran beside an exclusive retry")
                time.sleep(0.01)
                return _echo(texts)
            finally:
                with lock:
                    state["active"] -= 1
        batcher = _batcher(module, runner, lanes=3, timeout=10)
        requests = [[f"{'big' if number % 3 == 0 else 'small'}-{number}"] for number in range(18)]
        self.assertEqual(self.send(batcher, requests), [_echo(request) for request in requests])
        metrics = batcher.metrics()
        self.assertEqual(metrics["memory_retries"], state["crowded"])
        self.assertGreater(state["crowded"], 0)
        self.assertEqual(metrics["failures"], 0)

    def test_retry_starts_after_the_failed_call_released_its_memory(self):
        module = _module()
        class Array:
            pass
        held, seen = [], []
        def raise_error(error):  # spacy.util.raise_error: a cycle through its own frame
            raise error
        def runner(texts, *_):
            if held:
                seen.append(held[0]())
                return _echo(texts)
            array = Array()
            held.append(weakref.ref(array))
            try:
                raise MemoryError("device pool limit")
            except MemoryError as error:
                raise_error(error)
        gc.disable()
        self.addCleanup(gc.enable)
        batcher = _batcher(module, runner, lanes=2)
        self.assertEqual(batcher.submit(["a"], "he", False), _echo(["a"]))
        self.assertEqual(seen, [None])

    def test_retry_waits_for_the_other_lanes_and_holds_them_back(self):
        module = _module()
        gate = module._LaneGate()
        events, inside, leave = [], threading.Event(), threading.Event()
        def lane():
            with gate.together():
                inside.set()
                leave.wait(timeout=2)
                events.append("lane done")
        def retry():
            with gate.alone():
                events.append("alone")
                time.sleep(0.05)
                events.append("alone done")
        def late():
            with gate.together():
                events.append("late lane")
        first, second, third = (threading.Thread(target=target) for target in (lane, retry, late))
        first.start()
        self.assertTrue(inside.wait(timeout=2))
        second.start()
        deadline = time.monotonic() + 2
        while not gate._alone and time.monotonic() < deadline:
            time.sleep(0.001)
        third.start()
        time.sleep(0.03)
        self.assertEqual(events, [])
        leave.set()
        for thread in (first, second, third):
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
        self.assertEqual(events, ["lane done", "alone", "alone done", "late lane"])

    def test_memory_failure_alone_and_other_errors_reach_only_their_request(self):
        module = _module()
        def runner(texts, *_):
            if texts == ["huge"]:
                raise MemoryError("does not fit at all")
            if texts == ["bad"]:
                raise ValueError("model failed")
            return _echo(texts)
        batcher = _batcher(module, runner, lanes=2)
        answers = self.send(batcher, [["huge"], ["bad"], ["a"], ["b"]])
        self.assertIsInstance(answers[0], MemoryError)
        self.assertIsInstance(answers[1], ValueError)
        self.assertEqual(answers[2:], [_echo(["a"]), _echo(["b"])])
        self.assertEqual(batcher.submit(["later"], "he", False), _echo(["later"]))
        self.assertEqual(batcher.metrics()["failures"], 2)
        self.assertEqual(batcher.metrics()["memory_retries"], 1)

    def test_one_stalled_lane_makes_the_service_not_ready(self):
        module = _module()
        entered, release = threading.Event(), threading.Event()
        def runner(texts, *_):
            if texts == ["stuck"]:
                entered.set()
                release.wait(timeout=5)
            return _echo(texts)
        batcher = _batcher(module, runner, lanes=2)
        thread = threading.Thread(target=batcher.submit, args=(["stuck"], "he", False))
        thread.start()
        self.assertTrue(entered.wait(timeout=2))
        self.assertEqual(batcher.submit(["ok"], "he", False), _echo(["ok"]))
        self.assertTrue(batcher.readiness()["ready"])
        with batcher._metrics_lock:
            lane, = batcher._active_since
            batcher._active_since[lane] -= batcher._request_timeout_seconds + 1
        self.assertFalse(batcher.readiness()["ready"])
        release.set()
        thread.join(timeout=2)

    def test_single_lane_never_takes_the_retry_path(self):
        module = _module()
        calls = []
        def runner(texts, *_):
            calls.append(texts)
            raise MemoryError("full")
        batcher = _batcher(module, runner)
        with self.assertRaises(MemoryError):
            batcher.submit(["a"], "he", False)
        self.assertEqual(len(calls), 1)

    def test_unsupported_combinations_are_refused(self):
        module = _module()
        with self.assertRaises(ValueError):
            _batcher(module, _echo, lanes=0)
        with patch.dict(os.environ, {"LINKER_NER_MICROBATCH_CHARS": "100"}), self.assertRaises(ValueError):
            _batcher(module, _echo, lanes=2)


if __name__ == "__main__":
    unittest.main()
