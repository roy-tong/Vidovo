from __future__ import annotations

import csv
from datetime import datetime, timezone
import math
import re
import statistics
from pathlib import Path
from typing import Any, Iterable, List, Optional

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


PHYSICAL_METADATA_SCHEMA = "uep.physical-metadata/1"

_DJI_KV_RE = re.compile(r"\[([a-zA-Z0-9_]+)\s*:\s*([^\]]+)\]")
_DJI_TIME_RE = re.compile(r"(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}(?:\.\d+)?)")
_ISO6709_RE = re.compile(r"([+-]\d+\.\d+)([+-]\d+\.\d+)(?:([+-]\d+(?:\.\d+)?))?")


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def estimate_solar_lighting_window(dt_utc: datetime, lat_deg: float, lon_deg: float) -> dict[str, Any]:
    """Deterministic solar elevation estimator classifying golden_hour / blue_hour / daylight / night."""
    dt = dt_utc.astimezone(timezone.utc) if dt_utc.tzinfo else dt_utc.replace(tzinfo=timezone.utc)
    day_of_year = dt.timetuple().tm_yday
    utc_hours = dt.hour + dt.minute / 60.0 + dt.second / 3600.0
    # NOAA low-order solar declination & equation-of-time approximation
    gamma = 2.0 * math.pi / 365.0 * (day_of_year - 1 + (utc_hours - 12.0) / 24.0)
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
    )
    eq_time_min = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    solar_time_min = (utc_hours * 60.0 + eq_time_min + 4.0 * lon_deg) % 1440.0
    hour_angle = math.radians(solar_time_min / 4.0 - 180.0)
    lat_r = math.radians(lat_deg)
    sin_elev = math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(hour_angle)
    elev_deg = math.degrees(math.asin(max(-1.0, min(1.0, sin_elev))))
    if -4.0 <= elev_deg <= 10.0:
        window = "golden_hour"
    elif -8.0 <= elev_deg < -4.0:
        window = "blue_hour"
    elif elev_deg > 10.0:
        window = "daylight"
    else:
        window = "night"
    return {
        "solar_elevation_deg": round(elev_deg, 2),
        "lighting_window": window,
        "provenance": "MEASURED",
    }


def parse_dji_srt_telemetry(srt_path: Path) -> dict[str, Any]:
    """Parse DJI drone companion .SRT flight telemetry (altitude, GPS, speed, gimbal, exposure)."""
    path = Path(srt_path).expanduser().resolve()
    text = path.read_text(encoding="utf-8", errors="ignore")
    blocks = [b.strip() for b in re.split(r"\r?\n\s*\r?\n", text) if b.strip()]
    samples: list[dict[str, Any]] = []

    for block in blocks:
        kv: dict[str, str] = {k.lower(): v.strip() for k, v in _DJI_KV_RE.findall(block)}
        if not kv:
            continue
        ts_match = _DJI_TIME_RE.search(block)
        ts_iso = ts_match.group(1) if ts_match else None

        def _f(key: str) -> Optional[float]:
            raw = kv.get(key)
            if not raw:
                return None
            m = re.search(r"[-+]?\d+(?:\.\d+)?", raw)
            return float(m.group(0)) if m else None

        rel_alt = _f("rel_alt")
        if rel_alt is None and "rel_alt" in block.lower():
            m_alt = re.search(r"rel_alt\s*:\s*([-+]?\d+(?:\.\d+)?)", block, re.IGNORECASE)
            if m_alt:
                rel_alt = float(m_alt.group(1))
        abs_alt = _f("abs_alt")
        if abs_alt is None:
            m_abs = re.search(r"abs_alt\s*:\s*([-+]?\d+(?:\.\d+)?)", block, re.IGNORECASE)
            if m_abs:
                abs_alt = float(m_abs.group(1))
        lat = _f("latitude")
        lon = _f("longitude")
        sample: dict[str, Any] = {
            "timestamp": ts_iso,
            "latitude": lat,
            "longitude": lon,
            "rel_alt_m": rel_alt,
            "abs_alt_m": abs_alt,
            "gimbal_yaw_deg": _f("gb_yaw"),
            "gimbal_pitch_deg": _f("gb_pitch"),
            "gimbal_roll_deg": _f("gb_roll"),
            "iso": _f("iso"),
            "shutter": kv.get("shutter"),
            "fnum": _f("fnum"),
            "color_temp_k": _f("ct"),
            "focal_len_mm": _f("focal_len"),
        }
        samples.append(sample)

    speeds_mps: list[float] = []
    climb_rates_mps: list[float] = []
    for prev, cur in zip(samples, samples[1:]):
        dt = 1.0
        if prev.get("timestamp") and cur.get("timestamp"):
            try:
                t0 = datetime.fromisoformat(str(prev["timestamp"]).replace(" ", "T"))
                t1 = datetime.fromisoformat(str(cur["timestamp"]).replace(" ", "T"))
                dt = max(0.05, (t1 - t0).total_seconds())
            except ValueError:
                dt = 1.0
        if (
            prev.get("latitude") is not None
            and cur.get("latitude") is not None
            and prev.get("longitude") is not None
            and cur.get("longitude") is not None
        ):
            dist = _haversine_m(prev["latitude"], prev["longitude"], cur["latitude"], cur["longitude"])
            speeds_mps.append(dist / dt)
        if prev.get("rel_alt_m") is not None and cur.get("rel_alt_m") is not None:
            climb_rates_mps.append((cur["rel_alt_m"] - prev["rel_alt_m"]) / dt)

    alts = [s["rel_alt_m"] for s in samples if s.get("rel_alt_m") is not None]
    maneuvers: list[str] = []
    if climb_rates_mps:
        if min(climb_rates_mps) <= -2.0:
            maneuvers.append("aerial_dive")
        if max(climb_rates_mps) >= 2.0:
            maneuvers.append("aerial_climb_reveal")
    if speeds_mps:
        if max(speeds_mps) >= 6.0:
            maneuvers.append("high_speed_cruise")
        elif max(speeds_mps) <= 0.6:
            maneuvers.append("hover")

    lighting: Optional[dict[str, Any]] = None
    first_geo = next(
        (s for s in samples if s.get("timestamp") and s.get("latitude") is not None and s.get("longitude") is not None),
        None,
    )
    if first_geo is not None:
        try:
            dt0 = datetime.fromisoformat(str(first_geo["timestamp"]).replace(" ", "T"))
            lighting = estimate_solar_lighting_window(dt0, float(first_geo["latitude"]), float(first_geo["longitude"]))
        except ValueError:
            lighting = None

    return {
        "srt_path": str(path),
        "sample_count": len(samples),
        "max_rel_alt_m": round(max(alts), 2) if alts else None,
        "min_rel_alt_m": round(min(alts), 2) if alts else None,
        "max_ground_speed_mps": round(max(speeds_mps), 2) if speeds_mps else None,
        "max_climb_rate_mps": round(max(climb_rates_mps), 2) if climb_rates_mps else None,
        "min_climb_rate_mps": round(min(climb_rates_mps), 2) if climb_rates_mps else None,
        "maneuvers": maneuvers,
        "lighting": lighting,
        "first_sample": samples[0] if samples else None,
        "provenance": "MEASURED" if samples else "UNKNOWN",
    }


def extract_media_physical_metadata(source: str | Path) -> dict[str, Any]:
    """Extract deterministic container EXIF/device tags, companion DJI .SRT drone telemetry & solar lighting."""
    path = Path(source).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"media or telemetry file not found: {path}")

    if path.suffix.lower() == ".srt":
        drone = parse_dji_srt_telemetry(path)
        return {
            "schema": PHYSICAL_METADATA_SCHEMA,
            "source_path": str(path),
            "device_kind": "drone_telemetry",
            "container_metadata": {},
            "drone_telemetry": drone,
            "lighting": drone.get("lighting"),
            "provenance": drone.get("provenance", "UNKNOWN"),
        }

    container_meta: dict[str, Any] = {}
    creation_time: Optional[str] = None
    lat: Optional[float] = None
    lon: Optional[float] = None
    try:
        import av

        with av.open(str(path)) as container:
            raw_tags = dict(container.metadata or {})
            container_meta["format_name"] = container.format.name
            container_meta["tags"] = raw_tags
            creation_time = raw_tags.get("creation_time")
            loc_raw = (
                raw_tags.get("location")
                or raw_tags.get("com.apple.quicktime.location.ISO6709")
                or ""
            )
            m_loc = _ISO6709_RE.search(str(loc_raw))
            if m_loc:
                lat = float(m_loc.group(1))
                lon = float(m_loc.group(2))
                container_meta["gps"] = {"latitude": lat, "longitude": lon}
            if container.streams.video:
                vs = container.streams.video[0]
                container_meta["video"] = {
                    "width": int(vs.width or 0),
                    "height": int(vs.height or 0),
                    "codec": vs.codec_context.name if vs.codec_context else None,
                    "fps": round(float(vs.average_rate), 3) if vs.average_rate else None,
                }
    except Exception as exc:  # noqa: BLE001
        container_meta["probe_error"] = str(exc)

    drone_telemetry: Optional[dict[str, Any]] = None
    for suffix in (".SRT", ".srt"):
        cand_srt = path.with_suffix(suffix)
        if cand_srt.is_file():
            drone_telemetry = parse_dji_srt_telemetry(cand_srt)
            break

    lighting = drone_telemetry.get("lighting") if isinstance(drone_telemetry, dict) else None
    if lighting is None and creation_time and lat is not None and lon is not None:
        try:
            dt = datetime.fromisoformat(str(creation_time).replace("Z", "+00:00"))
            lighting = estimate_solar_lighting_window(dt, lat, lon)
        except ValueError:
            lighting = None

    make_model = " ".join(
        str(container_meta.get("tags", {}).get(k, ""))
        for k in ("com.apple.quicktime.make", "com.apple.quicktime.model", "encoder")
    ).lower()
    if drone_telemetry is not None or "dji" in make_model and "mavic" in make_model:
        device_kind = "drone"
    elif path.suffix.lower() in (".insv", ".osv", ".360"):
        device_kind = "panoramic_camera"
    elif "iphone" in make_model or "apple" in make_model:
        device_kind = "smartphone"
    else:
        device_kind = "camera_or_generic"

    return {
        "schema": PHYSICAL_METADATA_SCHEMA,
        "source_path": str(path),
        "device_kind": device_kind,
        "container_metadata": container_meta,
        "drone_telemetry": drone_telemetry,
        "lighting": lighting,
        "provenance": "MEASURED" if (container_meta.get("video") or drone_telemetry) else "UNKNOWN",
    }
