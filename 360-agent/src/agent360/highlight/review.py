"""Static, dependency-free review report for a panoramic highlight document."""

from __future__ import annotations

import html
import json
from pathlib import Path

from agent360.highlight.contracts import HighlightDocument


def _score_badge(score: float, grade: str) -> str:
    tone = "good" if grade in ("S", "A") else "warn" if grade == "B" else "bad"
    return f'<span class="badge {tone}">{score:.1f} · {grade}</span>'


def render_highlight_review(document: HighlightDocument) -> str:
    shots_by_event: dict[str, list] = {}
    for shot in document.shots:
        shots_by_event.setdefault(shot.event_id, []).append(shot)
    event_rows = []
    for event in document.events:
        highlight = next(
            (item for item in document.highlights if item.event_id == event.event_id),
            None,
        )
        value = highlight.event_value if highlight else None
        shot_cards = []
        for shot in shots_by_event.get(event.event_id, []):
            quality = shot.quality
            path = shot.camera_path
            shot_cards.append(
                f"""
                <article class="shot">
                  <header>
                    <strong>{html.escape(shot.scheme)}</strong>
                    <span>{html.escape(shot.status)}</span>
                  </header>
                  <p>angle={html.escape(shot.viewpoint.angle_class)} · scale={html.escape(shot.viewpoint.shot_scale)}
                     · HFOV={shot.viewpoint.hfov_deg:.1f}° · utility={shot.viewpoint.utility:.3f}</p>
                  <p>quality={quality.score:.1f} ({quality.grade}) · motion={html.escape(path.status) if path else "MISSING"}</p>
                  <p class="muted">{html.escape(shot.reason)}</p>
                </article>
                """
            )
        event_rows.append(
            f"""
            <section class="event">
              <header>
                <h2>{html.escape(event.event_id)}</h2>
                {_score_badge(value.score, value.grade) if value else '<span class="badge bad">UNSCORED</span>'}
              </header>
              <p>{html.escape(event.description)}</p>
              <p class="muted">categories={html.escape(", ".join(event.categories))}
                 · scene={html.escape(event.scene_profile)}
                 · range={event.source_range_ns[0] / 1e9:.2f}s–{event.source_range_ns[1] / 1e9:.2f}s
                 · confidence={event.confidence:.2f}</p>
              <p class="muted">phases={html.escape(", ".join(phase.phase for phase in event.phases))}</p>
              <div class="shots">{''.join(shot_cards) or '<p class="muted">No shot candidates.</p>'}</div>
            </section>
            """
        )
    cuts = "".join(
        f"<tr><td>{html.escape(cut.shot_id)}</td><td>{html.escape(cut.role)}</td>"
        f"<td>{cut.duration_ns / 1e9:.2f}s</td></tr>"
        for cut in document.edit_plan.cuts
    )
    limitations = "".join(f"<li>{html.escape(item)}</li>" for item in document.limitations)
    critic_rows = "".join(
        f"<tr><td>{html.escape(report.shot_id)}</td><td>{html.escape(report.status)}</td>"
        f"<td>{html.escape(report.rework_route)}</td></tr>"
        for report in document.critic.shot_reports
    )
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>Vidovo Panoramic Highlight Review · {html.escape(document.asset_id)}</title>
<style>
  :root {{ color-scheme: dark; --bg:#0f1216; --panel:#171c23; --line:#2c3440; --text:#e8edf3; --muted:#93a0b0; --good:#48c78e; --warn:#f0b429; --bad:#f26d6d; }}
  body {{ margin:0; padding:32px; background:var(--bg); color:var(--text); font:14px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif; }}
  h1 {{ margin:0 0 8px; font-size:26px; }} h2 {{ margin:0; font-size:16px; }}
  .meta,.muted {{ color:var(--muted); }}
  .event {{ background:var(--panel); border:1px solid var(--line); border-radius:12px; padding:18px; margin:18px 0; }}
  .event header {{ display:flex; justify-content:space-between; align-items:center; gap:12px; }}
  .badge {{ border-radius:999px; padding:3px 9px; font-size:12px; font-weight:600; }}
  .badge.good {{ background:rgba(72,199,142,.16); color:var(--good); }}
  .badge.warn {{ background:rgba(240,180,41,.16); color:var(--warn); }}
  .badge.bad {{ background:rgba(242,109,109,.16); color:var(--bad); }}
  .shots {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(240px,1fr)); gap:12px; margin-top:12px; }}
  .shot {{ border:1px solid var(--line); border-radius:10px; padding:12px; background:#12171d; }}
  .shot header {{ display:flex; justify-content:space-between; color:var(--muted); }}
  table {{ width:100%; border-collapse:collapse; margin:12px 0; }}
  th,td {{ text-align:left; border-bottom:1px solid var(--line); padding:8px; }}
  code {{ color:#b9d7ff; }}
</style>
</head>
<body>
<h1>Vidovo Panoramic Highlight Review</h1>
<p class="meta">asset={html.escape(document.asset_id)} · scene={html.escape(document.scene_profile)}
 · status={html.escape(document.status)} · target={document.target_duration_ns or "UNSET"}</p>
<p class="meta">document={html.escape(document.document_id)} · provenance={html.escape(document.provenance)}</p>

<h2>Edit plan</h2>
<p class="meta">status={html.escape(document.edit_plan.status)} · shots={document.edit_plan.shot_count}
 · total={document.edit_plan.total_duration_ns / 1e9:.2f}s
 · diversity={document.edit_plan.diversity_ratio:.2f}</p>
<table><thead><tr><th>Shot</th><th>Role</th><th>Duration</th></tr></thead><tbody>{cuts}</tbody></table>

<h2>Events and shot candidates</h2>
{''.join(event_rows) or '<p class="muted">No event candidates.</p>'}

<h2>Critic</h2>
<p class="meta">status={html.escape(document.critic.status)} · unresolved={html.escape(", ".join(document.critic.unresolved_shot_ids) or "none")}</p>
<table><thead><tr><th>Shot</th><th>Status</th><th>Rework route</th></tr></thead><tbody>{critic_rows}</tbody></table>

<h2>Boundaries</h2>
<ul>{limitations}</ul>
<p class="muted">This report is a planning artifact. It is not editorial acceptance, MOS evidence, or NLE host verification.</p>
</body>
</html>
"""


def write_highlight_review(document: HighlightDocument, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_highlight_review(document), encoding="utf-8")
    sidecar = path.with_suffix(path.suffix + ".json")
    sidecar.write_text(
        json.dumps(document.model_dump(mode="json", by_alias=True), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def apply_review_state(document, state: dict):
    """Apply a persisted review sidecar to a freshly planned document.

    Only selection decisions are applied. Reasons, notes and history stay in the
    sidecar and are not promoted into evidence or editorial acceptance.
    """
    decisions = {
        str(item.get("highlight_id")): str(item.get("decision"))
        for item in state.get("decisions", [])
        if item.get("highlight_id") and item.get("decision") in ("selected", "rejected")
    }
    if not decisions:
        return document
    highlights = [
        highlight.model_copy(update={"selection": decisions[highlight.highlight_id]})
        if highlight.highlight_id in decisions
        else highlight
        for highlight in document.highlights
    ]
    return document.model_copy(update={"highlights": highlights})
