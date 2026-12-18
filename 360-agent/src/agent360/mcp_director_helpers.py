"""Implementation helpers and profile/telemetry instrumentation for Vidovo MCP tools."""
from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Optional


def impl_revise_task(
    service, job_id: str, instruction: str,
    candidate_shots: Optional[list[dict]] = None,
    output_config: Optional[dict] = None,
    undo: bool = False,
    restore_version_id: Optional[str] = None,
    target_shot_id: Optional[str] = None,
    base_version_id: Optional[str] = None,
    dry_run: bool = False,
    spatial_evidence: Optional[dict] = None,
    lock: bool = False,
    unlock: bool = False,
    lock_owner: str = "user",
    lock_fields: Optional[list[str]] = None,
) -> dict[str, object]:
    from agent360.revision_engine import apply_semantic_revision
    from agent360.task_versions import TaskVersionStore
    from agent360.v2.contracts import CandidateShotV2

    job = service.get_job(job_id)
    workspace = Path(job.stage_refs.get('workspace') or (service.storage_root / job.job_id)).resolve()
    version_store = TaskVersionStore(workspace)
    if lock or unlock:
        if lock and unlock:
            raise ValueError("lock and unlock cannot be requested together")
        if not target_shot_id:
            raise ValueError("target_shot_id is required for lock operations")
        from agent360.creative import CreativeLock, CreativeProjectStore
        creative_store = CreativeProjectStore(workspace)
        if unlock:
            changed = creative_store.unlock(target_type="shot", target_id=target_shot_id)
            action = "unlocked" if changed else "lock_not_found"
        else:
            creative_store.lock(
                CreativeLock(
                    target_type="shot",
                    target_id=target_shot_id,
                    fields=lock_fields or ["*"],
                    owner=lock_owner,
                )
            )
            action = "locked"
        return {
            "job_id": job_id,
            "action": action,
            "target_shot_id": target_shot_id,
            "creative_project_revision": creative_store.load().revision,
        }
    if undo:
        return {'job_id': job_id, 'action': 'undo', 'version': version_store.undo()}
    if restore_version_id:
        return {'job_id': job_id, 'action': 'restore', 'version': version_store.restore(restore_version_id)}
    pool: list[CandidateShotV2] = []
    if candidate_shots:
        pool = [CandidateShotV2.model_validate(item) for item in candidate_shots]
    else:
        cur = version_store.current()
        if cur and isinstance((cur.get('state') or {}).get('shots'), list):
            pool = [CandidateShotV2.model_validate(item) for item in cur['state']['shots']]
    receipt = apply_semantic_revision(
        workspace=workspace, instruction=instruction, candidate_pool=pool, base_output_config=output_config,
        target_shot_id=target_shot_id, base_version_id=base_version_id, dry_run=dry_run,
        spatial_evidence=spatial_evidence,
    )
    receipt['job_id'] = job_id
    return receipt


def instrument_tool_calls(server, telemetry) -> None:
    manager = getattr(server, '_tool_manager', None)
    if manager is None:
        return
    original = manager.call_tool

    async def instrumented(name, arguments, context=None, convert_result=False):
        started = time.monotonic()
        attempt_id = telemetry.new_attempt_id()
        telemetry.emit('capability.invoked', status='pending', product_event='mcp.tool.started',
                       attempt_id=attempt_id, details={'phase': 'tool', 'intent': str(name)})
        try:
            result = await original(name, arguments, context=context, convert_result=convert_result)
        except Exception as error:
            telemetry.emit('capability.failed', status='failed',
                           duration_ms=int((time.monotonic() - started) * 1000),
                           error_code=type(error).__name__, product_event='mcp.tool.failed',
                           attempt_id=attempt_id, details={'phase': 'tool', 'intent': str(name)})
            raise
        telemetry.emit('capability.completed', status='completed',
                       duration_ms=int((time.monotonic() - started) * 1000),
                       product_event='mcp.tool.completed', attempt_id=attempt_id,
                       details={'phase': 'tool', 'intent': str(name)})
        return result

    manager.call_tool = instrumented


def impl_preview_director_variants(service, runtime_root: Path, job_id: Optional[str], duration_seconds: int) -> dict[str, object]:
    from agent360.director_v2.creative_director import plan_multi_intent_variants
    from agent360.director_v2.production_bridge import _synthesize_candidate_from_rendered_shot
    from agent360.eval_v2.director_benchmarks import build_e01_e16_positive_negative_corpus

    candidates = []
    if job_id:
        service.get_job(job_id)
        cand_file = runtime_root / job_id / 'renders' / 'planar_shots.json'
        if cand_file.is_file():
            raw_shots = json.loads(cand_file.read_text(encoding='utf-8')).get('shots', [])
            candidates = [_synthesize_candidate_from_rendered_shot(s, i) for i, s in enumerate(raw_shots)]
    if not candidates:
        candidates = list(build_e01_e16_positive_negative_corpus()['E01']['pool'])
    variants = plan_multi_intent_variants(candidates, base_duration_ns=max(5, int(duration_seconds)) * 1_000_000_000)
    return {
        'job_id': job_id,
        'variant_count': len(variants),
        'variants': {k: v.model_dump(mode='json', by_alias=True) for k, v in variants.items()},
    }


def impl_list_editing_skills(category: str = '', context_tags: str = '') -> dict[str, object]:
    from agent360.editing_skills import EditingSkillRegistry

    reg = EditingSkillRegistry.load_default()
    tags = [t.strip() for t in context_tags.split(',') if t.strip()]
    matched = reg.query_skills(category=category.strip() or None, context_tags=tags)  # type: ignore[arg-type]
    return {
        'total_catalog_skills': len(reg.all_skills),
        'matched_count': len(matched),
        'skills': [
            {
                'skill_id': s.skill_id, 'name': s.name, 'category': s.category,
                'constraint_tier': s.constraint_tier, 'purpose': s.purpose,
                'applicability': reg.evaluate_rule_applicability(s.skill_id, active_context_tags=tags).model_dump(mode='json') if tags else None,
            }
            for s in matched
        ],
    }


def impl_record_freeview_trajectory(shot_id: str, samples: list[dict]) -> dict[str, object]:
    from agent360.cinematography.freeview_recorder import FreeViewSample, compile_freeview_recording

    compiled = compile_freeview_recording(shot_id, [FreeViewSample.model_validate(item) for item in samples])
    return {
        'shot_id': shot_id,
        'raw_sample_count': compiled['raw_sample_count'],
        'keyframe_count': compiled['keyframe_count'],
        'compression_ratio': compiled['compression_ratio'],
        'trajectory': compiled['trajectory'].model_dump(mode='json', by_alias=True),
    }


def impl_critique_film_quality(service, runtime_root: Path, job_id: str) -> dict[str, object]:
    job = service.get_job(job_id)
    ws_str = job.stage_refs.get('workspace')
    renders_dir = (Path(ws_str) if ws_str else (runtime_root / job_id)) / 'renders'
    fc_path, pv_path, cb_path = renders_dir / 'film_critic_report.json', renders_dir / 'pixel_verification.json', renders_dir / 'creative_brief.json'
    return {
        'job_id': job_id,
        'status': job.status,
        'film_critic': json.loads(fc_path.read_text(encoding='utf-8')) if fc_path.is_file() else None,
        'pixel_verification': json.loads(pv_path.read_text(encoding='utf-8')) if pv_path.is_file() else None,
        'creative_brief': json.loads(cb_path.read_text(encoding='utf-8')) if cb_path.is_file() else None,
    }
