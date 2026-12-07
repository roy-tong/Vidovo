from html.parser import HTMLParser
from pathlib import Path

from uep.review_report import write_review_report


class VideoCounter(HTMLParser):
    def __init__(self):
        super().__init__()
        self.videos = 0

    def handle_starttag(self, tag, attrs):
        if tag == "video":
            self.videos += 1


def test_review_report_has_playable_shots_and_reel(tmp_path):
    shots = [
        {
            "candidate_id": "candidate_001",
            "output": str(tmp_path / "clip.mp4"),
            "frame_count": 10,
            "cached": False,
            "status": "RENDERED",
            "quality": {"mean_absolute_error": 1.5, "av_duration_delta_ns": 0},
        }
    ]
    reel = type("Reel", (), {"shot_count": 1, "duration_ns": 400_000_000, "output_path": tmp_path / "reel.mp4", "note": "no padding"})()
    (tmp_path / "candidate_001.jpg").write_bytes(b"contact-sheet")
    candidates = [
        {
            "candidate_id": "candidate_001",
            "status": "SELECTED",
            "source_range_ns": [0, 400_000_000],
            "event": {"type": "visual_change"},
            "evidence_refs": ["candidate_001.jpg"],
        }
    ]

    output = write_review_report(tmp_path / "review.html", shots, reel, candidates)
    parser = VideoCounter()
    parser.feed(output.read_text())

    assert parser.videos == 2
    assert "no padding" in output.read_text()
    assert "candidate_001.jpg" in output.read_text()


def test_review_report_marks_warning_as_passed_with_warning(tmp_path):
    shots = [
        {
            "candidate_id": "candidate_warning",
            "output": str(tmp_path / "clip.mp4"),
            "frame_count": 10,
            "cached": False,
            "status": "RENDERED",
            "quality": {
                "status": "WARNING",
                "mean_absolute_error": 1.5,
                "av_duration_delta_ns": 0,
            },
        }
    ]
    reel = type(
        "Reel",
        (),
        {
            "shot_count": 1,
            "duration_ns": 400_000_000,
            "output_path": tmp_path / "reel.mp4",
            "note": "",
        },
    )()

    output = write_review_report(tmp_path / "review.html", shots, reel, [])
    document = output.read_text()

    assert "通过（有警告）" in document
    assert "未通过验证" not in document
