"""Bridges between the reflex loop and the VLM.

* ``InlineVLM``  - lock-step simulation: the answer "arrives" after a simulated latency in sim
  time, so benchmarks are deterministic and fast.
* ``ProcessVLM`` - the real two-process design: a separate OS process reads the newest RGB frame
  from shared memory (seqlock), calls the VLM back-end and returns tags over a queue. The reflex
  loop only ever does non-blocking puts/gets.
"""

from __future__ import annotations

import multiprocessing as mp
import queue
import time
from typing import List, Optional, Tuple

import numpy as np

from ..config import VLMConfig
from ..datatypes import VLMTag
from .clients import VLMRequest, make_client


class InlineVLM:
    def __init__(self, cfg: VLMConfig, seed: int = 0):
        self.cfg = cfg
        self.client = make_client(cfg.backend, cfg.model, cfg.endpoint, cfg.timeout_s)
        self.rng = np.random.default_rng(seed + 991)
        self.pending: List[Tuple[float, VLMRequest]] = []
        self.calls = 0
        self.tokens = 0
        self.errors = 0
        self.roundtrips: List[float] = []

    @property
    def enabled(self) -> bool:
        return self.client is not None

    def submit(self, req: VLMRequest) -> None:
        if self.client is None:
            return
        lo, hi = self.cfg.sim_latency_s
        lat = float(self.rng.uniform(lo, hi)) if self.cfg.backend == "mock" else 0.0
        self.pending.append((req.t + lat, req))

    def poll(self, t: float) -> List[VLMTag]:
        out: List[VLMTag] = []
        keep = []
        for t_ready, req in self.pending:
            if t_ready > t:
                keep.append((t_ready, req))
                continue
            t0 = time.perf_counter()
            try:
                tags = self.client.query(req)
            except Exception:
                self.errors += 1
                tags = []
            wall = time.perf_counter() - t0
            self.calls += 1
            self.tokens += self.client.tokens_per_call
            rt = (t_ready - req.t) + (wall if self.cfg.backend != "mock" else 0.0)
            self.roundtrips.append(rt)
            for tg in tags:
                tg.t_request, tg.t_result, tg.reason = req.t, req.t + rt, req.reason
            out.extend(tags)
        self.pending = keep
        return out

    def close(self) -> None:
        pass


def _worker_main(cfg: VLMConfig, req_q: "mp.Queue", res_q: "mp.Queue", shm_name: Optional[str],
                 shape: Optional[Tuple[int, ...]]) -> None:
    from ..runtime.ipc import SharedFrame
    client = make_client(cfg.backend, cfg.model, cfg.endpoint, cfg.timeout_s)
    frame = SharedFrame(shape, np.uint8, name=shm_name, create=False) if shm_name else None
    rng = np.random.default_rng(7)
    import signal
    try:
        signal.signal(signal.SIGINT, signal.SIG_IGN)      # Ctrl+C is the parent's to handle; it stops us
    except Exception:
        pass
    try:
        while True:
            req = req_q.get()
            if req is None:
                break
            if frame is not None:
                rgb, _, _ = frame.read()
                req.rgb = rgb
            t0 = time.perf_counter()
            try:
                if cfg.backend == "mock":
                    time.sleep(float(rng.uniform(*cfg.sim_latency_s)))
                tags = client.query(req) if client else []
                err = ""
            except Exception as e:  # network down, bad key, model missing ...
                tags, err = [], repr(e)
            res_q.put((req.t, req.reason, time.perf_counter() - t0, tags, err, client.tokens_per_call if client else 0))
    finally:
        if frame is not None:
            frame.close()  # reader side: close only, never unlink


class ProcessVLM:
    def __init__(self, cfg: VLMConfig, rgb_shape: Optional[Tuple[int, ...]] = None):
        self.cfg = cfg
        ctx = mp.get_context("spawn")
        self.req_q = ctx.Queue(maxsize=2)
        self.res_q = ctx.Queue()
        self.frame = None
        if rgb_shape is not None:
            from ..runtime.ipc import SharedFrame
            self.frame = SharedFrame(rgb_shape, np.uint8)
        self.proc = ctx.Process(target=_worker_main, args=(cfg, self.req_q, self.res_q,
                                                          self.frame.name if self.frame else None, rgb_shape),
                                daemon=True)
        self.proc.start()
        self.calls = 0
        self.tokens = 0
        self.errors = 0
        self.dropped = 0
        self.roundtrips: List[float] = []

    @property
    def enabled(self) -> bool:
        return self.cfg.backend != "none"

    def publish_rgb(self, rgb: np.ndarray, t: float) -> None:
        if self.frame is not None and rgb is not None and rgb.shape == self.frame.shape:
            self.frame.write(rgb, t)

    def submit(self, req: VLMRequest) -> None:
        req.rgb = None  # the worker reads the newest frame from shared memory instead
        try:
            self.req_q.put_nowait(req)
        except queue.Full:
            self.dropped += 1

    def poll(self, t: float) -> List[VLMTag]:
        out: List[VLMTag] = []
        while True:
            try:
                t_req, reason, rt, tags, err, tok = self.res_q.get_nowait()
            except queue.Empty:
                break
            self.calls += 1
            self.tokens += tok
            self.roundtrips.append(rt)
            if err:
                self.errors += 1
            for tg in tags:
                tg.t_request, tg.t_result, tg.reason = t_req, t_req + rt, reason
            out.extend(tags)
        return out

    def close(self) -> None:
        try:
            self.req_q.put_nowait(None)
        except Exception:
            pass
        self.proc.join(timeout=3)
        if self.proc.is_alive():
            self.proc.terminate()
        if self.frame is not None:
            self.frame.close()
