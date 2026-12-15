"""Per-frame telemetry log: t_capture, t_pointcloud, t_hrtf_render, VLM trigger and round trip."""

from __future__ import annotations

import csv
import math
from dataclasses import asdict, fields
from typing import Dict, List

import numpy as np

from ..datatypes import FrameTelemetry


class TelemetryLog:
    def __init__(self) -> None:
        self.rows: List[FrameTelemetry] = []

    def add(self, tel: FrameTelemetry) -> None:
        self.rows.append(tel)

    def summary(self) -> Dict[str, float]:
        out: Dict[str, float] = {"frames": len(self.rows)}
        for f in ("t_capture_ms", "t_pointcloud_ms", "t_geometry_ms", "t_governor_ms", "t_hrtf_render_ms", "t_reflex_ms"):
            v = np.array([getattr(r, f) for r in self.rows], float)
            if v.size:
                out[f + "_p50"] = float(np.percentile(v, 50))
                out[f + "_p95"] = float(np.percentile(v, 95))
                out[f + "_max"] = float(v.max())
        rt = np.array([r.t_vlm_roundtrip_ms for r in self.rows if not math.isnan(r.t_vlm_roundtrip_ms)])
        out["vlm_triggers"] = sum(1 for r in self.rows if r.vlm_trigger)
        out["vlm_roundtrip_ms_mean"] = float(rt.mean()) if rt.size else float("nan")
        return out

    def to_csv(self, path: str) -> None:
        names = [f.name for f in fields(FrameTelemetry)]
        with open(path, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=names)
            w.writeheader()
            for r in self.rows:
                w.writerow(asdict(r))
