import html
from pathlib import Path

from agent360.spatial.planning import ShotCandidatePlan


def write_shot_plan_review(output_path: Path, candidates: list[ShotCandidatePlan]) -> Path:
    cards = []
    for candidate in candidates:
        plan = candidate.plan
        cards.append(
            "<article class='shot' data-shot-id='" + html.escape(plan.shot_id) + "'>"
            "<h3>我会这样拍：" + html.escape(plan.display_name or plan.camera_action) + "</h3>"
            "<p>画幅：" + html.escape(plan.aspect_ratio) + "</p>"
            "<p>推荐理由：" + html.escape(candidate.recommendation_reason) + "</p>"
            "<p>证据状态：" + html.escape(plan.status)
            + "；置信度：" + f"{plan.confidence:.2f}" + "</p>"
            "<p>当前未选择时不会进入高质量渲染。</p></article>"
        )
    document = (
        "<!doctype html><html lang='zh-CN'><meta charset='utf-8'>"
        "<title>Vidovo Shot Plan Review</title><main>"
        "<h1>Vidovo 镜头方案</h1>" + "".join(cards) + "</main></html>"
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(document, encoding="utf-8")
    return output_path
