from __future__ import annotations

import json

from agent360.render_cache import render_cache_report


def test_render_cache_reports_sidecar_and_missing_output(tmp_path):
    sidecar = tmp_path / "shot.mp4.json"
    sidecar.write_text(
        json.dumps(
            {
                "render_recipe_sha256": "sha256:abc",
                "frame_count": 5,
                "backend": "cpu-stream-reference",
                "backend_version": "0.1.0",
            }
        ),
        encoding="utf-8",
    )
    report = render_cache_report(tmp_path)
    assert report["count"] == 1
    assert report["with_output"] == 0
    assert report["entries"][0]["output_exists"] is False
    (tmp_path / "shot.mp4").write_bytes(b"x")
    report = render_cache_report(tmp_path)
    assert report["with_output"] == 1
    assert report["entries"][0]["recipe_sha256"] == "sha256:abc"
