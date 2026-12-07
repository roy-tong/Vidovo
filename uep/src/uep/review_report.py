from __future__ import annotations

import html
import os
from pathlib import Path
from urllib.parse import quote


def _media_href(root: Path, path: Path) -> str:
    return quote(os.path.relpath(path.resolve(), root).replace(os.sep, "/"))


def _candidate_evidence(output_path: Path, candidate: dict) -> str:
    refs = candidate.get("evidence_refs") or []
    if not refs:
        return "无"
    filename = Path(refs[0]).name
    evidence = output_path.parent / refs[0]
    if not evidence.is_file():
        matches = sorted((output_path.parent / "assets").glob(f"*/{filename}"))
        evidence = matches[0] if matches else evidence
    if not evidence.is_file():
        return "证据缺失"
    href = _media_href(output_path.parent, evidence)
    return f'<a href="{href}">联系表</a>'


def write_review_report(
    output_path: Path,
    shots: list,
    reel,
    candidates: list,
    delivery_status: str | None = None,
) -> Path:
    cards = []
    for shot in shots:
        quality = shot["quality"]
        mean_absolute_error = quality.get("mean_absolute_error")
        mae_text = f"{mean_absolute_error:.4f}" if mean_absolute_error is not None else "UNAVAILABLE"
        cards.append(
            f"""<article class="shot">
  <h3>{html.escape(shot['candidate_id'])} · {shot['frame_count']} 帧</h3>
  <video controls playsinline preload="metadata" src="{_media_href(output_path.parent, Path(shot['output']))}"></video>
  <p>状态：{shot['status']} · 缓存：{shot['cached']}</p>
  <details><summary>质量回执</summary><p>平均绝对误差 {mae_text} / 255；音画时长差 {quality['av_duration_delta_ns']} ns。</p></details>
</article>"""
        )
    candidate_rows = "".join(
        f"<tr><td>{html.escape(candidate['candidate_id'])}</td><td>{html.escape(candidate['event']['type'])}</td>"
        f"<td>{html.escape(candidate['status'])}</td><td>{candidate['source_range_ns'][0] / 1e9:.2f}–{candidate['source_range_ns'][1] / 1e9:.2f}s</td>"
        f"<td>{_candidate_evidence(output_path, candidate)}</td></tr>"
        for candidate in candidates
    )
    note = f"<p class=\"note\">{html.escape(reel.note)}</p>" if reel.note else ""
    quality_statuses = [shot.get("quality", {}).get("status") for shot in shots]
    if delivery_status not in (None, "PASS", "WARNING"):
        validation_status = "未通过验证"
    elif not all(status in ("PASS", "WARNING") for status in quality_statuses):
        validation_status = "未通过验证"
    elif delivery_status == "WARNING" or any(status == "WARNING" for status in quality_statuses):
        validation_status = "通过（有警告）"
    else:
        validation_status = "已验证"
    document = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>360 Editing Review</title>
<style>
:root {{ color-scheme: dark; font-family: -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; background:#101318;color:#edf1f5; }}
body {{ margin:0; }}
main {{ max-width:1120px;margin:auto;padding:24px; }}
h1 {{ font-size:1.7rem; }} h2 {{ font-size:1.2rem;margin-top:32px; }}
.summary {{ display:flex;gap:20px;flex-wrap:wrap;color:#b9c4cf; }}
.shots {{ display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:20px; }}
.shot {{ background:#191f27;border:1px solid #2d3743;border-radius:12px;padding:16px; }}
video {{ width:100%;aspect-ratio:16/9;background:#000;border-radius:8px; }}
.note {{ padding:12px;background:#3a2d12;border-left:4px solid #e2ac45;border-radius:6px; }}
table {{ border-collapse:collapse;width:100%;font-size:.92rem; }}
th,td {{ text-align:left;padding:10px;border-bottom:1px solid #2d3743; }}
a {{ color:#8fc7ff; }}
</style>
</head>
<body><main>
<h1>360 Editing Review</h1>
<div class="summary"><span>独立镜头：{len(shots)}</span><span>合集：{reel.shot_count} 个镜头 / {reel.duration_ns / 1e9:.3f} 秒</span><span>状态：{validation_status}</span></div>
{note}
<h2>独立镜头</h2>
<section class="shots">{''.join(cards)}</section>
<h2>精彩集锦</h2>
<video controls playsinline preload="metadata" src="{_media_href(output_path.parent, Path(reel.output_path))}"></video>
<h2>候选池</h2>
<table><thead><tr><th>候选</th><th>事件</th><th>状态</th><th>源区间</th><th>证据</th></tr></thead>
<tbody>{candidate_rows}</tbody></table>
</main></body></html>"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(document, encoding="utf-8")
    return output_path
