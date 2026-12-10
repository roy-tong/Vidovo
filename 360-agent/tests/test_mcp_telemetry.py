from __future__ import annotations

import asyncio

import pytest

from agent360.mcp_server import instrument_tool_calls


class FakeToolManager:
    async def call_tool(self, name, arguments, context=None, convert_result=False):
        if name == "boom":
            raise ValueError("bad")
        return {"name": name, "arguments": arguments}


class FakeServer:
    def __init__(self):
        self._tool_manager = FakeToolManager()


class FakeTelemetry:
    def __init__(self):
        self.events = []
        self.attempt = "att_" + "a" * 24

    def new_attempt_id(self):
        return self.attempt

    def emit(self, event_type, **kwargs):
        self.events.append((event_type, kwargs))
        return {"recorded": True}


def test_tool_call_emits_one_attempt():
    server = FakeServer()
    telemetry = FakeTelemetry()
    instrument_tool_calls(server, telemetry)
    result = asyncio.run(server._tool_manager.call_tool("inspect_media", {"x": 1}))
    assert result == {"name": "inspect_media", "arguments": {"x": 1}}
    assert [event for event, _ in telemetry.events] == [
        "capability.invoked", "capability.completed"]
    for _event, payload in telemetry.events:
        assert payload["attempt_id"] == telemetry.attempt
        assert payload["details"]["intent"] == "inspect_media"


def test_failed_tool_call_emits_failed_attempt():
    server = FakeServer()
    telemetry = FakeTelemetry()
    instrument_tool_calls(server, telemetry)
    with pytest.raises(ValueError):
        asyncio.run(server._tool_manager.call_tool("boom", {}))
    assert [event for event, _ in telemetry.events] == [
        "capability.invoked", "capability.failed"]
    assert telemetry.events[-1][1]["error_code"] == "ValueError"
