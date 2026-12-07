import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from agent360.codex_provider import (
    CodexCLIActiveProvider,
    CodexCLIConfig,
    CodexCLIJSONRunner,
    CodexCLIVLMProvider,
    CodexProviderError,
)
from agent360.spatial.active import ActivePerceptionDecision, ActivePerceptionTask
from uep.vlm import VLMTask


class FakeSubprocess:
    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def completed(payload=None, *, returncode=0, stderr="", usage=None, raw_stdout=None):
    if raw_stdout is None:
        lines = []
        if payload is not None:
            lines.append(json.dumps({
                "type": "item.completed",
                "item": {"type": "agent_message", "text": json.dumps(payload)},
            }))
        lines.append(json.dumps({
            "type": "turn.completed",
            "usage": usage or {"input_tokens": 11, "output_tokens": 7},
        }))
        raw_stdout = "\n".join(lines)
    return subprocess.CompletedProcess([], returncode, raw_stdout, stderr)


def config(**overrides):
    values = {
        "provider": "openai",
        "model": "gpt-6.2-sol",
        "frame_only": True,
        "allow_cloud": True,
        "executable": "/test/codex",
        "timeout_seconds": 12.5,
    }
    values.update(overrides)
    return CodexCLIConfig(**values)


def frame(tmp_path):
    path = tmp_path / "viewport.jpg"
    path.write_bytes(b"derived-frame")
    return path


def vlm_task(path):
    return VLMTask(
        task_type="event_semantics",
        candidate_id="candidate_001",
        asset_id="asset_001",
        source_range_ns=[0, 1_000_000_000],
        evidence_refs=[str(path)],
        evidence_kind="frames",
        requires_cloud=True,
    )


def active_task(path):
    return ActivePerceptionTask(
        candidate_id="candidate_001",
        asset_id="asset_001",
        evidence_refs=[str(path)],
    )


def run_json(runner, path):
    return runner.run(
        prompt="Analyze the frame",
        schema={"type": "object"},
        images=[path],
        evidence_refs=[str(path)],
        protocol="test",
    )


def test_error_sanitizer_redacts_prefixed_environment_keys():
    from agent360.codex_provider import _sanitize_error

    sanitized = _sanitize_error(
        "failed OPENAI_API_KEY=abc123 ANTHROPIC_API_KEY=def456 sk-live789"
    )

    assert "abc123" not in sanitized
    assert "def456" not in sanitized
    assert "sk-live789" not in sanitized
    assert sanitized.count("[REDACTED]") >= 3


def test_command_uses_isolated_cwd_schema_images_stdin_and_usage(tmp_path):
    path = frame(tmp_path)
    fake = FakeSubprocess(completed({"ok": True}, usage={"input_tokens": 23, "output_tokens": 5}))
    receipt_path = tmp_path / "receipt.json"
    runner = CodexCLIJSONRunner(config(), subprocess_runner=fake, receipt_path=receipt_path)

    result = run_json(runner, path)

    argv, kwargs = fake.calls[0]
    assert argv[:2] == ["/test/codex", "exec"]
    assert "--ephemeral" in argv
    assert "--skip-git-repo-check" in argv
    assert argv[argv.index("-s") + 1] == "read-only"
    assert "--json" in argv
    assert argv[argv.index("-m") + 1] == "gpt-6.2-sol"
    assert 'model_provider="openai"' in argv
    assert argv[argv.index("-i") + 1] == str(path.resolve())
    assert argv[-1] == "-"
    assert kwargs["input"] == "Analyze the frame"
    assert kwargs["timeout"] == 12.5
    assert kwargs["cwd"] != str(Path.cwd())
    schema_path = Path(argv[argv.index("--output-schema") + 1])
    assert schema_path.parent == Path(kwargs["cwd"])
    assert not schema_path.exists()
    assert result.payload == {"ok": True}
    assert result.receipt["usage"] == {"input_tokens": 23, "output_tokens": 5}
    assert result.receipt["latency_seconds"] >= 0
    assert result.receipt["evidence_refs"] == [str(path)]
    assert result.receipt["images"][0]["sha256"] == hashlib.sha256(b"derived-frame").hexdigest()
    assert "cost_usd" not in result.receipt
    assert json.loads(receipt_path.read_text()) == result.receipt


def test_vlm_adapter_returns_unverified_judgment_and_preserves_evidence(tmp_path):
    path = frame(tmp_path)
    payload = {
        "event_type": "road_event",
        "narrative_role": "subject",
        "rationale": "A person is visible.",
        "scores": {"confidence": 0.82},
    }
    fake = FakeSubprocess(completed(payload))
    provider = CodexCLIVLMProvider(CodexCLIJSONRunner(config(), subprocess_runner=fake))

    judgment = provider.analyze(vlm_task(path))

    assert judgment.status == "UNVERIFIED"
    assert judgment.provider == "codex-cli/openai"
    assert judgment.model == "gpt-6.2-sol"
    assert judgment.event_type == "road_event"
    assert judgment.narrative_role == "subject"
    assert judgment.scores == {"confidence": 0.82}
    assert judgment.evidence_refs == [str(path)]
    assert judgment.cloud_used is True
    assert judgment.cloud_submission == "ATTEMPTED"
    assert judgment.cost_usd is None


def test_active_adapter_returns_stop_decision(tmp_path):
    path = frame(tmp_path)
    payload = {
        "action": "stop",
        "confidence": 0.91,
        "judgment": "helmeted person visible",
        "rationale": "The subject is clear.",
        "viewport_request": None,
    }
    fake = FakeSubprocess(completed(payload))
    provider = CodexCLIActiveProvider(CodexCLIJSONRunner(config(), subprocess_runner=fake))

    decision = provider.analyze(active_task(path), [str(path)])

    assert isinstance(decision, ActivePerceptionDecision)
    assert decision.action == "stop"
    assert decision.confidence == 0.91
    assert decision.judgment == "helmeted person visible"
    assert decision.viewport_request is None


@pytest.mark.parametrize(
    "payload, expected_action",
    [
        ({
            "action": "request_more",
            "confidence": 0.44,
            "judgment": None,
            "rationale": "A second temporal view is needed.",
            "viewport_request": {"media_times_ns": [1_000_000_000]},
        }, "request_more"),
        ({
            "action": "abstain",
            "confidence": 0.05,
            "judgment": None,
            "rationale": "No frame is available.",
            "viewport_request": None,
        }, "abstain"),
    ],
)
def test_active_adapter_returns_request_more_and_abstain(tmp_path, payload, expected_action):
    path = frame(tmp_path)
    fake = FakeSubprocess(completed(payload))
    provider = CodexCLIActiveProvider(CodexCLIJSONRunner(config(), subprocess_runner=fake))

    decision = provider.analyze(active_task(path), [str(path)])

    assert decision.action == expected_action
    assert decision.rationale == payload["rationale"]
    assert decision.viewport_request == payload["viewport_request"]


def test_active_viewport_schema_is_strict_json_schema_compatible(tmp_path):
    path = frame(tmp_path)
    captured = {}

    def schema_capturing_runner(argv, **kwargs):
        schema_path = Path(argv[argv.index("--output-schema") + 1])
        captured["schema"] = json.loads(schema_path.read_text())
        return completed({
            "action": "stop",
            "confidence": 0.9,
            "judgment": "visible",
            "rationale": "Clear evidence.",
            "viewport_request": None,
        })

    provider = CodexCLIActiveProvider(CodexCLIJSONRunner(config(), subprocess_runner=schema_capturing_runner))
    provider.analyze(active_task(path), [str(path)])

    viewport_schema = captured["schema"]["properties"]["viewport_request"]["anyOf"][0]
    assert set(viewport_schema["required"]) == set(viewport_schema["properties"])


def test_active_receipt_uses_current_iteration_evidence(tmp_path):
    first = frame(tmp_path)
    second = tmp_path / "second.jpg"
    second.write_bytes(b"second-derived-frame")
    payload = {
        "action": "stop",
        "confidence": 0.8,
        "judgment": "resolved",
        "rationale": "Both views are sufficient.",
        "viewport_request": None,
    }
    fake = FakeSubprocess(completed(payload))
    receipt_path = tmp_path / "active-receipt.json"
    runner = CodexCLIJSONRunner(config(), subprocess_runner=fake, receipt_path=receipt_path)
    provider = CodexCLIActiveProvider(runner)

    provider.analyze(active_task(first), [str(first), str(second)])

    argv, _ = fake.calls[0]
    assert argv[argv.index("-i") + 1] == str(first.resolve())
    assert str(second.resolve()) in argv
    receipt = json.loads(receipt_path.read_text())
    assert receipt["evidence_refs"] == [str(first), str(second)]
    assert len(receipt["images"]) == 2


def test_cloud_disabled_vlm_does_not_invoke_subprocess(tmp_path):
    path = frame(tmp_path)
    fake = FakeSubprocess()
    provider = CodexCLIVLMProvider(CodexCLIJSONRunner(config(allow_cloud=False), subprocess_runner=fake))

    judgment = provider.analyze(vlm_task(path))

    assert judgment.status == "BLOCKED"
    assert judgment.cloud_used is False
    assert judgment.cloud_submission == "NOT_ATTEMPTED"
    assert judgment.evidence_refs == [str(path)]
    assert fake.calls == []


def test_cloud_disabled_active_abstains_without_invoking_subprocess(tmp_path):
    path = frame(tmp_path)
    fake = FakeSubprocess()
    provider = CodexCLIActiveProvider(CodexCLIJSONRunner(config(allow_cloud=False), subprocess_runner=fake))

    decision = provider.analyze(active_task(path), [str(path)])

    assert decision.action == "abstain"
    assert decision.confidence == 0
    assert "disabled" in decision.rationale
    assert fake.calls == []


def test_frame_only_policy_is_mandatory():
    with pytest.raises(TypeError):
        CodexCLIConfig(provider="openai", model="gpt-6.2-sol")
    with pytest.raises(ValueError, match="frame_only"):
        config(frame_only=False)


def test_non_frame_vlm_evidence_is_blocked_without_subprocess(tmp_path):
    path = frame(tmp_path)
    fake = FakeSubprocess()
    provider = CodexCLIVLMProvider(CodexCLIJSONRunner(config(), subprocess_runner=fake))
    task = vlm_task(path).model_copy(update={"evidence_kind": "original_video"})

    judgment = provider.analyze(task)

    assert judgment.status == "BLOCKED"
    assert "frames" in judgment.error
    assert fake.calls == []


def test_malformed_agent_message_is_a_sanitized_provider_error(tmp_path):
    path = frame(tmp_path)
    raw = json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "not-json"}})
    fake = FakeSubprocess(completed(raw_stdout=raw))
    runner = CodexCLIJSONRunner(config(), subprocess_runner=fake)

    with pytest.raises(CodexProviderError, match="Malformed") as exc_info:
        run_json(runner, path)

    assert "not-json" not in str(exc_info.value)


def test_timeout_is_enforced_and_sanitized(tmp_path):
    path = frame(tmp_path)
    fake = FakeSubprocess(subprocess.TimeoutExpired(cmd="codex --api-key secret-value", timeout=12.5))
    runner = CodexCLIJSONRunner(config(), subprocess_runner=fake)

    with pytest.raises(CodexProviderError, match="timed out") as exc_info:
        run_json(runner, path)

    assert "secret-value" not in str(exc_info.value)
    assert fake.calls[0][1]["timeout"] == 12.5


def test_provider_error_is_redacted_and_vlm_returns_failed(tmp_path):
    path = frame(tmp_path)
    raw = "\n".join([
        json.dumps({"type": "error", "message": "api_key=sk-secret Authorization: Bearer bearer-secret"}),
        json.dumps({"type": "turn.failed", "error": {"message": "api_key=sk-secret Authorization: Bearer bearer-secret"}}),
    ])
    fake = FakeSubprocess(completed(raw_stdout=raw))
    provider = CodexCLIVLMProvider(CodexCLIJSONRunner(config(), subprocess_runner=fake))

    judgment = provider.analyze(vlm_task(path))

    assert judgment.status == "FAILED"
    assert judgment.cloud_used is True
    assert judgment.cloud_submission == "ATTEMPTED"
    assert "sk-secret" not in judgment.error
    assert "bearer-secret" not in judgment.error
    assert "[REDACTED]" in judgment.error


def test_active_provider_error_raises_without_raw_stderr(tmp_path):
    path = frame(tmp_path)
    fake = FakeSubprocess(completed(returncode=1, stderr="token=very-secret", raw_stdout=""))
    provider = CodexCLIActiveProvider(CodexCLIJSONRunner(config(), subprocess_runner=fake))

    with pytest.raises(CodexProviderError) as exc_info:
        provider.analyze(active_task(path), [str(path)])

    assert "very-secret" not in str(exc_info.value)
    assert "exit code 1" in str(exc_info.value)
    assert exc_info.value.cloud_submission == "ATTEMPTED"
    assert exc_info.value.receipt["cloud_submission"] == "ATTEMPTED"


@pytest.mark.parametrize(
    ("outcome", "allow_cloud", "expected_state"),
    [
        (None, False, "NOT_ATTEMPTED"),
        (OSError("codex executable missing"), True, "NOT_ATTEMPTED"),
        (subprocess.TimeoutExpired(cmd="codex", timeout=12.5), True, "ATTEMPTED"),
    ],
)
def test_prelaunch_and_timeout_errors_write_truthful_receipts(
    tmp_path, outcome, allow_cloud, expected_state
):
    path = frame(tmp_path)
    fake = FakeSubprocess(*( [] if outcome is None else [outcome] ))
    receipt_path = tmp_path / "failure-receipt.json"
    runner = CodexCLIJSONRunner(
        config(allow_cloud=allow_cloud), subprocess_runner=fake, receipt_path=receipt_path
    )

    with pytest.raises(CodexProviderError) as exc_info:
        run_json(runner, path)

    assert exc_info.value.cloud_submission == expected_state
    assert exc_info.value.receipt["cloud_submission"] == expected_state
    assert exc_info.value.receipt["cloud_used"] is (expected_state != "NOT_ATTEMPTED")
    assert json.loads(receipt_path.read_text())["cloud_submission"] == expected_state
    assert bool(fake.calls) is allow_cloud


def test_malformed_completed_response_is_confirmed_submitted_with_receipt(tmp_path):
    path = frame(tmp_path)
    raw = json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "not-json"}})
    receipt_path = tmp_path / "malformed-receipt.json"
    runner = CodexCLIJSONRunner(
        config(), subprocess_runner=FakeSubprocess(completed(raw_stdout=raw)), receipt_path=receipt_path
    )

    with pytest.raises(CodexProviderError) as exc_info:
        run_json(runner, path)

    assert exc_info.value.cloud_submission == "ATTEMPTED"
    assert json.loads(receipt_path.read_text())["cloud_submission"] == "ATTEMPTED"


def test_provider_error_is_confirmed_submitted_with_failure_receipt(tmp_path):
    path = frame(tmp_path)
    raw = json.dumps({"type": "error", "message": "provider rejected request"})
    receipt_path = tmp_path / "provider-error-receipt.json"
    runner = CodexCLIJSONRunner(
        config(), subprocess_runner=FakeSubprocess(completed(raw_stdout=raw)), receipt_path=receipt_path
    )

    with pytest.raises(CodexProviderError) as exc_info:
        run_json(runner, path)

    receipt = json.loads(receipt_path.read_text())
    assert exc_info.value.cloud_submission == "ATTEMPTED"
    assert receipt["status"] == "FAILED"
    assert receipt["cloud_submission"] == "ATTEMPTED"
    assert receipt["cloud_used"] is True


def test_vlm_schema_failure_retains_confirmation_and_updates_receipt(tmp_path):
    path = frame(tmp_path)
    payload = {
        "event_type": "road_event",
        "narrative_role": "subject",
        "rationale": "A person is visible.",
        "scores": "not-an-object",
    }
    receipt_path = tmp_path / "schema-failure-receipt.json"
    runner = CodexCLIJSONRunner(
        config(), subprocess_runner=FakeSubprocess(completed(payload)), receipt_path=receipt_path
    )
    provider = CodexCLIVLMProvider(runner)

    judgment = provider.analyze(vlm_task(path))

    receipt = json.loads(receipt_path.read_text())
    assert judgment.status == "FAILED"
    assert judgment.cloud_submission == "ATTEMPTED"
    assert judgment.cloud_used is True
    assert receipt["status"] == "FAILED"
    assert receipt["cloud_submission"] == "ATTEMPTED"


def test_active_schema_failure_retains_confirmation_and_updates_receipt(tmp_path):
    path = frame(tmp_path)
    payload = {
        "action": "invalid-action",
        "confidence": 0.8,
        "judgment": None,
        "rationale": "Invalid contract fixture.",
        "viewport_request": None,
    }
    receipt_path = tmp_path / "active-schema-failure-receipt.json"
    runner = CodexCLIJSONRunner(
        config(), subprocess_runner=FakeSubprocess(completed(payload)), receipt_path=receipt_path
    )
    provider = CodexCLIActiveProvider(runner)

    with pytest.raises(CodexProviderError) as exc_info:
        provider.analyze(active_task(path), [str(path)])

    receipt = json.loads(receipt_path.read_text())
    assert exc_info.value.cloud_submission == "ATTEMPTED"
    assert exc_info.value.receipt["status"] == "FAILED"
    assert receipt["status"] == "FAILED"
    assert receipt["cloud_submission"] == "ATTEMPTED"
