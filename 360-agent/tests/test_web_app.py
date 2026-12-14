from __future__ import annotations

import http.client
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from agent360.intent import parse_editing_intent
from agent360.jobs import ArtifactRef, JobManifest, OutputTarget, ResourceBudget
from agent360.web_app import create_server, serve


class FakeService:
    """Small in-memory JobService double for HTTP-level contract tests."""

    def __init__(self, storage_root: Path) -> None:
        self.storage_root = Path(storage_root).resolve()
        self.storage_root.mkdir(parents=True, exist_ok=True)
        self.jobs: dict[str, JobManifest] = {}
        self.submissions: list[dict] = []
        self.reviews: list[dict] = []
        self._polls: dict[str, int] = {}
        self._counter = 0
        self._lock = threading.Lock()

    def _workspace(self, job_id: str) -> Path:
        return self.storage_root / job_id

    def _fixtures(self, job_id: str) -> Path:
        workspace = self._workspace(job_id)
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "reel.mp4").write_bytes(b"0123456789")
        (workspace / "review.html").write_text(
            "<!doctype html><title>review</title>", encoding="utf-8"
        )
        (workspace / "pending.mp4").write_bytes(b"pending")
        (workspace / "pool.json").write_text(
            json.dumps(
                {
                    "schema": "uep.candidate-pool/1",
                    "candidates": [
                        {
                            "candidate_id": "candidate_a",
                            "review_id": "asset:candidate_a",
                            "status": "UNVERIFIED",
                            "source_range_ns": [0, 1_000_000_000],
                            "signal_strength": 0.9,
                        }
                    ],
                    "selected_highlights": [],
                    "selection_status": "IN_PROGRESS",
                }
            ),
            encoding="utf-8",
        )
        (workspace / "shot_plans.json").write_text(
            json.dumps(
                {
                    "candidates": [
                        {
                            "plan": {
                                "review_id": "asset:candidate_a",
                                "asset_id": "asset",
                                "local_candidate_id": "candidate_a",
                                "camera_action": action,
                                "constraint_status": "SATISFIED",
                                "status": "INFERRED",
                            },
                            "selected": action == "Follow",
                            "recommendation_reason": f"{action} fixture reason",
                            "budget_status": "INCLUDED",
                            "constraint_status": "SATISFIED",
                            "score": 0.9 - index * 0.1,
                        }
                        for index, action in enumerate(("Static", "Follow", "Reveal"))
                    ]
                }
            ),
            encoding="utf-8",
        )
        (workspace / "highlight_plan.json").write_text(
            json.dumps(
                {
                    "schema": "org.ovolab.vidovo.panoramic-highlight/1",
                    "document_id": "highlight_doc",
                    "asset_id": "asset",
                    "events": [],
                    "highlights": [
                        {"highlight_id": "highlight_a", "event_id": "event_a", "selection": "selected"},
                        {"highlight_id": "highlight_b", "event_id": "event_b", "selection": "selected"},
                    ],
                    "shots": [],
                    "edit_plan": {},
                    "critic": {},
                }
            ),
            encoding="utf-8",
        )
        (workspace / "project.uep").mkdir(exist_ok=True)
        (workspace / "project.uep" / "README.txt").write_text("project", encoding="utf-8")
        outside = self.storage_root.parent / f"{job_id}-outside.mp4"
        outside.write_bytes(b"outside")
        return workspace

    def submit(
        self,
        source_directory: str,
        task: str,
        preferences: dict | None = None,
        output: OutputTarget | None = None,
        budget: ResourceBudget | None = None,
        mode: str = "edit",
    ) -> JobManifest:
        with self._lock:
            self._counter += 1
            job_id = f"job_{self._counter:04d}"
        workspace = self._fixtures(job_id)
        artifacts = [
            ArtifactRef(
                artifact_id="reel",
                kind="mp4",
                uri=str(workspace / "reel.mp4"),
                status="AVAILABLE",
                metadata={"duration_ns": "1000000000"},
            ),
            ArtifactRef(
                artifact_id="review",
                kind="html",
                uri=str(workspace / "review.html"),
                status="AVAILABLE",
            ),
            ArtifactRef(
                artifact_id="pool",
                kind="candidate_pool",
                uri=str(workspace / "pool.json"),
                status="AVAILABLE",
            ),
            ArtifactRef(
                artifact_id="shot_plans",
                kind="shot_plans",
                uri=str(workspace / "shot_plans.json"),
                status="AVAILABLE",
            ),
            ArtifactRef(
                artifact_id="highlight",
                kind="highlight_plan",
                uri=str(workspace / "highlight_plan.json"),
                status="AVAILABLE",
            ),
            ArtifactRef(
                artifact_id="pending",
                kind="mp4",
                uri=str(workspace / "pending.mp4"),
                status="PENDING",
            ),
            ArtifactRef(
                artifact_id="outside",
                kind="mp4",
                uri=str(self.storage_root.parent / f"{job_id}-outside.mp4"),
                status="AVAILABLE",
            ),
            ArtifactRef(
                artifact_id="missing",
                kind="mp4",
                uri=str(workspace / "missing.mp4"),
                status="AVAILABLE",
            ),
            ArtifactRef(
                artifact_id="project",
                kind="uep_project",
                uri=str(workspace / "project.uep"),
                status="AVAILABLE",
            ),
        ]
        job = JobManifest(
            job_id=job_id,
            mode=mode,
            source_directory=source_directory,
            task=task,
            preferences=preferences or {},
            output=output or OutputTarget(),
            budget=budget or ResourceBudget(),
            artifacts=artifacts,
        )
        job.stage_refs["workspace"] = str(workspace)
        self.jobs[job_id] = job
        self.submissions.append(
            {
                "source_directory": source_directory,
                "task": task,
                "preferences": preferences,
                "output": output,
                "budget": budget,
                "mode": mode,
            }
        )
        return job

    def get_job(self, job_id: str) -> JobManifest:
        if job_id not in self.jobs:
            raise KeyError(f"unknown job: {job_id}")
        with self._lock:
            polls = self._polls.get(job_id, 0) + 1
            self._polls[job_id] = polls
            job = self.jobs[job_id]
            if job.status == "QUEUED":
                job.status = "RUNNING"
                job.current_stage = "ANALYZE"
                job.progress = 0.4
            elif job.status == "RUNNING":
                job.status = "DELIVERED"
                job.current_stage = "DELIVERED"
                job.progress = 1.0
            return job

    def get_artifact(self, job_id: str, artifact_id: str) -> ArtifactRef:
        job = self.get_job(job_id)
        for artifact in job.artifacts:
            if artifact.artifact_id == artifact_id:
                return artifact
        raise KeyError(f"unknown artifact: {artifact_id}")

    def review_candidates(self, job_id: str, decisions: dict[str, str]) -> dict:
        job = self.jobs[job_id]
        if job.status != "DELIVERED":
            raise ValueError(f"candidate review requires DELIVERED job; current status is {job.status}")
        pool = next(artifact for artifact in job.artifacts if artifact.kind == "candidate_pool")
        payload = json.loads(Path(pool.uri).read_text(encoding="utf-8"))
        known = {candidate["candidate_id"] for candidate in payload["candidates"]}
        known.update(
            candidate.get("review_id")
            for candidate in payload["candidates"]
            if candidate.get("review_id")
        )
        unknown = sorted(set(decisions) - known)
        if unknown:
            raise ValueError(f"unknown candidates: {', '.join(unknown)}")
        self.reviews.append({"job_id": job_id, "decisions": dict(decisions)})
        return {
            "status": "DELIVERED",
            "render_status": "NOT_REQUESTED" if job.mode == "discovery" else "DELIVERED",
            "decisions": dict(decisions),
        }

    def close(self) -> None:
        return None


@pytest.fixture
def web(tmp_path):
    storage = tmp_path / "runtime"
    service = FakeService(storage)
    server = create_server("127.0.0.1", 0, storage, service=service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base_url, service, storage, server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _request(
    base_url: str,
    path: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5,
):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        base_url + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read()


def _submit(base_url: str, mode: str = "edit") -> str:
    status, _headers, body = _request(
        base_url,
        "/api/jobs",
        method="POST",
        payload={
            "source_directory": "~/Movies/SkiTrip",
            "task": "找出所有精彩片段",
            "mode": mode,
            "preferences": {"style": "cinematic"},
            "output": {
                "aspect_ratio": "9:16",
                "target_duration_seconds": 90,
                "include_uep": True,
            },
            "budget": {"max_model_calls": 4},
        },
    )
    assert status == 202
    return json.loads(body)["job_id"]


def _deliver(base_url: str, job_id: str) -> dict:
    for _ in range(3):
        status, _headers, body = _request(base_url, f"/api/jobs/{job_id}")
        assert status == 200
        job = json.loads(body)
        if job["status"] in {"DELIVERED", "PARTIAL", "FAILED", "BLOCKED", "CANCELLED"}:
            return job
    raise AssertionError(f"job did not reach a terminal state: {job}")


def test_index_and_health_are_served_without_external_assets(web):
    base_url, _service, _storage, server = web

    status, headers, body = _request(base_url, "/")
    text = body.decode("utf-8")

    assert status == 200
    assert "text/html" in headers["Content-Type"]
    assert 'lang="zh-CN"' in text
    assert 'for="source-directory"' in text
    assert 'id="source-directory"' in text
    assert 'aria-live="polite"' in text
    assert "Automatic Edit" in text
    assert "Creative Discovery" in text
    assert "prefers-reduced-motion" in text
    assert ".textContent" in text
    assert "innerHTML" not in text
    assert "insertAdjacentHTML" not in text
    assert "document.write" not in text
    assert "http://" not in text
    assert "https://" not in text
    assert "Content-Security-Policy" in headers

    status, headers, body = _request(base_url, "/api/health")
    health = json.loads(body)

    assert status == 200
    assert "application/json" in headers["Content-Type"]
    assert health["status"] == "ok"
    assert health["service"] == "vidovo"


def test_submit_job_polls_progress_and_passes_delivery_options(web):
    base_url, service, _storage, server = web

    status, _headers, body = _request(
        base_url,
        "/api/jobs",
        method="POST",
        payload={
            "source_directory": "~/Movies/SkiTrip",
            "task": "找出所有精彩片段",
            "mode": "edit",
            "preferences": {"style": "cinematic"},
            "output": {
                "aspect_ratio": "9:16",
                "target_duration_seconds": 90,
                "include_uep": True,
            },
            "budget": {"max_model_calls": 4, "max_analysis_seconds": 20},
        },
    )
    queued = json.loads(body)

    assert status == 202
    assert queued["status"] == "QUEUED"
    job_id = queued["job_id"]
    submission = service.submissions[-1]
    assert submission["source_directory"] == "~/Movies/SkiTrip"
    assert submission["task"] == "找出所有精彩片段"
    assert submission["mode"] == "edit"
    assert submission["preferences"] == {"style": "cinematic"}
    assert submission["output"].aspect_ratio == "9:16"
    assert submission["output"].target_duration_seconds == 90
    assert submission["output"].include_uep is True
    assert submission["budget"].max_model_calls == 4
    assert submission["budget"].max_analysis_seconds == 20

    status, _headers, body = _request(base_url, f"/api/jobs/{job_id}")
    running = json.loads(body)
    assert status == 200
    assert running["status"] == "RUNNING"
    assert running["progress"] == pytest.approx(0.4)

    status, _headers, body = _request(base_url, f"/api/jobs/{job_id}")
    delivered = json.loads(body)
    assert status == 200
    assert delivered["status"] == "DELIVERED"
    assert delivered["progress"] == 1
    assert any(artifact["artifact_id"] == "reel" for artifact in delivered["artifacts"])


def test_submit_rejects_invalid_tasks_and_unknown_jobs(web):
    base_url, _service, _storage, server = web

    for payload in (
        {},
        {"source_directory": "~/Movies", "task": ""},
        {"source_directory": "~/Movies", "task": "edit", "mode": "render"},
        {"source_directory": "~/Movies", "task": "edit", "output": {"aspect_ratio": "4:3"}},
        {"source_directory": "~/Movies", "task": "edit", "budget": {"max_model_calls": -1}},
    ):
        status, _headers, body = _request(
            base_url, "/api/jobs", method="POST", payload=payload
        )
        assert status == 400, body

    status, _headers, _body = _request(base_url, "/api/jobs/job_missing")
    assert status == 404

    status, _headers, _body = _request(
        base_url, "/api/jobs/job_missing/review", method="POST", payload={"decisions": {}}
    )
    assert status == 404

    status, _headers, _body = _request(
        base_url, "/api/jobs/job_missing/artifacts/reel"
    )
    assert status == 404


def test_highlight_review_page_is_served(web):
    base_url, _service, _storage, _server = web
    status, headers, body = _request(base_url, "/highlight")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert "Vidovo Highlight Review" in body.decode("utf-8")
    assert "/highlight/review" in body.decode("utf-8")
    assert "current_stage" in body.decode("utf-8")
    assert "Refresh job" in body.decode("utf-8")


def test_highlight_plan_get_and_review(web):
    base_url, _service, storage, _server = web
    job_id = _submit(base_url)
    _deliver(base_url, job_id)

    status, _headers, body = _request(base_url, f"/api/jobs/{job_id}/highlight")
    payload = json.loads(body)
    assert status == 200, body
    assert payload["artifact_id"] == "highlight"
    assert [item["highlight_id"] for item in payload["document"]["highlights"]] == [
        "highlight_a",
        "highlight_b",
    ]
    assert payload["preview_artifacts"][0]["artifact_id"] == "reel"

    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/highlight/review",
        method="POST",
        payload={
            "decisions": {"highlight_a": "rejected"},
            "reasons": {"highlight_a": "wrong focus"},
            "reviewer": "qa-1",
        },
    )
    reviewed = json.loads(body)
    assert status == 200, body
    assert reviewed["status"] == "REVIEWED"
    changed = next(
        item for item in reviewed["document"]["highlights"]
        if item["highlight_id"] == "highlight_a"
    )
    assert changed["selection"] == "rejected"
    workspace = storage / job_id
    assert (workspace / "highlight_plan.json.reviewed.json").is_file()
    assert (workspace / "highlight_plan.json.review.json").is_file()


def test_highlight_plan_review_rejects_unknown_ids(web):
    base_url, _service, _storage, _server = web
    job_id = _submit(base_url)
    _deliver(base_url, job_id)
    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/highlight/review",
        method="POST",
        payload={"decisions": {"missing": "rejected"}},
    )
    assert status == 400, body
    assert "unknown highlights" in body.decode("utf-8")


def test_highlight_page_exposes_filters_and_viewpoint_comparison(web):
    base_url, _service, _storage, _server = web
    status, _headers, body = _request(base_url, "/highlight")
    assert status == 200
    text = body.decode("utf-8")
    for marker in ("filter-category", "filter-decision", "多视角候选", "safe-frame", "3x3 grid", "Open preview", "Load output review", "preferred_shots"):
        assert marker in text


def test_output_review_get_and_record(web):
    base_url, _service, storage, _server = web
    job_id = _submit(base_url)
    _deliver(base_url, job_id)

    status, _headers, body = _request(base_url, f"/api/jobs/{job_id}/review-output")
    payload = json.loads(body)
    assert status == 200, body
    assert payload["operation"] == "review_output"
    assert payload["receipt"]["gates"]["editorial"] == "UNVERIFIED"
    assert payload["user_review"] is None

    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/review-output",
        method="POST",
        payload={
            "decision": "accepted",
            "reviewer": "qa-1",
            "note": "local review",
            "issues": ["audio check pending"],
        },
    )
    recorded = json.loads(body)
    assert status == 200, body
    assert recorded["status"] == "REVIEWED"
    assert recorded["user_review"]["decision"] == "accepted"
    assert recorded["user_review"]["user_reported"] is True
    assert recorded["user_review"]["gates"]["editorial"] == "UNVERIFIED"
    assert (storage / job_id / "output-review.json").is_file()

    status, _headers, body = _request(base_url, f"/api/jobs/{job_id}/review-output")
    assert status == 200
    assert json.loads(body)["user_review"]["reviewer"] == "qa-1"


def test_output_review_rejects_unknown_decision(web):
    base_url, _service, _storage, _server = web
    job_id = _submit(base_url)
    _deliver(base_url, job_id)
    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/review-output",
        method="POST",
        payload={"decision": "maybe"},
    )
    assert status == 400, body
    assert "accepted or rejected" in body.decode("utf-8")


def test_highlight_correction_updates_viewpoint_and_records_receipt(web):
    from agent360.highlight.engine import synthetic_demo_document

    base_url, _service, storage, _server = web
    job_id = _submit(base_url)
    _deliver(base_url, job_id)
    document = synthetic_demo_document()
    (storage / job_id / "highlight_plan.json").write_text(
        json.dumps(document.model_dump(mode="json", by_alias=True)),
        encoding="utf-8",
    )
    shot = document.shots[0]
    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/highlight/correct",
        method="POST",
        payload={
            "corrections": [
                {"kind": "viewpoint", "shot_id": shot.shot_id, "hfov_deg": 65.0}
            ]
        },
    )
    payload = json.loads(body)
    assert status == 200, body
    assert payload["status"] == "APPLIED"
    changed = next(
        item for item in payload["document"]["shots"] if item["shot_id"] == shot.shot_id
    )
    assert changed["status"] == "REWORK_REQUIRED"
    assert changed["viewpoint"]["hfov_deg"] == 65.0
    assert (storage / job_id / "highlight_plan.json.corrections.json").is_file()


def test_highlight_correction_rejects_range_that_cuts_the_peak(web):
    from agent360.highlight.engine import synthetic_demo_document

    base_url, _service, storage, _server = web
    job_id = _submit(base_url)
    _deliver(base_url, job_id)
    document = synthetic_demo_document()
    (storage / job_id / "highlight_plan.json").write_text(
        json.dumps(document.model_dump(mode="json", by_alias=True)),
        encoding="utf-8",
    )
    event = document.events[0]
    peak = next(phase for phase in event.phases if phase.phase == "peak")
    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/highlight/correct",
        method="POST",
        payload={
            "corrections": [
                {
                    "kind": "event_range",
                    "event_id": event.event_id,
                    "start_ns": peak.start_ns + 1,
                    "end_ns": peak.end_ns + 10,
                }
            ]
        },
    )
    payload = json.loads(body)
    assert status == 200, body
    assert payload["status"] == "REJECTED"
    assert payload["correction"]["rejected"]



def test_artifact_metadata_content_ranges_and_head(web):
    base_url, _service, _storage, server = web
    job_id = _submit(base_url)
    _deliver(base_url, job_id)

    status, headers, body = _request(base_url, f"/api/jobs/{job_id}/artifacts/reel")
    artifact = json.loads(body)
    assert status == 200
    assert artifact["artifact_id"] == "reel"
    assert artifact["kind"] == "mp4"
    assert artifact["status"] == "AVAILABLE"

    status, headers, body = _request(base_url, f"/api/jobs/{job_id}/artifacts/reel/content")
    assert status == 200
    assert body == b"0123456789"
    assert headers["Content-Type"] == "video/mp4"
    assert headers["Content-Length"] == "10"
    assert headers["Accept-Ranges"] == "bytes"
    assert headers["X-Content-Type-Options"] == "nosniff"

    status, headers, body = _request(
        base_url, f"/api/jobs/{job_id}/artifacts/reel/content", method="HEAD"
    )
    assert status == 200
    assert body == b""
    assert headers["Content-Length"] == "10"
    assert headers["Content-Type"] == "video/mp4"

    status, headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/artifacts/reel/content",
        headers={"Range": "bytes=2-5"},
    )
    assert status == 206
    assert body == b"2345"
    assert headers["Content-Range"] == "bytes 2-5/10"
    assert headers["Content-Length"] == "4"

    status, headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/artifacts/reel/content",
        headers={"Range": "bytes=-3"},
    )
    assert status == 206
    assert body == b"789"
    assert headers["Content-Range"] == "bytes 7-9/10"

    status, headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/artifacts/reel/content",
        headers={"Range": "bytes=4-"},
    )
    assert status == 206
    assert body == b"456789"
    assert headers["Content-Range"] == "bytes 4-9/10"

    status, headers, _body = _request(
        base_url,
        f"/api/jobs/{job_id}/artifacts/reel/content",
        headers={"Range": "bytes=99-100"},
    )
    assert status == 416
    assert headers["Content-Range"] == "bytes */10"

    status, _headers, _body = _request(
        base_url,
        f"/api/jobs/{job_id}/artifacts/reel/content",
        headers={"Range": "bytes=0-1,4-5"},
    )
    assert status == 416


def test_content_never_serves_html_pending_or_outside_workspace(web):
    base_url, _service, _storage, server = web
    job_id = _submit(base_url)
    _deliver(base_url, job_id)

    for artifact_id in ("review", "pending", "outside", "missing"):
        status, headers, body = _request(
            base_url, f"/api/jobs/{job_id}/artifacts/{artifact_id}/content"
        )
        assert status == 409, (artifact_id, status, body)
        assert "text/html" not in headers.get("Content-Type", "")
        assert b"<!doctype html>" not in body.lower()

    status, _headers, _body = _request(
        base_url, f"/api/jobs/{job_id}/artifacts/not-there"
    )
    assert status == 404

    status, _headers, _body = _request(
        base_url, f"/api/jobs/{job_id}/artifacts/not-there/content"
    )
    assert status == 404

    status, _headers, _body = _request(
        base_url, "/api/jobs/..%2Fetc/artifacts/reel/content"
    )
    assert status == 404

    status, _headers, _body = _request(
        base_url, f"/api/jobs/{job_id}/artifacts/..%2F..%2Foutside.mp4/content"
    )
    assert status == 404


def test_download_is_always_an_attachment(web):
    base_url, _service, _storage, server = web
    job_id = _submit(base_url)
    _deliver(base_url, job_id)

    status, headers, body = _request(
        base_url, f"/api/jobs/{job_id}/artifacts/review/download"
    )
    assert status == 200
    assert body == b"<!doctype html><title>review</title>"
    assert headers["Content-Disposition"].startswith("attachment;")
    assert headers["X-Content-Type-Options"] == "nosniff"

    status, headers, body = _request(
        base_url, f"/api/jobs/{job_id}/artifacts/project/download"
    )
    assert status == 200
    assert headers["Content-Type"] == "application/zip"
    assert body.startswith(b"PK")

    status, _headers, _body = _request(
        base_url, f"/api/jobs/{job_id}/artifacts/outside/download"
    )
    assert status == 409


def test_discovery_candidates_review_is_recorded_without_render(web):
    base_url, service, _storage, server = web
    job_id = _submit(base_url, mode="discovery")

    status, _headers, _body = _request(
        base_url,
        f"/api/jobs/{job_id}/review",
        method="POST",
        payload={"decisions": {"candidate_a": "SELECTED"}},
    )
    assert status == 409

    _deliver(base_url, job_id)

    status, headers, body = _request(base_url, f"/api/jobs/{job_id}/candidates")
    candidates = json.loads(body)
    assert status == 200
    assert "application/json" in headers["Content-Type"]
    assert candidates["candidates"][0]["candidate_id"] == "candidate_a"

    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/review",
        method="POST",
        payload={"decisions": {"candidate_a": "SELECTED"}},
    )
    assert status == 200
    assert json.loads(body)["render_status"] == "NOT_REQUESTED"
    assert service.reviews[-1] == {
        "job_id": job_id,
        "decisions": {"candidate_a": "SELECTED"},
    }

    status, _headers, body = _request(base_url, f"/api/jobs/{job_id}")
    job = json.loads(body)
    assert status == 200
    assert not any(artifact["artifact_id"] == "reviewed_reel" for artifact in job["artifacts"])

    status, _headers, _body = _request(
        base_url,
        f"/api/jobs/{job_id}/review",
        method="POST",
        payload={"decisions": {"candidate_a": "MAYBE"}},
    )
    assert status == 400

    status, _headers, _body = _request(
        base_url,
        f"/api/jobs/{job_id}/review",
        method="POST",
        payload={"decisions": {"unknown": "SELECTED"}},
    )
    assert status == 409

    status, _headers, _body = _request(
        base_url,
        f"/api/jobs/{job_id}/review",
        method="POST",
        payload={"decisions": "not-an-object"},
    )
    assert status == 400


def test_create_server_builds_the_default_job_service(tmp_path, monkeypatch):
    service = FakeService(tmp_path / "runtime")
    roots = []

    def create_runtime_service(root):
        roots.append(Path(root))
        return service

    monkeypatch.setattr("agent360.web_app.create_job_service", create_runtime_service)
    server = create_server("127.0.0.1", 0, tmp_path / "runtime")
    try:
        assert server.service is service
        assert roots == [tmp_path / "runtime"]
    finally:
        server.server_close()


def test_http_layer_uses_a_real_job_service_without_copying_pipeline(tmp_path):
    import time

    from agent360.runtime import JobService

    def executor(job, workspace, cancelled, report):
        workspace.mkdir(parents=True, exist_ok=True)
        reel = workspace / "reel.mp4"
        reel.write_bytes(b"real-mp4")
        report("RENDER", 0.9)
        return {
            "status": "DELIVERED",
            "artifacts": [
                ArtifactRef(
                    artifact_id="highlight_reel",
                    kind="mp4",
                    uri=str(reel),
                    status="AVAILABLE",
                )
            ],
        }

    service = JobService(tmp_path / "runtime-real", executor)
    server = create_server("127.0.0.1", 0, tmp_path / "runtime-real", service=service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        status, _headers, body = _request(
            base_url,
            "/api/jobs",
            method="POST",
            payload={
                "source_directory": str(tmp_path / "source"),
                "task": "test",
                "output": {"target_duration_seconds": 5},
            },
        )
        assert status == 202
        job_id = json.loads(body)["job_id"]

        for _ in range(100):
            status, _headers, body = _request(base_url, f"/api/jobs/{job_id}")
            job = json.loads(body)
            assert status == 200
            if job["status"] in {"DELIVERED", "PARTIAL", "FAILED"}:
                break
            time.sleep(0.02)
        assert job["status"] == "DELIVERED"

        status, _headers, body = _request(
            base_url, f"/api/jobs/{job_id}/artifacts/highlight_reel/content"
        )
        assert status == 200
        assert body == b"real-mp4"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        service.close()


def test_non_loopback_host_requires_explicit_allow_remote(tmp_path, monkeypatch):
    service = FakeService(tmp_path / "runtime")

    with pytest.raises(ValueError, match="allow_remote"):
        create_server("0.0.0.0", 0, tmp_path / "runtime", service=service)
    with pytest.raises(ValueError, match="allow_remote"):
        create_server("192.168.1.10", 8765, tmp_path / "runtime", service=service)

    created = {}

    class StubServer:
        def __init__(self, address, handler):
            created["address"] = address
            self.server_address = address
            self.daemon_threads = False
            self.service = None

        def server_close(self):
            return None

    with pytest.raises(ValueError, match="auth_token"):
        create_server(
            "0.0.0.0", 0, tmp_path / "runtime", service=service, allow_remote=True
        )

    monkeypatch.setattr("agent360.web_app.ThreadingHTTPServer", StubServer)
    server = create_server(
        "0.0.0.0",
        0,
        tmp_path / "runtime",
        service=service,
        allow_remote=True,
        auth_token="remote-secret",
        public_hosts=["example.test"],
    )

    assert created["address"] == ("0.0.0.0", 0)
    assert server.remote is True
    assert server.auth_required is True
    assert server.auth_token == "remote-secret"
    server.server_close()


def test_allow_remote_does_not_weaken_loopback_default(tmp_path):
    service = FakeService(tmp_path / "runtime")
    server = create_server("127.0.0.1", 0, tmp_path / "runtime", service=service)
    try:
        assert server.server_address[1] > 0
    finally:
        server.server_close()


def _valid_job_payload() -> dict:
    return {
        "source_directory": "/tmp/source",
        "task": "test",
        "output": {"target_duration_seconds": 5},
    }


def test_host_header_must_match_bound_loopback_and_port(web):
    base_url, _service, _storage, server = web
    port = server.server_address[1]

    status, _headers, _body = _request(
        base_url, "/api/health", headers={"Host": f"127.0.0.1:{port}"}
    )
    assert status == 200

    status, _headers, _body = _request(
        base_url, "/api/health", headers={"Host": f"localhost:{port}"}
    )
    assert status == 200

    status, _headers, _body = _request(
        base_url, "/api/health", headers={"Host": f"evil.example:{port}"}
    )
    assert status == 403

    status, _headers, _body = _request(
        base_url, "/api/health", headers={"Host": f"127.0.0.1:{port + 1}"}
    )
    assert status == 403

    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.putrequest("GET", "/api/health", skip_host=True, skip_accept_encoding=True)
    connection.endheaders()
    response = connection.getresponse()
    assert response.status == 400
    response.read()
    connection.close()


def test_api_rejects_cross_site_origin_and_fetch_metadata(web):
    base_url, _service, _storage, server = web
    port = server.server_address[1]
    origin = f"http://127.0.0.1:{port}"

    status, _headers, _body = _request(
        base_url,
        "/api/jobs",
        method="POST",
        payload=_valid_job_payload(),
        headers={"Origin": origin},
    )
    assert status == 202

    status, _headers, _body = _request(
        base_url,
        "/api/jobs",
        method="POST",
        payload=_valid_job_payload(),
        headers={"Origin": "http://evil.example"},
    )
    assert status == 403

    status, _headers, _body = _request(
        base_url,
        "/api/jobs",
        method="POST",
        payload=_valid_job_payload(),
        headers={"Sec-Fetch-Site": "cross-site"},
    )
    assert status == 403

    status, _headers, _body = _request(
        base_url,
        "/api/jobs",
        method="POST",
        payload=_valid_job_payload(),
        headers={"Sec-Fetch-Site": "same-origin"},
    )
    assert status == 202

    status, _headers, _body = _request(
        base_url, "/api/health", headers={"Origin": "http://evil.example"}
    )
    assert status == 403


def test_post_requires_json_content_type_and_drains_early_body(web):
    base_url, _service, _storage, server = web
    port = server.server_address[1]

    status, _headers, _body = _request(
        base_url,
        "/api/jobs",
        method="POST",
        payload=_valid_job_payload(),
        headers={"Content-Type": "text/plain"},
    )
    assert status == 415

    status, _headers, _body = _request(
        base_url, "/api/jobs", method="POST", payload=_valid_job_payload()
    )
    assert status == 202

    body = json.dumps(_valid_job_payload()).encode("utf-8")
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("POST", "/api/jobs", body=body)
    response = connection.getresponse()
    assert response.status == 415
    response.read()
    connection.close()

    status, _headers, _body = _request(
        base_url, "/api/jobs", method="POST", payload=_valid_job_payload()
    )
    assert status == 202


def test_remote_auth_and_job_redaction(web):
    base_url, service, storage, server = web
    server.remote = True
    server.auth_required = True
    server.auth_token = "secret-token"
    server.bind_host = "127.0.0.1"
    job = service.submit("/tmp/source", "task", mode="edit")

    status, _headers, body = _request(base_url, "/api/health")
    health = json.loads(body)
    assert status == 200
    assert health["remote"] is True
    assert health["auth_required"] is True

    status, headers, body = _request(base_url, f"/api/jobs/{job.job_id}")
    assert status == 401
    assert headers.get("WWW-Authenticate", "").startswith("Bearer")
    assert str(storage) not in body.decode("utf-8")

    status, _headers, _body = _request(
        base_url,
        f"/api/jobs/{job.job_id}",
        headers={"Authorization": "Bearer wrong"},
    )
    assert status == 401

    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{job.job_id}",
        headers={"Authorization": "Bearer secret-token"},
    )
    remote_job = json.loads(body)
    assert status == 200
    assert "stage_refs" not in remote_job
    assert all("uri" not in artifact for artifact in remote_job["artifacts"])
    assert all("download_url" in artifact for artifact in remote_job["artifacts"])
    assert str(storage) not in body.decode("utf-8")

    status, _headers, _body = _request(
        base_url,
        f"/api/jobs/{job.job_id}",
        headers={"X-Vidovo-Token": "secret-token"},
    )
    assert status == 200

    status, _headers, _body = _request(
        base_url,
        "/api/jobs",
        method="POST",
        payload=_valid_job_payload(),
    )
    assert status == 401

    status, _headers, _body = _request(
        base_url,
        "/api/jobs",
        method="POST",
        payload=_valid_job_payload(),
        headers={"Authorization": "Bearer secret-token"},
    )
    assert status == 202

    server.remote = False
    server.auth_required = False
    status, _headers, body = _request(base_url, f"/api/jobs/{job.job_id}")
    local_job = json.loads(body)
    assert status == 200
    assert "stage_refs" in local_job
    assert any("uri" in artifact for artifact in local_job["artifacts"])


def test_serve_prints_actual_port_and_closes_owned_service(tmp_path, monkeypatch, capsys):
    class StubService:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    class StubServer:
        def __init__(self):
            self.server_address = ("127.0.0.1", 4321)
            self.remote = False
            self.owns_service = True
            self.service = StubService()
            self.server_closed = False

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            self.server_closed = True

    stub = StubServer()
    monkeypatch.setattr("agent360.web_app.create_server", lambda *args, **kwargs: stub)
    serve("127.0.0.1", 0, tmp_path)

    output = capsys.readouterr().out
    assert "http://127.0.0.1:4321" in output
    assert stub.server_closed is True
    assert stub.service.closed is True


def test_internal_errors_are_not_mapped_to_404(web, monkeypatch):
    base_url, service, _storage, _server = web
    original_get_job = service.get_job

    def boom(job_id):
        raise RuntimeError("boom")

    monkeypatch.setattr(service, "get_job", boom)
    status, _headers, _body = _request(base_url, "/api/jobs/whatever")
    assert status == 500

    monkeypatch.setattr(service, "get_job", original_get_job)
    job_id = _submit(base_url)
    _deliver(base_url, job_id)
    monkeypatch.setattr(
        service,
        "review_candidates",
        lambda *args: (_ for _ in ()).throw(KeyError("internal failure")),
    )
    status, _headers, _body = _request(
        base_url,
        f"/api/jobs/{job_id}/review",
        method="POST",
        payload={"decisions": {"candidate_a": "SELECTED"}},
    )
    assert status == 500


def test_style_and_advanced_preferences_drive_editing_intent(web):
    base_url, service, _storage, _server = web
    status, _headers, _body = _request(
        base_url,
        "/api/jobs",
        method="POST",
        payload={
            "source_directory": "/tmp/source",
            "task": "make a cinematic edit",
            "preferences": {
                "style": "documentary",
                "camera_action": "Static",
                "pace": "slow",
                "max_shots": "5",
            },
            "output": {"target_duration_seconds": 30},
        },
    )
    assert status == 202
    submission = service.submissions[-1]
    intent = parse_editing_intent(
        submission["task"], submission["preferences"], submission["output"]
    )
    assert intent.style == "documentary"
    assert intent.camera_action == "Static"
    assert intent.pace == "slow"
    assert intent.max_shots == 5

    legacy = parse_editing_intent(
        "make an edit",
        {"camera_style": "documentary"},
        OutputTarget(),
    )
    assert legacy.style == "documentary"


def test_page_exposes_advanced_preferences_and_accessibility_hooks(web):
    base_url, _service, _storage, _server = web
    status, _headers, body = _request(base_url, "/")
    page = body.decode("utf-8")

    assert status == 200
    for control_id in ("camera-action", "pace", "max-shots", "auth-token", "footer-note"):
        assert f'id="{control_id}"' in page
    assert "sessionStorage" in page
    assert "localStorage" not in page
    assert 'id="job-panel"' in page
    assert 'id="job-title"' in page
    assert 'tabindex="-1"' in page
    assert "候选已保存，不渲染" in page
    assert "审阅候选" in page
    assert "aria-label" in page
    assert 'currentJob.status === "DELIVERED"' in page
    assert "focusJobHeading" in page
    assert "timeoutMs" in page
    assert "timeoutMs: null" in page
    assert "审阅可能仍在进行" in page
    assert "reviewInFlight" in page
    assert "recoverReviewAfterNetworkError" in page
    assert "reviewButton.disabled = true" in page
    assert "contentLengthHeader === null" in page
    assert 'contentLengthHeader.trim() === ""' in page
    assert "terminalFocusJobId" not in page
    assert 'clear(byId("candidate-list"))' in page
    assert "当前审核选择候选" in page
    assert "plan_summaries" in page
    assert 'renderStatus === "PARTIAL"' in page
    assert "重试加载候选" in page
    assert "h2:focus-visible" in page
    assert 'id="discovery-title"' in page
    assert "REMOTE_BLOB_LIMIT_BYTES" in page
    assert "256 MB" in page


def _discovery_graph(asset_id: str):
    from agent360.spatial.graph import SpatialGraph

    return SpatialGraph(
        graph_id=f"graph_{asset_id}",
        graph_revision=1,
        asset_id=asset_id,
        source_asset_hash="a" * 64,
        time_map_version="time_v1",
        calibration_version="coord_v1",
        analysis_recipe_version="analysis_v1",
        created_at="2026-12-06T00:00:00Z",
    )


def test_discovery_pool_global_review_ids_scope_multi_asset_review(tmp_path):
    import time

    from agent360.job_executor import build_discovery_pool
    from agent360.runtime import JobService

    pool_a = build_discovery_pool(
        [
            {
                "candidate_id": "candidate_0001",
                "source_range_ns": [0, 400_000_000],
                "event": {"type": "visual_change"},
            }
        ],
        [],
        _discovery_graph("asset_a"),
        asset_id="asset_a",
    )
    pool_b = build_discovery_pool(
        [
            {
                "candidate_id": "candidate_0001",
                "source_range_ns": [0, 400_000_000],
                "event": {"type": "sensor_motion"},
            }
        ],
        [],
        _discovery_graph("asset_b"),
        asset_id="asset_b",
    )

    assert pool_a["asset_id"] == "asset_a"
    assert pool_a["candidates"][0]["asset_id"] == "asset_a"
    assert pool_a["candidates"][0]["review_id"] == "asset_a:candidate_0001"
    assert pool_b["candidates"][0]["review_id"] == "asset_b:candidate_0001"

    def executor(job, workspace, cancelled, report):
        workspace.mkdir(parents=True, exist_ok=True)
        pool_a_path = workspace / "a.json"
        pool_b_path = workspace / "b.json"
        pool_a_path.write_text(json.dumps(pool_a), encoding="utf-8")
        pool_b_path.write_text(json.dumps(pool_b), encoding="utf-8")
        return {
            "status": "DELIVERED",
            "artifacts": [
                ArtifactRef(
                    artifact_id="asset_a_pool",
                    kind="candidate_pool",
                    uri=str(pool_a_path),
                    status="AVAILABLE",
                ),
                ArtifactRef(
                    artifact_id="asset_b_pool",
                    kind="candidate_pool",
                    uri=str(pool_b_path),
                    status="AVAILABLE",
                ),
            ],
        }

    service = JobService(tmp_path / "runtime", executor)
    job = service.submit("/tmp/source", "discover", mode="discovery")
    for _ in range(100):
        if service.get_job(job.job_id).status == "DELIVERED":
            break
        time.sleep(0.01)
    result = service.review_candidates(
        job.job_id, {"asset_a:candidate_0001": "SELECTED"}
    )
    service.close()

    reviewed_a = json.loads((tmp_path / "runtime" / job.job_id / "a.json").read_text())
    reviewed_b = json.loads((tmp_path / "runtime" / job.job_id / "b.json").read_text())
    assert result["render_status"] == "NOT_REQUESTED"
    assert reviewed_a["candidates"][0]["status"] == "SELECTED"
    assert reviewed_b["candidates"][0]["status"] == "UNKNOWN"
    assert [value["candidate_id"] for value in reviewed_a["selected_highlights"]] == [
        "candidate_0001"
    ]
    assert reviewed_b["selected_highlights"] == []


def test_discovery_executor_uses_asset_ids_and_global_review_ids(tmp_path, monkeypatch):
    from test_edit_pipeline import _controlled_asset_pipeline

    from agent360.job_executor import execute_edit_job

    _controlled_asset_pipeline(
        tmp_path,
        monkeypatch,
        [[(0, 400_000_000)], [(0, 400_000_000)]],
    )
    job = JobManifest(
        job_id="job_discovery_multi",
        source_directory=str(tmp_path),
        task="discover",
        mode="discovery",
    )

    result = execute_edit_job(
        job,
        tmp_path / "workspace",
        lambda: False,
        lambda *args: None,
    )

    assert result["status"] == "DELIVERED"
    pools = [
        artifact for artifact in result["artifacts"] if artifact.kind == "candidate_pool"
    ]
    graphs = [
        artifact for artifact in result["artifacts"] if artifact.kind == "spatial_graph"
    ]
    assert {artifact.artifact_id for artifact in pools} == {
        "asset_0_pool",
        "asset_1_pool",
    }
    by_asset = {}
    for artifact in pools:
        payload = json.loads(Path(artifact.uri).read_text(encoding="utf-8"))
        candidate = payload["candidates"][0]
        by_asset[payload["asset_id"]] = (payload, candidate)
        assert candidate["asset_id"] == payload["asset_id"]
        assert candidate["review_id"] == f"{payload['asset_id']}:candidate_0001"
    assert set(by_asset) == {"asset_0", "asset_1"}

    graph_payloads = [
        json.loads(Path(artifact.uri).read_text(encoding="utf-8"))
        for artifact in graphs
    ]
    assert {payload["asset_id"] for payload in graph_payloads} == {"asset_0", "asset_1"}


def test_edit_review_http_uses_real_pipeline_and_refreshes_artifact(tmp_path, monkeypatch):
    import hashlib
    import time

    from test_edit_pipeline import _controlled_asset_pipeline

    from agent360.job_executor import execute_edit_job
    from agent360.runtime import JobService

    _controlled_asset_pipeline(
        tmp_path,
        monkeypatch,
        [[(0, 400_000_000), (600_000_000, 1_000_000_000)]],
    )
    service = JobService(tmp_path / "runtime", execute_edit_job)
    server = create_server("127.0.0.1", 0, tmp_path / "runtime", service=service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        status, _headers, body = _request(
            base_url,
            "/api/jobs",
            method="POST",
            payload={
                "source_directory": str(tmp_path),
                "task": "Static highlight",
                "preferences": {"max_shots": "1"},
                "output": {"target_duration_seconds": 1},
            },
        )
        assert status == 202
        job_id = json.loads(body)["job_id"]

        job = {}
        for _ in range(300):
            status, _headers, body = _request(base_url, f"/api/jobs/{job_id}")
            assert status == 200
            job = json.loads(body)
            if job["status"] in {"DELIVERED", "PARTIAL", "FAILED"}:
                break
            time.sleep(0.1)
        assert job["status"] == "DELIVERED", job

        initial_reel = next(
            artifact
            for artifact in job["artifacts"]
            if artifact["artifact_id"] == "highlight_reel"
        )
        initial_uri = initial_reel["uri"]
        status, _headers, initial_content = _request(
            base_url,
            f"/api/jobs/{job_id}/artifacts/highlight_reel/content",
            timeout=60,
        )
        assert status == 200
        assert initial_content

        status, _headers, body = _request(base_url, f"/api/jobs/{job_id}/candidates")
        assert status == 200
        candidate_payload = json.loads(body)
        candidates = candidate_payload["candidates"]
        summaries = candidate_payload["plan_summaries"]
        assert summaries
        assert {summary["camera_action"] for summary in summaries} >= {
            "Static",
            "Follow",
            "Reveal",
        }
        assert any(
            summary["selected"] and summary["recommendation_reason"]
            for summary in summaries
        )
        candidate_review_ids = {candidate["review_id"] for candidate in candidates}
        assert {summary["review_id"] for summary in summaries} <= candidate_review_ids
        assert all(summary["review_id"] for summary in summaries)
        selected = [candidate for candidate in candidates if candidate.get("status") == "SELECTED"]
        alternative = [
            candidate
            for candidate in candidates
            if candidate.get("status") != "SELECTED" and candidate.get("review_id")
        ]
        assert selected and alternative, candidates
        decisions = {
            selected[0]["review_id"]: "REJECTED",
            alternative[0]["review_id"]: "SELECTED",
        }

        status, _headers, body = _request(
            base_url,
            f"/api/jobs/{job_id}/review",
            method="POST",
            payload={"decisions": decisions},
            timeout=180,
        )
        report = json.loads(body)
        assert status == 200, report
        assert report["render_status"] == "DELIVERED", report
        assert report["project_version"] == 2, report
        assert alternative[0]["candidate_id"] in report["selected_candidate_ids"]

        status, _headers, body = _request(base_url, f"/api/jobs/{job_id}")
        reviewed_job = json.loads(body)
        assert status == 200
        reviewed_reel = next(
            artifact
            for artifact in reviewed_job["artifacts"]
            if artifact["artifact_id"] == "highlight_reel"
        )
        assert reviewed_reel["uri"] != initial_uri
        assert reviewed_job["reviewed"] is True
        assert reviewed_job["stage_refs"]["reviewed"] == "true"

        status, _headers, reviewed_content = _request(
            base_url,
            f"/api/jobs/{job_id}/artifacts/highlight_reel/content",
            timeout=60,
        )
        assert status == 200
        assert hashlib.sha256(reviewed_content).digest() != hashlib.sha256(
            initial_content
        ).digest()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        service.close()


def test_remote_error_messages_redact_absolute_paths(web, monkeypatch):
    base_url, service, storage, server = web
    server.remote = True
    server.auth_required = True
    server.auth_token = "secret-token"
    server.bind_host = "127.0.0.1"
    auth = {"Authorization": "Bearer secret-token"}
    secret = storage / "private" / "artifact.mp4"

    job = service.submit("/tmp/source", "task")
    job.status = "FAILED"
    job.error = (
        f"failed while reading {secret} /Library/Vidovo/secret "
        f"/api/jobs/{job.job_id}"
    )
    status, _headers, body = _request(
        base_url, f"/api/jobs/{job.job_id}", headers=auth
    )
    payload = json.loads(body)
    assert status == 200
    assert str(storage) not in body.decode("utf-8")
    assert "<local-path>" in payload["error"]
    assert "/Library/Vidovo/secret" not in payload["error"]
    assert f"/api/jobs/{job.job_id}" in payload["error"]

    review_job = service.submit("/tmp/source", "task")
    review_job.status = "DELIVERED"

    def bad_submit(*args, **kwargs):
        raise ValueError(f"bad source {secret}")

    monkeypatch.setattr(service, "submit", bad_submit)
    status, _headers, body = _request(
        base_url,
        "/api/jobs",
        method="POST",
        payload=_valid_job_payload(),
        headers=auth,
    )
    assert status == 400
    assert str(storage) not in body.decode("utf-8")
    assert "<local-path>" in json.loads(body)["error"]

    monkeypatch.setattr(
        service,
        "review_candidates",
        lambda *args: (_ for _ in ()).throw(ValueError(f"conflict {secret}")),
    )
    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{review_job.job_id}/review",
        method="POST",
        payload={"decisions": {"candidate_a": "SELECTED"}},
        headers=auth,
    )
    assert status == 409
    assert str(storage) not in body.decode("utf-8")
    assert "<local-path>" in json.loads(body)["error"]

    monkeypatch.setattr(
        service,
        "review_candidates",
        lambda *args: (_ for _ in ()).throw(RuntimeError(f"boom {secret}")),
    )
    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{review_job.job_id}/review",
        method="POST",
        payload={"decisions": {"candidate_a": "SELECTED"}},
        headers=auth,
    )
    assert status == 500
    assert str(storage) not in body.decode("utf-8")
    assert json.loads(body)["error"] in {"internal server error", "<local-path>"}


def test_wildcard_binding_requires_public_host_allowlist(tmp_path, monkeypatch):
    service = FakeService(tmp_path / "runtime")

    with pytest.raises(ValueError, match="public_host"):
        create_server(
            "0.0.0.0",
            0,
            tmp_path / "runtime",
            service=service,
            allow_remote=True,
            auth_token="token",
        )

    created = {}

    class StubServer:
        def __init__(self, address, handler):
            created["address"] = address
            self.server_address = address
            self.daemon_threads = False
            self.service = None

        def server_close(self):
            return None

    monkeypatch.setattr("agent360.web_app.ThreadingHTTPServer", StubServer)
    server = create_server(
        "0.0.0.0",
        0,
        tmp_path / "runtime",
        service=service,
        allow_remote=True,
        auth_token="token",
        public_hosts=["example.test"],
    )
    assert server.public_hosts == {"example.test"}
    server.server_close()


def test_wildcard_public_host_allowlist_controls_host_header(web):
    base_url, _service, _storage, server = web
    port = server.server_address[1]
    server.remote = True
    server.auth_required = True
    server.auth_token = "secret-token"
    server.loopback = False
    server.bind_host = "0.0.0.0"
    server.public_hosts = {"example.test"}

    status, _headers, _body = _request(
        base_url, "/api/health", headers={"Host": f"example.test:{port}"}
    )
    assert status == 200

    status, _headers, _body = _request(
        base_url, "/api/health", headers={"Host": f"evil.test:{port}"}
    )
    assert status == 403

    status, _headers, _body = _request(
        base_url, "/api/health", headers={"Host": f"127.0.0.1:{port}"}
    )
    assert status == 403


def test_exact_remote_binding_allows_bind_and_loopback_hosts(web):
    base_url, _service, _storage, server = web
    port = server.server_address[1]
    server.remote = True
    server.auth_required = True
    server.auth_token = "secret-token"
    server.loopback = False
    server.bind_host = "192.168.1.10"
    server.public_hosts = set()

    status, _headers, _body = _request(
        base_url, "/api/health", headers={"Host": f"192.168.1.10:{port}"}
    )
    assert status == 200

    status, _headers, _body = _request(
        base_url, "/api/health", headers={"Host": f"127.0.0.1:{port}"}
    )
    assert status == 200

    status, _headers, _body = _request(
        base_url, "/api/health", headers={"Host": f"other.test:{port}"}
    )
    assert status == 403


def test_discovery_api_rejects_ambiguous_bare_candidate_id(tmp_path):
    import time

    from agent360.job_executor import build_discovery_pool
    from agent360.runtime import JobService

    pool_a = build_discovery_pool(
        [{"candidate_id": "candidate_0001", "source_range_ns": [0, 400_000_000], "event": {"type": "visual_change"}}],
        [],
        _discovery_graph("asset_a"),
        asset_id="asset_a",
    )
    pool_b = build_discovery_pool(
        [{"candidate_id": "candidate_0001", "source_range_ns": [0, 400_000_000], "event": {"type": "sensor_motion"}}],
        [],
        _discovery_graph("asset_b"),
        asset_id="asset_b",
    )

    def executor(job, workspace, cancelled, report):
        workspace.mkdir(parents=True, exist_ok=True)
        pool_a_path = workspace / "a.json"
        pool_b_path = workspace / "b.json"
        pool_a_path.write_text(json.dumps(pool_a), encoding="utf-8")
        pool_b_path.write_text(json.dumps(pool_b), encoding="utf-8")
        return {
            "status": "DELIVERED",
            "artifacts": [
                ArtifactRef(artifact_id="asset_a_pool", kind="candidate_pool", uri=str(pool_a_path), status="AVAILABLE"),
                ArtifactRef(artifact_id="asset_b_pool", kind="candidate_pool", uri=str(pool_b_path), status="AVAILABLE"),
            ],
        }

    service = JobService(tmp_path / "runtime", executor)
    server = create_server("127.0.0.1", 0, tmp_path / "runtime", service=service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        status, _headers, body = _request(
            base_url,
            "/api/jobs",
            method="POST",
            payload={
                "source_directory": "/tmp/source",
                "task": "discover",
                "mode": "discovery",
            },
        )
        assert status == 202
        job_id = json.loads(body)["job_id"]
        for _ in range(100):
            status, _headers, body = _request(base_url, f"/api/jobs/{job_id}")
            job = json.loads(body)
            if job["status"] == "DELIVERED":
                break
            time.sleep(0.01)
        assert job["status"] == "DELIVERED"

        status, _headers, body = _request(
            base_url,
            f"/api/jobs/{job_id}/review",
            method="POST",
            payload={"decisions": {"candidate_0001": "SELECTED"}},
        )
        assert status == 409
        assert "asset_id:candidate_id" in json.loads(body)["error"]

        status, _headers, body = _request(
            base_url,
            f"/api/jobs/{job_id}/review",
            method="POST",
            payload={"decisions": {"asset_a:candidate_0001": "SELECTED"}},
        )
        assert status == 200
        reviewed_a = json.loads((tmp_path / "runtime" / job_id / "a.json").read_text())
        reviewed_b = json.loads((tmp_path / "runtime" / job_id / "b.json").read_text())
        assert reviewed_a["candidates"][0]["status"] == "SELECTED"
        assert reviewed_b["candidates"][0]["status"] == "UNKNOWN"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        service.close()


def test_review_lock_rejects_concurrent_duplicate_version(web, monkeypatch):
    import time

    base_url, service, _storage, _server = web
    job_id = _submit(base_url)
    _deliver(base_url, job_id)
    job = service.jobs[job_id]

    def slow_review(job_id, decisions):
        time.sleep(0.4)
        job.stage_refs["reviewed"] = "true"
        return {"status": "DELIVERED", "render_status": "DELIVERED"}

    monkeypatch.setattr(service, "review_candidates", slow_review)
    first_result = []

    def first_request():
        first_result.append(
            _request(
                base_url,
                f"/api/jobs/{job_id}/review",
                method="POST",
                payload={"decisions": {"candidate_a": "SELECTED"}},
                timeout=5,
            )
        )

    thread = threading.Thread(target=first_request)
    thread.start()
    time.sleep(0.15)
    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/review",
        method="POST",
        payload={"decisions": {"candidate_a": "SELECTED"}},
        timeout=5,
    )
    thread.join(timeout=5)

    assert status == 409
    assert "already in progress" in json.loads(body)["error"]
    assert first_result[0][0] == 200


def test_edit_review_rejects_ambiguous_bare_candidate_across_pools(web):
    base_url, service, _storage, _server = web
    job_id = _submit(base_url, mode="edit")
    _deliver(base_url, job_id)
    job = service.jobs[job_id]
    workspace = Path(job.stage_refs["workspace"])
    for asset_id in ("asset_a", "asset_b"):
        pool_path = workspace / f"{asset_id}_pool.json"
        pool_path.write_text(
            json.dumps(
                {
                    "schema": "uep.candidate-pool/1",
                    "asset_id": asset_id,
                    "candidates": [
                        {
                            "candidate_id": "candidate_0001",
                            "review_id": f"{asset_id}:candidate_0001",
                            "status": "UNVERIFIED",
                            "source_range_ns": [0, 100],
                        }
                    ],
                    "selected_highlights": [],
                }
            ),
            encoding="utf-8",
        )
        job.artifacts.append(
            ArtifactRef(
                artifact_id=f"{asset_id}_pool",
                kind="candidate_pool",
                uri=str(pool_path),
                status="AVAILABLE",
            )
        )

    status, _headers, body = _request(
        base_url,
        f"/api/jobs/{job_id}/review",
        method="POST",
        payload={"decisions": {"candidate_0001": "SELECTED"}},
    )
    assert status == 409
    assert "asset_id:candidate_id" in json.loads(body)["error"]

    single_job_id = _submit(base_url, mode="edit")
    _deliver(base_url, single_job_id)
    status, _headers, _body = _request(
        base_url,
        f"/api/jobs/{single_job_id}/review",
        method="POST",
        payload={"decisions": {"candidate_a": "SELECTED"}},
    )
    assert status == 200


def test_loopback_host_resolution_requires_all_addresses_loopback(monkeypatch):
    import socket

    from agent360.web_app import _is_loopback_host

    assert _is_loopback_host("127.0.0.1")
    assert _is_loopback_host("localhost")

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [
            (2, 1, 6, "", ("127.0.0.1", 0)),
            (2, 1, 6, "", ("192.168.1.2", 0)),
        ],
    )
    assert not _is_loopback_host("mixed.local")

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: (_ for _ in ()).throw(socket.gaierror("no")),
    )
    assert not _is_loopback_host("missing.local")


def test_serve_prints_public_host_for_wildcard_binding(tmp_path, monkeypatch, capsys):
    class StubServer:
        def __init__(self):
            self.server_address = ("0.0.0.0", 4321)
            self.remote = True
            self.bind_host = "0.0.0.0"
            self.public_host_order = ["studio.local"]
            self.owns_service = False
            self.service = None

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            return None

    monkeypatch.setattr("agent360.web_app.create_server", lambda *args, **kwargs: StubServer())
    serve(
        "0.0.0.0",
        0,
        tmp_path,
        allow_remote=True,
        auth_token="token",
        public_hosts=["studio.local"],
    )

    output = capsys.readouterr().out
    assert "http://studio.local:4321" in output
    assert "http://0.0.0.0" not in output
