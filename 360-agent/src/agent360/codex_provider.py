from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from pydantic import ValidationError

from agent360.spatial.active import ActivePerceptionDecision, ActivePerceptionTask
from uep.vlm import CloudSubmission, VLMJudgment, VLMTask


class CodexProviderError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        cloud_submission: CloudSubmission = "NOT_ATTEMPTED",
        receipt: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.cloud_submission = cloud_submission
        self.receipt = receipt


@dataclass(frozen=True)
class CodexCLIConfig:
    provider: str
    model: str
    frame_only: bool
    allow_cloud: bool = False
    executable: str = "codex"
    timeout_seconds: float = 120.0

    def __post_init__(self) -> None:
        if not self.provider.strip() or not self.model.strip() or not self.executable.strip():
            raise ValueError("provider, model, and executable must be non-empty")
        if not self.frame_only:
            raise ValueError("Codex CLI provider requires frame_only=True")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")

    @property
    def name(self) -> str:
        return f"codex-cli/{self.provider}"


@dataclass(frozen=True)
class CodexCLIResult:
    payload: dict[str, Any]
    receipt: dict[str, Any]


_VLM_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["event_type", "narrative_role", "rationale", "scores"],
    "properties": {
        "event_type": {"type": "string"},
        "narrative_role": {"type": "string"},
        "rationale": {"type": "string"},
        "scores": {
            "type": "object",
            "properties": {"confidence": {"type": "number", "minimum": 0, "maximum": 1}},
            "required": ["confidence"],
            "additionalProperties": {"type": "number"},
        },
    },
}

_ACTIVE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["action", "confidence", "judgment", "rationale", "viewport_request"],
    "properties": {
        "action": {"type": "string", "enum": ["stop", "request_more", "abstain"]},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        "judgment": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "rationale": {"type": "string"},
        "viewport_request": {
            "anyOf": [
                {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "direction_xyz": {
                            "anyOf": [
                                {
                                    "type": "array",
                                    "items": {"type": "number"},
                                    "minItems": 3,
                                    "maxItems": 3,
                                },
                                {"type": "null"},
                            ]
                        },
                        "media_times_ns": {
                            "anyOf": [
                                {"type": "array", "items": {"type": "integer", "minimum": 0}},
                                {"type": "null"},
                            ]
                        },
                        "reason": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                    },
                    "required": ["direction_xyz", "media_times_ns", "reason"],
                },
                {"type": "null"},
            ]
        },
    },
}


def _sanitize_error(value: object) -> str:
    text = str(value or "Unknown provider error")
    text = re.sub(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [REDACTED]", text)
    text = re.sub(
        r"(?i)\b(api[_-]?key|access[_-]?token|authorization|token|secret|password)"
        r"(\s*[=:]\s*)([^\s,;]+)",
        r"\1\2[REDACTED]",
        text,
    )
    text = re.sub(
        r"(?i)\b([A-Z0-9_]*(?:API[_-]?KEY|ACCESS[_-]?TOKEN|AUTH[_-]?TOKEN|SECRET|PASSWORD)[A-Z0-9_]*)"
        r"(\s*[=:]\s*)([^\s,;]+)",
        r"\1\2[REDACTED]",
        text,
    )
    text = re.sub(r"\bsk-[A-Za-z0-9_-]+\b", "[REDACTED]", text)
    return " ".join(text.split())[:500]


def _image_receipt(path: Path) -> dict[str, str]:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return {"path": str(path), "sha256": digest.hexdigest()}


class CodexCLIJSONRunner:
    def __init__(
        self,
        config: CodexCLIConfig,
        *,
        subprocess_runner: Callable[..., subprocess.CompletedProcess] = subprocess.run,
        receipt_path: str | Path | None = None,
    ) -> None:
        self.config = config
        self.subprocess_runner = subprocess_runner
        self.receipt_path = Path(receipt_path) if receipt_path is not None else None

    def _write_receipt(self, receipt: dict[str, Any]) -> None:
        if self.receipt_path is not None:
            self.receipt_path.parent.mkdir(parents=True, exist_ok=True)
            self.receipt_path.write_text(
                json.dumps(receipt, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )

    def _receipt(
        self,
        *,
        protocol: str,
        evidence_refs: Sequence[str],
        image_paths: Sequence[Path],
        started: float,
        cloud_submission: CloudSubmission,
        status: str,
        error: str | None = None,
        usage: dict[str, Any] | None = None,
        response: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        receipt = {
            "schema": "vidovo.codex-cli-provider-receipt/1",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "protocol": protocol,
            "provider": self.config.provider,
            "model": self.config.model,
            "frame_only": self.config.frame_only,
            "status": status,
            "cloud_used": cloud_submission in ("ATTEMPTED", "CONFIRMED", "UNKNOWN"),
            "cloud_submission": cloud_submission,
            "evidence_refs": list(evidence_refs),
            "images": [_image_receipt(path) for path in image_paths],
            "latency_seconds": time.monotonic() - started,
            "usage": usage,
        }
        if error is not None:
            receipt["error"] = _sanitize_error(error)
        if response is not None:
            receipt["response"] = response
        return receipt

    def _failure(
        self,
        message: str,
        *,
        cloud_submission: CloudSubmission,
        protocol: str,
        evidence_refs: Sequence[str],
        image_paths: Sequence[Path],
        started: float,
        usage: dict[str, Any] | None = None,
    ) -> CodexProviderError:
        receipt = self._receipt(
            protocol=protocol,
            evidence_refs=evidence_refs,
            image_paths=image_paths,
            started=started,
            cloud_submission=cloud_submission,
            status="FAILED",
            error=message,
            usage=usage,
        )
        self._write_receipt(receipt)
        return CodexProviderError(
            message, cloud_submission=cloud_submission, receipt=receipt
        )

    def record_failure(
        self, receipt: dict[str, Any], message: str
    ) -> dict[str, Any]:
        failed = {
            **receipt,
            "status": "FAILED",
            "cloud_used": receipt.get("cloud_submission") in ("ATTEMPTED", "CONFIRMED", "UNKNOWN"),
            "error": _sanitize_error(message),
        }
        self._write_receipt(failed)
        return failed

    def run(
        self,
        *,
        prompt: str,
        schema: dict[str, Any],
        images: Sequence[str | Path],
        evidence_refs: Sequence[str],
        protocol: str,
    ) -> CodexCLIResult:
        image_paths = [Path(image).expanduser().resolve() for image in images]
        started = time.monotonic()
        if not self.config.allow_cloud:
            raise self._failure(
                "Cloud evidence submission is disabled",
                cloud_submission="NOT_ATTEMPTED",
                protocol=protocol,
                evidence_refs=evidence_refs,
                image_paths=image_paths,
                started=started,
            )
        try:
            with tempfile.TemporaryDirectory(prefix="vidovo-codex-") as temp_dir:
                cwd = Path(temp_dir)
                schema_path = cwd / "output-schema.json"
                schema_path.write_text(json.dumps(schema), encoding="utf-8")
                argv = [
                    self.config.executable,
                    "exec",
                    "--ephemeral",
                    "--skip-git-repo-check",
                    "-s",
                    "read-only",
                    "--json",
                    "--output-schema",
                    str(schema_path),
                    "-m",
                    self.config.model,
                    "-c",
                    f'model_provider="{self.config.provider}"',
                ]
                for image_path in image_paths:
                    argv.extend(["-i", str(image_path)])
                argv.append("-")
                completed = self.subprocess_runner(
                    argv,
                    input=prompt,
                    text=True,
                    capture_output=True,
                    cwd=str(cwd),
                    timeout=self.config.timeout_seconds,
                )
        except subprocess.TimeoutExpired as exc:
            raise self._failure(
                f"Codex CLI timed out after {self.config.timeout_seconds:g} seconds",
                cloud_submission="ATTEMPTED",
                protocol=protocol,
                evidence_refs=evidence_refs,
                image_paths=image_paths,
                started=started,
            ) from exc
        except OSError as exc:
            raise self._failure(
                f"Unable to execute Codex CLI: {_sanitize_error(exc)}",
                cloud_submission="NOT_ATTEMPTED",
                protocol=protocol,
                evidence_refs=evidence_refs,
                image_paths=image_paths,
                started=started,
            ) from exc

        agent_messages, usage, provider_error = self._parse_events(completed.stdout)
        if provider_error:
            raise self._failure(
                f"Codex CLI provider error: {_sanitize_error(provider_error)}",
                cloud_submission="ATTEMPTED",
                protocol=protocol,
                evidence_refs=evidence_refs,
                image_paths=image_paths,
                started=started,
                usage=usage,
            )
        if completed.returncode != 0:
            detail = _sanitize_error(completed.stderr) if completed.stderr.strip() else "No error detail returned"
            raise self._failure(
                f"Codex CLI failed with exit code {completed.returncode}: {detail}",
                cloud_submission="ATTEMPTED",
                protocol=protocol,
                evidence_refs=evidence_refs,
                image_paths=image_paths,
                started=started,
                usage=usage,
            )
        if not agent_messages:
            raise self._failure(
                "Codex CLI completed without an agent message",
                cloud_submission="ATTEMPTED",
                protocol=protocol,
                evidence_refs=evidence_refs,
                image_paths=image_paths,
                started=started,
                usage=usage,
            )
        try:
            payload = json.loads(agent_messages[-1])
        except (json.JSONDecodeError, TypeError) as exc:
            raise self._failure(
                "Malformed Codex CLI agent message: expected a JSON object",
                cloud_submission="ATTEMPTED",
                protocol=protocol,
                evidence_refs=evidence_refs,
                image_paths=image_paths,
                started=started,
                usage=usage,
            ) from exc
        if not isinstance(payload, dict):
            raise self._failure(
                "Malformed Codex CLI agent message: expected a JSON object",
                cloud_submission="ATTEMPTED",
                protocol=protocol,
                evidence_refs=evidence_refs,
                image_paths=image_paths,
                started=started,
                usage=usage,
            )

        receipt = self._receipt(
            protocol=protocol,
            evidence_refs=evidence_refs,
            image_paths=image_paths,
            started=started,
            cloud_submission="ATTEMPTED",
            status="SUCCESS",
            usage=usage,
            response=payload,
        )
        self._write_receipt(receipt)
        return CodexCLIResult(payload=payload, receipt=receipt)

    @staticmethod
    def _parse_events(stdout: str) -> tuple[list[str], dict[str, Any] | None, str | None]:
        agent_messages = []
        usage = None
        provider_error = None
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            event_type = event.get("type")
            if event_type == "item.completed":
                item = event.get("item", {})
                if isinstance(item, dict) and item.get("type") == "agent_message":
                    agent_messages.append(item.get("text"))
            elif event_type == "turn.completed":
                reported_usage = event.get("usage")
                if isinstance(reported_usage, dict):
                    usage = reported_usage
            elif event_type == "turn.failed":
                error = event.get("error", {})
                provider_error = error.get("message") if isinstance(error, dict) else str(error)
            elif event_type == "error":
                provider_error = str(event.get("message", "Provider reported an error"))
        return agent_messages, usage, provider_error


class CodexCLIVLMProvider:
    execution_location = "cloud"

    def __init__(self, runner: CodexCLIJSONRunner) -> None:
        self.runner = runner
        self.name = runner.config.name

    def analyze(self, task: VLMTask) -> VLMJudgment:
        if not self.runner.config.allow_cloud:
            return self._blocked(task, "Cloud evidence submission is disabled; no provider call was made")
        if task.evidence_kind != "frames":
            return self._blocked(task, "Codex CLI provider accepts derived frames only")
        prompt = "\n".join([
            "Analyze only the attached derived viewport frame(s). Do not use tools or access other files.",
            "Do not infer identity or unobserved events. This is an unverified model judgment.",
            json.dumps({
                "task_type": task.task_type,
                "candidate_id": task.candidate_id,
                "asset_id": task.asset_id,
                "source_range_ns": task.source_range_ns,
            }),
            "Return only JSON matching the supplied schema. scores.confidence must be between 0 and 1.",
        ])
        try:
            result = self.runner.run(
                prompt=prompt,
                schema=_VLM_SCHEMA,
                images=task.evidence_refs,
                evidence_refs=task.evidence_refs,
                protocol="uep.vlm",
            )
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                model=self.runner.config.model,
                status="UNVERIFIED",
                event_type=result.payload["event_type"],
                narrative_role=result.payload["narrative_role"],
                rationale=result.payload["rationale"],
                scores=result.payload["scores"],
                evidence_refs=task.evidence_refs,
                cloud_used=True,
                cloud_submission="ATTEMPTED",
                cost_usd=None,
            )
        except CodexProviderError as exc:
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                model=self.runner.config.model,
                status="FAILED",
                evidence_refs=task.evidence_refs,
                cloud_used=exc.cloud_submission in ("ATTEMPTED", "CONFIRMED", "UNKNOWN"),
                cloud_submission=exc.cloud_submission,
                error=_sanitize_error(exc),
                cost_usd=None,
            )
        except (KeyError, TypeError, ValidationError) as exc:
            error = "Malformed Codex CLI response for the VLM contract"
            receipt = (
                self.runner.record_failure(result.receipt, error)
                if "result" in locals()
                else None
            )
            return VLMJudgment(
                candidate_id=task.candidate_id,
                provider=self.name,
                model=self.runner.config.model,
                status="FAILED",
                evidence_refs=task.evidence_refs,
                cloud_used=True,
                cloud_submission="ATTEMPTED",
                error=error,
                cost_usd=None,
            )

    def _blocked(self, task: VLMTask, error: str) -> VLMJudgment:
        return VLMJudgment(
            candidate_id=task.candidate_id,
            provider=self.name,
            model=self.runner.config.model,
            status="BLOCKED",
            evidence_refs=task.evidence_refs,
            cloud_used=False,
            cloud_submission="NOT_ATTEMPTED",
            error=error,
            cost_usd=None,
        )


class CodexCLIActiveProvider:
    execution_location = "cloud"

    def __init__(self, runner: CodexCLIJSONRunner, *, objective: str | None = None) -> None:
        self.runner = runner
        self.name = runner.config.name
        self.objective = objective or "Determine the visible subject and event semantics for this candidate."

    def analyze(self, task: ActivePerceptionTask, evidence: list[str]) -> ActivePerceptionDecision:
        if not self.runner.config.allow_cloud:
            return ActivePerceptionDecision(
                action="abstain",
                confidence=0,
                rationale="Cloud evidence submission is disabled; no provider call was made.",
            )
        if task.evidence_kind != "frames":
            return ActivePerceptionDecision(
                action="abstain",
                confidence=0,
                rationale="Codex CLI active perception accepts derived frames only.",
            )
        prompt = "\n".join([
            "Use only the attached derived viewport frame(s). Do not use tools or access other files.",
            "Choose stop only when the current evidence supports a specific judgment.",
            "Choose request_more when a concrete additional viewport or media time could resolve the uncertainty.",
            "Choose abstain when evidence is absent or cannot support a judgment and no useful request can be identified.",
            "Do not choose an action from the candidate or asset identifiers.",
            json.dumps({
                "candidate_id": task.candidate_id,
                "asset_id": task.asset_id,
                "objective": self.objective,
                "attached_frame_count": len(evidence),
            }),
            "Return only JSON matching the supplied schema.",
        ])
        result = self.runner.run(
            prompt=prompt,
            schema=_ACTIVE_SCHEMA,
            images=evidence,
            evidence_refs=list(evidence),
            protocol="agent360.active-perception",
        )
        try:
            return ActivePerceptionDecision.model_validate(result.payload)
        except ValidationError as exc:
            message = "Malformed Codex CLI response for the active-perception contract"
            receipt = (
                self.runner.record_failure(result.receipt, message)
                if result is not None
                else None
            )
            raise CodexProviderError(
                message,
                cloud_submission=result.receipt["cloud_submission"],
                receipt=receipt,
            ) from exc
