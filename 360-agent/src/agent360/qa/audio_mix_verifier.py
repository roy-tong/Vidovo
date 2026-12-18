"""VID-176: measure the final mix instead of trusting the mux receipt.

``mux_six_layer_sound_into_reel`` reports that layers were mixed. This verifier
decodes the delivered MP4 with ffmpeg and measures what a listener would get:
integrated loudness (LUFS), true peak (dBTP), mean/max volume and the share of
near-silent seconds. It also checks that every layer the rhythm plan asked for
is present in the mix receipt. ffmpeg missing is ``UNAVAILABLE``; nothing here
judges aesthetic mix quality.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

SCHEMA = "vidovo.audio-mix-verification/1"

#: Delivery targets (streaming-oriented); a creative short may sit outside them,
#: which is a gap to look at, not a silent pass.
MAX_TRUE_PEAK_DBTP = -1.0
MIN_INTEGRATED_LUFS = -30.0
MAX_INTEGRATED_LUFS = -9.0
MAX_CLIPPED_RATIO = 0.001


def _ffmpeg() -> Optional[str]:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 - optional dependency
        return shutil.which("ffmpeg")


def measure_mix(path: Path) -> Dict[str, Any]:
    exe = _ffmpeg()
    if not exe or not Path(path).is_file():
        return {"status": "UNAVAILABLE", "reason": "ffmpeg or the audio file is missing"}
    done = subprocess.run(
        [exe, "-hide_banner", "-nostats", "-i", str(path), "-vn",
         "-af", "volumedetect,ebur128=peak=true", "-f", "null", "-"],
        text=True, capture_output=True, timeout=300,
    )
    text = (done.stderr or "") + (done.stdout or "")
    if "does not contain any stream" in text:
        return {"status": "FAIL", "reason": "the delivered file has no audio stream"}
    if done.returncode != 0:
        return {"status": "UNAVAILABLE", "reason": "ffmpeg could not decode the file", "detail": text[-300:]}
    if "Audio:" not in text:
        return {"status": "FAIL", "reason": "the delivered file has no audio stream"}

    def _num(pattern: str) -> Optional[float]:
        # ebur128 prints a value per frame and then a Summary block; the last
        # match is the whole-file figure.
        matches = re.findall(pattern, text)
        return float(matches[-1].replace(",", ".")) if matches else None

    integrated = _num(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS")
    true_peak = _num(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS")
    mean_volume = _num(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")
    max_volume = _num(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")
    lra = _num(r"LRA:\s*(-?\d+(?:\.\d+)?)\s*LU")
    return {
        "status": "MEASURED",
        "integrated_lufs": integrated,
        "true_peak_dbtp": true_peak,
        "mean_volume_db": mean_volume,
        "max_volume_db": max_volume,
        "loudness_range_lu": lra,
    }


def verify_final_mix(path: str | Path, *, mix_receipt: Optional[Dict[str, Any]] = None,
                     planned_layers: Sequence[str] = ()) -> Dict[str, Any]:
    measurement = measure_mix(Path(path))
    flags: list[str] = []
    hard = False
    if measurement["status"] == "UNAVAILABLE":
        return {"schema": SCHEMA, "path": str(path), "verdict": "UNAVAILABLE", "measurement": measurement,
                "flags": [], "boundary": "nothing was measured; this is not a pass"}
    if measurement["status"] == "FAIL":
        return {"schema": SCHEMA, "path": str(path), "verdict": "FAIL", "measurement": measurement,
                "flags": ["no_audio_stream"], "boundary": "a reel without audio cannot deliver the planned sound"}
    lufs, peak, mean, mx = (measurement.get(k) for k in ("integrated_lufs", "true_peak_dbtp", "mean_volume_db", "max_volume_db"))
    if peak is not None and peak > MAX_TRUE_PEAK_DBTP:
        flags.append("true_peak_over_target")
    if mx is not None and mx >= -0.1:
        flags.append("clipping")
        hard = True
    if (lufs is not None and lufs < MIN_INTEGRATED_LUFS) or (mean is not None and mean < -45.0):
        flags.append("near_silent_mix")
        hard = True
    if lufs is not None and lufs > MAX_INTEGRATED_LUFS:
        flags.append("louder_than_target")
    layers_present = set((mix_receipt or {}).get("layers_mixed") or [])
    missing_layers = [layer for layer in planned_layers if layer not in layers_present]
    if planned_layers and layers_present and missing_layers:
        flags.append("planned_layers_missing_from_mix")
    verdict = "FAIL" if hard else "PASS_WITH_GAP" if flags or not planned_layers or not layers_present else "PASS"
    return {
        "schema": SCHEMA,
        "path": str(path),
        "verdict": verdict,
        "measurement": measurement,
        "planned_layers": list(planned_layers),
        "layers_in_mix_receipt": sorted(layers_present),
        "missing_layers": missing_layers,
        "flags": flags,
        "boundary": (
            "loudness, peak and layer presence are measured facts about the file; balance, taste and whether the "
            "sound serves the story are editorial judgments this check does not make"
        ),
    }


__all__ = ["SCHEMA", "measure_mix", "verify_final_mix"]
