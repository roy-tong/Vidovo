"""Unit tests for Vidovo MCP default task profile vs full profile (OVO-01 / VID-01)."""

from __future__ import annotations

import asyncio

import pytest

from agent360 import mcp_server


def test_default_profile_is_task_with_at_most_12_tools(monkeypatch):
    monkeypatch.delenv(mcp_server.MCP_PROFILE_ENV, raising=False)

    assert mcp_server.DEFAULT_MCP_PROFILE == "task"
    assert mcp_server.resolve_mcp_profile() == "task"

    active = mcp_server.get_active_mcp_tools()
    assert len(active) == 12
    assert len(active) <= 12
    expected = {
        "inspect_media",
        "submit_edit_job",
        "get_job",
        "revise_task",
        "recover_job",
        "cancel_job",
        "discover_highlights",
        "review_highlights",
        "set_task_preferences",
        "record_user_confirmation",
        "convert_project",
        "validate_translation",
    }
    assert set(active) == expected


def test_agent_profile_exposes_14_symmetric_primitives(monkeypatch):
    monkeypatch.setenv(mcp_server.MCP_PROFILE_ENV, "agent")

    assert mcp_server.resolve_mcp_profile() == "agent"
    active = mcp_server.get_active_mcp_tools()
    assert len(active) == 14
    assert "peek_spatial_view" in active
    assert "triage_footage" in active
    assert "apply_shot_patch" in active
    assert "critique_film_quality" in active
    assert "convert_project" in active


def test_full_profile_exposes_all_tools(monkeypatch):
    monkeypatch.setenv(mcp_server.MCP_PROFILE_ENV, "full")

    assert mcp_server.resolve_mcp_profile() == "full"
    all_tools = mcp_server.get_all_mcp_tools()
    active = mcp_server.get_active_mcp_tools()
    assert len(all_tools) >= 53
    assert len(active) == len(all_tools)
    assert set(mcp_server.TASK_PROFILE_TOOLS) < set(active)


def test_fastmcp_list_tools_respects_profile_dynamically(monkeypatch):
    monkeypatch.delenv(mcp_server.MCP_PROFILE_ENV, raising=False)
    task_tools = asyncio.run(mcp_server.mcp.list_tools())
    task_names = [tool.name for tool in task_tools]
    assert len(task_names) == 12
    assert set(task_names) == set(mcp_server.TASK_PROFILE_TOOLS)

    monkeypatch.setenv(mcp_server.MCP_PROFILE_ENV, "agent")
    agent_tools = asyncio.run(mcp_server.mcp.list_tools())
    assert len(agent_tools) == 14

    monkeypatch.setenv(mcp_server.MCP_PROFILE_ENV, "full")
    full_tools = asyncio.run(mcp_server.mcp.list_tools())
    assert len(full_tools) >= 53

    monkeypatch.setenv(mcp_server.MCP_PROFILE_ENV, "task")
    back_to_task = asyncio.run(mcp_server.mcp.list_tools())
    assert len(back_to_task) == 12


def test_invalid_profile_raises_value_error(monkeypatch):
    with pytest.raises(ValueError, match="invalid MCP profile"):
        mcp_server.resolve_mcp_profile("invalid-mode")

    monkeypatch.setenv(mcp_server.MCP_PROFILE_ENV, "nonexistent")
    with pytest.raises(ValueError, match="invalid MCP profile"):
        mcp_server.get_active_mcp_tools()
