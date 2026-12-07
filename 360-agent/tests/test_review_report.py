from agent360.review_report import write_shot_plan_review
from test_discovery_review import _candidates


def test_review_report_explains_plan_without_exposing_trajectory(tmp_path):
    candidates = _candidates()
    candidates[0].recommendation_reason = "<script>alert(1)</script>"

    path = write_shot_plan_review(tmp_path / "review.html", candidates)
    text = path.read_text(encoding="utf-8")

    assert "我会这样拍" in text
    assert "Static" in text and "Follow" in text and "Reveal" in text
    assert "推荐理由" in text
    assert "INFERRED" in text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in text
    assert "<script>alert(1)</script>" not in text
    assert "quaternion_wxyz" not in text
    assert "hfov_rad" not in text


def test_review_report_escapes_quotes_and_attribute_injection(tmp_path):
    candidates = _candidates()
    candidates[0].plan.shot_id = "shot'\"><img src=x onerror=alert(1)>"
    candidates[0].recommendation_reason = "'\"><script>alert(2)</script>"

    path = write_shot_plan_review(tmp_path / "review.html", candidates)
    text = path.read_text(encoding="utf-8")

    assert "<img" not in text
    assert "<script>alert(2)</script>" not in text
    assert "&#x27;&quot;&gt;&lt;img src=x onerror=alert(1)&gt;" in text
    assert "&lt;script&gt;alert(2)&lt;/script&gt;" in text
