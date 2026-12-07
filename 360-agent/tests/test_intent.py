import pytest

from agent360.intent import parse_editing_intent
from agent360.jobs import OutputTarget


def test_ski_cinematic_intent_is_structured_and_bounded():
    intent = parse_editing_intent(
        "帮我剪一个滑雪视频，突出跳跃、转弯和与朋友互动的瞬间，风格偏电影感",
        {"camera_action": "Follow", "max_shots": "2"},
        OutputTarget(target_duration_seconds=30),
    )

    assert intent.scene == "ski"
    assert intent.style == "cinematic"
    assert set(intent.requested_events) == {"jump", "turn", "interaction"}
    assert set(intent.unverified_event_requests) == {"jump", "turn", "interaction"}
    assert intent.max_shots == 2
    assert intent.camera_action == "Follow"
    assert intent.aspect_ratio == "16:9"
    assert intent.target_duration_ns == 30_000_000_000


@pytest.mark.parametrize(
    ("task", "scene"),
    [("ski highlights", "ski"), ("snowboard highlights", "ski"), ("滑雪高光", "ski"), ("旅拍记录", "travel"), ("生活记录", "life")],
)
def test_scene_terms_are_normalized(task, scene):
    intent = parse_editing_intent(task, {}, OutputTarget())

    assert intent.scene == scene


@pytest.mark.parametrize(
    ("task", "event"),
    [("jump", "jump"), ("跳跃", "jump"), ("turn", "turn"), ("转弯", "turn"), ("interaction", "interaction"), ("互动", "interaction")],
)
def test_event_terms_are_normalized_without_claiming_detection(task, event):
    intent = parse_editing_intent(task, {}, OutputTarget())

    assert intent.requested_events == [event]
    assert intent.unverified_event_requests == [event]


def test_explicit_preferences_override_natural_language():
    intent = parse_editing_intent(
        "滑雪跳跃，电影感，Follow",
        {
            "scene": "travel",
            "style": "natural",
            "pace": "slow",
            "camera_action": "Static",
            "max_shots": "4",
        },
        OutputTarget(aspect_ratio="9:16"),
    )

    assert intent.scene == "travel"
    assert intent.style == "natural"
    assert intent.pace == "slow"
    assert intent.camera_action == "Static"
    assert intent.max_shots == 4
    assert intent.aspect_ratio == "9:16"


def test_default_shot_limit_is_three():
    intent = parse_editing_intent("生活记录", {}, OutputTarget())

    assert intent.max_shots == 3


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "many", "", None, True])
def test_invalid_max_shots_raises_value_error(value):
    with pytest.raises(ValueError, match="max_shots"):
        parse_editing_intent("生活记录", {"max_shots": value}, OutputTarget())


@pytest.mark.parametrize(("value", "expected"), [("follow", "Follow"), ("REVEAL", "Reveal"), ("Static", "Static")])
def test_camera_action_preferences_are_case_insensitive(value, expected):
    intent = parse_editing_intent("生活记录", {"camera_action": value}, OutputTarget())

    assert intent.camera_action == expected
