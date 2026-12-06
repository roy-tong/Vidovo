from __future__ import annotations

import csv
import statistics
from pathlib import Path
from typing import Iterable, List, Optional

from uep.media import SensorStream
from uep.temporal import ClockAlignment, ClockAnchor


class TelemetrySensorStream(SensorStream):
    def __init__(self, samples: Iterable[dict], source: str):
        self._samples = list(samples)
        self._source = source
        self.clock_alignment = ClockAlignment(source_clock="telemetry_parser_normalized_ms")

    @classmethod
    def from_file(cls, path: Path) -> "TelemetrySensorStream":
        import telemetry_parser

        parser = telemetry_parser.Parser(str(path.resolve()))
        return cls(parser.normalized_imu(), f"telemetry-parser:{path.name}")

    @classmethod
    def from_samples(cls, samples: Iterable[dict]) -> "TelemetrySensorStream":
        return cls(samples, "test-samples")

    @property
    def status(self) -> str:
        return "AVAILABLE" if self._samples else "UNAVAILABLE"

    def read_range(self, start_ns: int, end_ns: int) -> List[dict]:
        if end_ns <= start_ns:
            raise ValueError("sensor range must be non-empty")
        result = []
        for sample in self._samples:
            media_time_ns = round(sample["timestamp_ms"] * 1_000_000)
            if start_ns <= media_time_ns < end_ns:
                result.append(
                    {
                        "media_time_ns": media_time_ns,
                        "gyro": list(sample["gyro"]) if sample.get("gyro") else None,
                        "accl": list(sample["accl"]) if sample.get("accl") else None,
                        "magn": list(sample["magn"]) if sample.get("magn") else None,
                        "pose_quaternion_wxyz": sample.get("pose_quaternion_wxyz"),
                        "frame": sample.get("frame"),
                        "source": self._source,
                        "clock_status": self.clock_alignment.status,
                    }
                )
        return result


class OpenOSVSensorStream(TelemetrySensorStream):
    @classmethod
    def from_csv(cls, path: Path) -> "OpenOSVSensorStream":
        with path.open(newline="", encoding="utf-8") as source:
            rows = list(csv.DictReader(source))
        if not rows:
            raise ValueError(f"OpenOSV IMU CSV contains no samples: {path}")
        ticks = [int(row["ts_ticks"]) for row in rows]
        deltas = [later - earlier for earlier, later in zip(ticks, ticks[1:]) if later > earlier]
        median_delta = statistics.median(deltas) if deltas else 1006
        alpha = 1_000_000 / median_delta
        first_tick = ticks[0]
        beta_ns = -round(first_tick * alpha)
        residuals = [tick * alpha + beta_ns - index * median_delta * alpha for index, tick in enumerate(ticks)]
        samples = []
        for row in rows:
            tick = int(row["ts_ticks"])
            samples.append(
                {
                    "timestamp_ms": (tick * alpha + beta_ns) / 1_000_000,
                    "gyro": None,
                    "accl": None,
                    "magn": None,
                    "pose_quaternion_wxyz": [
                        float(row["q_w"]),
                        float(row["q_x"]),
                        float(row["q_y"]),
                        float(row["q_z"]),
                    ],
                    "frame": int(row["frame"]),
                }
            )
        stream = cls(samples, f"openosv:{path.name}")
        stream.clock_alignment = ClockAlignment(
            source_clock="openosv_imu_ticks",
            alpha=alpha,
            beta_ns=beta_ns,
            anchors=[ClockAnchor(sensor_tick=first_tick, media_time_ns=0)],
            residual_p95_ns=sorted([abs(value) for value in residuals])[
                round(0.95 * (len(residuals) - 1))
            ],
            status="ESTIMATED",
        )
        return stream
