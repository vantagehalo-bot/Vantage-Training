"""Lock-free latest-frame exchange between the reflex process and the whisper process.

A seqlock over ``multiprocessing.shared_memory``: the writer bumps a sequence counter to odd,
copies the payload, bumps it to even. Readers copy and retry if the counter was odd or moved.
The reflex loop therefore never blocks on the slow VLM process.
"""

from __future__ import annotations

import time
from multiprocessing import shared_memory
from typing import Optional, Tuple

import numpy as np

HEADER = 16  # uint64 seq + float64 timestamp


class SharedFrame:
    def __init__(self, shape: Tuple[int, ...], dtype=np.uint8, name: Optional[str] = None, create: bool = True):
        self.shape = tuple(shape)
        self.dtype = np.dtype(dtype)
        nbytes = HEADER + int(np.prod(self.shape)) * self.dtype.itemsize
        if create:
            self.shm = shared_memory.SharedMemory(create=True, size=nbytes, name=name)
            np.ndarray((2,), dtype=np.uint64, buffer=self.shm.buf[:HEADER])[:] = 0
        else:
            try:  # Python >= 3.13: do not let the reader's resource tracker unlink the block
                self.shm = shared_memory.SharedMemory(name=name, track=False)
            except TypeError:
                self.shm = shared_memory.SharedMemory(name=name)
        self.owner = create
        self._hdr = np.ndarray((1,), dtype=np.uint64, buffer=self.shm.buf[:8])
        self._ts = np.ndarray((1,), dtype=np.float64, buffer=self.shm.buf[8:HEADER])
        self._data = np.ndarray(self.shape, dtype=self.dtype, buffer=self.shm.buf[HEADER:])

    @property
    def name(self) -> str:
        return self.shm.name

    def write(self, arr: np.ndarray, t: float) -> None:
        self._hdr[0] += 1          # odd: write in progress
        self._data[...] = arr
        self._ts[0] = t
        self._hdr[0] += 1          # even: consistent

    def read(self, retries: int = 50) -> Tuple[Optional[np.ndarray], float, int]:
        for _ in range(retries):
            s1 = int(self._hdr[0])
            if s1 % 2:
                time.sleep(0.0005)
                continue
            out = self._data.copy()
            ts = float(self._ts[0])
            if int(self._hdr[0]) == s1:
                return (out if s1 > 0 else None), ts, s1
        return None, 0.0, -1

    def close(self) -> None:
        # drop numpy views before closing the mapping
        del self._hdr, self._ts, self._data
        self.shm.close()
        if self.owner:
            try:
                self.shm.unlink()
            except FileNotFoundError:
                pass
