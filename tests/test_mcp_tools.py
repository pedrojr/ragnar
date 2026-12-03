import asyncio

from ragnar import mcp_server
from ragnar.config import Settings


def test_tool_definitions_are_plain_text_without_output_schema():
    # definitions travel with every model turn: no indentation from docstrings and no output schema
    server = mcp_server.build_server(pool=None, acl=None, settings=Settings())
    tools = asyncio.run(server.list_tools())
    assert len(tools) == 10
    for tool in tools:
        assert tool.description and "\n    " not in tool.description, tool.name
        assert tool.output_schema is None, tool.name
        assert tool.annotations.read_only_hint, tool.name
