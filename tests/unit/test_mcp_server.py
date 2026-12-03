import asyncio

import pytest

from backend import mcp_server


def test_registers_single_tool_with_schema():
    tools = asyncio.run(mcp_server.mcp.list_tools())
    assert [t.name for t in tools] == ["llm-council"]
    schema = tools[0].inputSchema
    assert schema["required"] == ["question"]
    assert schema["properties"]["question"]["type"] == "string"


def test_call_runs_pipeline_with_brief(monkeypatch):
    seen = {}

    async def fake(q, draw=True):
        seen["q"] = q
        seen["draw"] = draw
        return [], [], {"model": "m", "response": "## Options considered\n## Pros and cons\n## Final recommendation"}, {}

    monkeypatch.setattr(mcp_server.council, "run_full_council", fake)
    out = asyncio.run(mcp_server.mcp.call_tool("llm-council", {"question": " SQL or NoSQL? "}))
    text = out[0][0].text if isinstance(out, tuple) else out[0].text
    assert "Final recommendation" in text and "Pros and cons" in text and "Options considered" in text
    assert seen["q"].endswith("SQL or NoSQL?")
    assert "Options considered" in seen["q"]
    assert seen["draw"] is False


@pytest.mark.parametrize("bad", ["", "   \n"])
def test_blank_input_rejected(bad):
    with pytest.raises(Exception, match="non-empty"):
        asyncio.run(mcp_server.mcp.call_tool("llm-council", {"question": bad}))


@pytest.mark.parametrize("final", [
    {"model": "error", "response": "All models failed to respond."},
    {"model": "m", "response": "Error: Unable to generate final synthesis.", "error": True},
    {"model": "m", "response": "  "},
])
def test_council_failure_is_error(monkeypatch, capsys, final):
    async def fake(q, draw=True):
        return [], [], final, {}

    monkeypatch.setattr(mcp_server.council, "run_full_council", fake)
    with pytest.raises(Exception, match="Error executing tool llm-council"):
        asyncio.run(mcp_server.mcp.call_tool("llm-council", {"question": "x"}))
    assert capsys.readouterr().out == ""

