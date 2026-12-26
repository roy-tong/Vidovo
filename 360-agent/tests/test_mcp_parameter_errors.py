import asyncio

import pytest
from mcp import types
from mcp.shared.exceptions import McpError

from agent360.mcp_server import mcp


def test_twelve_task_tools_empty_arguments_return_minus_32602():
    async def run():
        low = mcp._mcp_server
        handler = low.request_handlers[types.CallToolRequest]
        for tool in (
            "inspect_media", "submit_edit_job", "get_job", "revise_task", "recover_job", "cancel_job",
            "discover_highlights", "review_highlights", "set_task_preferences", "record_user_confirmation",
            "convert_project", "validate_translation",
        ):
            with pytest.raises(McpError) as exc_info:
                await handler(types.CallToolRequest(params=types.CallToolRequestParams(name=tool, arguments={})))
            assert exc_info.value.error.code == -32602
            assert "input_value" not in str(exc_info.value.error.data)

    asyncio.run(run())
