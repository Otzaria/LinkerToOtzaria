"""One-model, ordered micro-batcher for the pinned gpu-server Flask app.

Gunicorn's normal sync worker processes one HTTP request at a time.  That left the
single GPU-resident spaCy model idle between resolver requests, while adding
Gunicorn workers would duplicate the model and its VRAM.  This module is overlaid
onto the pinned gpu-server at setup time: by default one inference thread owns the model,
and several lightweight HTTP threads enqueue work for it.  Requests are split and
reassembled in original order, so batching is transport-only and does not alter the
per-line result contract.

With ``LINKER_NER_LANES`` above 1, that many inference threads share the same loaded
models: while one waits for the device, another tokenizes, decodes or queues its own
kernels. They also share one CuPy memory pool, which is what a second server process
could not do. A lane runs one whole request at a time, so which lines meet in a model
call is decided by the request alone and never by the timing of other requests.
"""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass, field
import gc
import os
import threading
import time
from typing import Any, Callable


@dataclass
class _Ticket:
    texts: list[str]
    lang: str
    with_span_text: bool
    enqueued_at: float
    offset: int = 0
    remaining: int = field(init=False)
    results: list[dict[str, Any] | None] = field(init=False)
    error: BaseException | None = None
    cancelled: bool = False
    first_batch_started: bool = False
    complete: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self) -> None:
        self.remaining = len(self.texts)
        self.results = [None] * len(self.texts)


class _LaneGate:
    """Lanes run together; a call that ran out of device memory is repeated alone."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._running = 0
        self._alone = False

    @contextmanager
    def together(self):
        with self._condition:
            self._condition.wait_for(lambda: not self._alone)
            self._running += 1
        try:
            yield
        finally:
            with self._condition:
                self._running -= 1
                self._condition.notify_all()

    @contextmanager
    def alone(self):
        with self._condition:
            self._condition.wait_for(lambda: not self._alone)
            self._alone = True
            self._condition.wait_for(lambda: self._running == 0)
        try:
            yield
        finally:
            with self._condition:
                self._alone = False
                self._condition.notify_all()


class OrderedMicroBatcher:
    """Serialize inference through one model while batching compatible requests.

    ``runner`` must return ``{"results": [...]}`` in the same order as its input.
    Only this class calls it. With one lane (the default) spaCy/CuPy never receives
    concurrent model calls even though Gunicorn serves several HTTP waiters; with more,
    ``runner`` must be safe to call from that many threads.
    """

    def __init__(self, runner: Callable[[list[str], str, bool], dict[str, Any]]):
        self._runner = runner
        self._max_texts = max(1, int(os.environ.get("LINKER_NER_MICROBATCH_TEXTS", "150")))
        self._max_chars = int(os.environ.get("LINKER_NER_MICROBATCH_CHARS", "0"))
        if self._max_chars < 0:
            raise ValueError("LINKER_NER_MICROBATCH_CHARS must be non-negative")
        self._wait_seconds = max(
            0.0,
            float(os.environ.get("LINKER_NER_MICROBATCH_WAIT_MS", "8")) / 1000.0,
        )
        self._request_timeout_seconds = max(
            1.0,
            float(os.environ.get("LINKER_NER_REQUEST_TIMEOUT_SECONDS", "540")),
        )
        self._lanes = int(os.environ.get("LINKER_NER_LANES", "1"))
        if self._lanes < 1:
            raise ValueError("LINKER_NER_LANES must be positive")
        if self._lanes > 1 and self._max_chars:
            raise ValueError("LINKER_NER_MICROBATCH_CHARS splits requests; lanes run them whole")
        self._gate = _LaneGate()
        self._memory_retries = 0
        self._pending: deque[_Ticket] = deque()
        self._condition = threading.Condition()
        self._fatal_error: BaseException | None = None
        self._metrics_lock = threading.Lock()
        self._batches = 0
        self._requests = 0
        self._texts = 0
        self._model_seconds = 0.0
        self._queue_seconds = 0.0
        self._failures = 0
        self._timeouts = 0
        self._max_queue_depth = 0
        self._last_success = None
        self._active_since: dict[int, float] = {}
        self._threads = [
            threading.Thread(
                target=self._serve,
                args=(lane,),
                name="otzaria-ner-microbatch" + (f"-{lane}" if lane else ""),
                daemon=True,
            )
            for lane in range(self._lanes)
        ]
        for thread in self._threads:
            thread.start()

    def submit(self, texts: list[str], lang: str, with_span_text: bool) -> dict[str, Any]:
        # Preserve the upstream empty-list result exactly without waking the model.
        if not texts:
            return {"results": []}
        ticket = _Ticket(list(texts), lang, with_span_text, time.monotonic())
        with self._metrics_lock:
            self._requests += 1
        with self._condition:
            if self._fatal_error is not None:
                raise RuntimeError("micro-batcher inference thread is unavailable") from self._fatal_error
            self._pending.append(ticket)
            with self._metrics_lock:
                self._max_queue_depth = max(self._max_queue_depth, len(self._pending))
            self._condition.notify()
        if not ticket.complete.wait(timeout=self._request_timeout_seconds):
            # Coordinate cancellation with the inference thread.  If the ticket is
            # still queued, remove it; if its model call is already in flight, mark it
            # so no remainder is requeued after this HTTP request has failed.
            with self._condition:
                if not ticket.complete.is_set():
                    ticket.cancelled = True
                    try:
                        self._pending.remove(ticket)
                    except ValueError:
                        pass
                    with self._metrics_lock:
                        self._timeouts += 1
                    raise TimeoutError(
                        f"micro-batcher request exceeded {self._request_timeout_seconds:g}s"
                    )
        if ticket.error is not None:
            raise ticket.error
        if any(value is None for value in ticket.results):
            raise RuntimeError("micro-batcher completed a request with missing results")
        return {"results": ticket.results}

    def metrics(self) -> dict[str, Any]:
        with self._metrics_lock:
            return {
                "batches": self._batches,
                "requests": self._requests,
                "texts": self._texts,
                "model_seconds": round(self._model_seconds, 6),
                "queue_seconds": round(self._queue_seconds, 6),
                "max_texts": self._max_texts,
                "max_chars": self._max_chars,
                "lanes": self._lanes,
                "memory_retries": self._memory_retries,
                "wait_ms": round(self._wait_seconds * 1000, 3),
                "request_timeout_seconds": self._request_timeout_seconds,
                "failures": self._failures,
                "timeouts": self._timeouts,
                "max_queue_depth": self._max_queue_depth,
                "average_batch_fill": round(
                    self._texts / (self._batches * self._max_texts), 6
                ) if self._batches else 0.0,
            }

    def readiness(self) -> dict[str, Any]:
        now = time.monotonic()
        with self._metrics_lock:
            age = now - min(self._active_since.values()) if self._active_since else None
            alive = all(thread.is_alive() for thread in self._threads)
            return {
                "ready": alive and self._fatal_error is None
                and (age is None or age < self._request_timeout_seconds),
                "service_identity": os.environ.get("LINKER_NER_SERVICE_ID", ""),
                "inference_thread_alive": alive,
                "active_seconds": age,
                "last_success_age_seconds": None if self._last_success is None else now - self._last_success,
            }

    def _take_request(self) -> tuple[list[_Ticket], list[tuple[_Ticket, int, int]], list[str]]:
        """One whole request; the runner still bounds the size of each model call."""
        with self._condition:
            while not self._pending:
                self._condition.wait()
            ticket = self._pending.popleft()
            return [ticket], [(ticket, 0, len(ticket.texts))], ticket.texts

    def _infer(self, texts: list[str], lang: str, with_span_text: bool) -> dict[str, Any]:
        if self._lanes == 1:
            return self._runner(texts, lang, with_span_text)
        try:
            with self._gate.together():
                return self._runner(texts, lang, with_span_text)
        except MemoryError:  # CuPy's OutOfMemoryError is one
            pass
        with self._metrics_lock:
            self._memory_retries += 1
        with self._gate.alone():
            # spaCy raises through a frame that refers to the error, and that cycle keeps
            # the failed call's arrays until a collection. Free them before the retry. If
            # the request does not fit alone either, it fails like any other model error.
            gc.collect()
            return self._runner(texts, lang, with_span_text)

    def _take_batch(self) -> tuple[list[_Ticket], list[tuple[_Ticket, int, int]], list[str]]:
        with self._condition:
            while not self._pending:
                self._condition.wait()
            # Wait only while the compatible head-of-line work cannot fill a model
            # batch.  The previous implementation paid the full coalescing delay even
            # when 150+ texts were already queued, throttling a saturated GPU.
            deadline = time.monotonic() + self._wait_seconds
            while self._wait_seconds:
                first = self._pending[0]
                key = (first.lang, first.with_span_text)
                compatible_texts = 0
                compatible_chars = 0
                for candidate in self._pending:
                    if (candidate.lang, candidate.with_span_text) != key:
                        break
                    compatible_texts += len(candidate.texts) - candidate.offset
                    if self._max_chars:
                        compatible_chars += sum(map(len, candidate.texts[candidate.offset:]))
                    if compatible_texts >= self._max_texts or (self._max_chars and compatible_chars >= self._max_chars):
                        break
                if compatible_texts >= self._max_texts or (self._max_chars and compatible_chars >= self._max_chars):
                    break
                remaining_wait = deadline - time.monotonic()
                if remaining_wait <= 0:
                    break
                self._condition.wait(timeout=remaining_wait)
            first = self._pending.popleft()
            key = (first.lang, first.with_span_text)
            tickets = [first]
            segments: list[tuple[_Ticket, int, int]] = []
            texts: list[str] = []
            capacity = self._max_texts
            used_chars = 0

            def take(ticket: _Ticket) -> bool:
                nonlocal capacity, used_chars
                start = ticket.offset
                count = min(capacity, len(ticket.texts) - start)
                if count <= 0:
                    raise RuntimeError("micro-batcher queued an exhausted request")
                end = start
                for text in ticket.texts[start:start + count]:
                    if self._max_chars and texts and used_chars + len(text) > self._max_chars:
                        break
                    # An individually large line is sent alone, never truncated.
                    texts.append(text)
                    used_chars += len(text)
                    end += 1
                if end == start:
                    return False
                segments.append((ticket, start, end))
                capacity -= end - start
                if end < len(ticket.texts):
                    return False
                return capacity > 0

            if take(first):
                while capacity and self._pending:
                    candidate = self._pending[0]
                    if (candidate.lang, candidate.with_span_text) != key:
                        break
                    candidate = self._pending.popleft()
                    tickets.append(candidate)
                    if not take(candidate):
                        if not any(segment[0] is candidate for segment in segments):
                            # No room even for its first line: it was not consumed.
                            tickets.pop()
                            self._pending.appendleft(candidate)
                        break
            return tickets, segments, texts

    def _serve(self, lane: int = 0) -> None:
        take = self._take_batch if self._lanes == 1 else self._take_request
        while True:
            try:
                tickets, segments, texts = take()
            except BaseException as error:
                # An internal scheduler failure must fail all waiters and make later
                # submissions fail immediately, never leave Gunicorn threads hanging.
                with self._condition:
                    self._fatal_error = error
                    while self._pending:
                        ticket = self._pending.popleft()
                        ticket.error = error
                        ticket.complete.set()
                return
            first = tickets[0]
            started = time.monotonic()
            finished = []
            with self._metrics_lock:
                self._active_since[lane] = started
            try:
                payload = self._infer(texts, first.lang, first.with_span_text)
                results = payload.get("results") if isinstance(payload, dict) else None
                if not isinstance(results, list) or len(results) != len(texts):
                    raise RuntimeError("GPU model returned invalid micro-batch result shape")
                with self._metrics_lock:
                    self._last_success = time.monotonic()
                with self._condition:
                    cursor = 0
                    partial: _Ticket | None = None
                    for ticket, start, end in segments:
                        if not ticket.cancelled:
                            ticket.results[start:end] = results[cursor:cursor + (end - start)]
                            ticket.offset = end
                            ticket.remaining -= end - start
                            if ticket.remaining == 0:
                                finished.append(ticket)
                            else:
                                partial = ticket
                        cursor += end - start
                    # Only the last segment can be partial.  Requeue it after model
                    # success, ahead of requests that arrived during inference.  A
                    # failed or timed-out partial is therefore never processed again.
                    if partial is not None:
                        self._pending.appendleft(partial)
                        self._condition.notify()
            except BaseException as error:
                with self._condition:
                    for ticket in {id(ticket): ticket for ticket in tickets}.values():
                        if not ticket.cancelled:
                            ticket.error = error
                            finished.append(ticket)
                with self._metrics_lock:
                    self._failures += 1
            finally:
                ended = time.monotonic()
                request_queue_seconds = 0.0
                for ticket in {id(ticket): ticket for ticket in tickets}.values():
                    if not ticket.first_batch_started:
                        ticket.first_batch_started = True
                        request_queue_seconds += started - ticket.enqueued_at
                with self._metrics_lock:
                    self._batches += 1
                    self._texts += len(texts)
                    self._model_seconds += ended - started
                    self._queue_seconds += request_queue_seconds
                    del self._active_since[lane]
                # Publish metrics before waking HTTP callers. A probe immediately
                # after the last response must observe that completed batch.
                for ticket in finished:
                    ticket.complete.set()
