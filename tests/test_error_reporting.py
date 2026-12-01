"""A failing tool call, as the MCP client receives it.

`test_tools.py` awaits the tool functions directly. These tests go through
`mcp.call_tool`, the path a client request takes, where the SDK decides how much of
a failure the client is told.

MCP SDK 2.1.0 began withholding the text of every exception other than its own
`ToolError`. Altiplano raises `ValueError`, `RuntimeError`, and httpx errors, and each
one reached the client as the bare `Error executing tool <name>`. That shipped, and
no test noticed.
"""

import asyncio

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from altiplano.server import mcp


def _failure(name: str, arguments: dict) -> str:
    """The text of the error result a client is sent for this call."""
    with pytest.raises(ToolError) as caught:
        asyncio.run(mcp.call_tool(name, arguments))
    return str(caught.value)


def test_vikunjas_own_explanation_reaches_the_client(api):
    api.returns({"message": "The project does not exist."}, status=404)
    text = _failure("list_tasks", {"project_id": 3})
    assert text.startswith("Error executing tool list_tasks: 404 Not Found for GET ")
    assert text.endswith(": The project does not exist.")


def test_a_refused_argument_reaches_the_client(api):
    assert _failure("update_task", {"task_id": 7}) == (
        "Error executing tool update_task: No fields to update"
    )


@pytest.mark.parametrize("api_version", [2])
def test_the_v2_board_401_diagnosis_reaches_the_client(api, api_version):
    """The reported case. `list_board` explained the 401 and the client was told
    nothing."""
    api.returns_in_order(
        httpx.Response(200, json=[{"id": 48, "view_kind": "kanban"}]),
        httpx.Response(401, json={"detail": "invalid token provided", "code": 11}),
    )
    assert "created with full permissions" in _failure("list_board", {"project_id": 3})


def test_a_failure_with_no_text_is_named_by_its_type(api, monkeypatch):
    """httpx raises its timeouts with an empty message."""

    def times_out(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("", request=request)

    monkeypatch.setattr(api, "_handle", times_out)
    assert _failure("list_projects", {}) == "Error executing tool list_projects: ReadTimeout"


def test_an_unforeseen_exception_is_left_to_the_sdk(api):
    """A `KeyError` is a defect in a tool. It reaches the SDK as itself, and from
    2.1.0 the SDK logs its traceback and sends the client the tool name alone."""
    api.returns([{"view_kind": "kanban"}])
    with pytest.raises(ToolError) as caught:
        asyncio.run(mcp.call_tool("list_kanban_views", {"project_id": 3}))
    assert isinstance(caught.value.__cause__, KeyError)
