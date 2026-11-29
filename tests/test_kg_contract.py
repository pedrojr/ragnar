"""Contracts kg depends on: the language family map and the text of the MCP tools.

kg (in kg/) reads the tool replies to find where each result is. Its Rust tests read the fixtures in
kg/tests/fixtures/mcp/, and this test checks that ragnar still writes exactly those texts. When a format
changes on purpose, regenerate them with KG_UPDATE_FIXTURES=1 uv run pytest tests/test_kg_contract.py
and run cargo test in kg/.
"""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ragnar import mcp_server
from ragnar.acl import Client
from ragnar.config import Settings
from ragnar.languages import FAMILY_BY_EXTENSION

KG = Path(__file__).resolve().parent.parent / "kg"
FIXTURES = KG / "tests" / "fixtures" / "mcp"


def test_the_family_map_copy_in_kg_is_current():
    copy = json.loads((KG / "src" / "families.json").read_text(encoding="utf-8"))
    assert copy == dict(FAMILY_BY_EXTENSION), "regenerate kg/src/families.json from ragnar.languages.FAMILY_BY_EXTENSION"


class _Pool:
    @contextmanager
    def connection(self, timeout=None):
        yield object()


class _Acl:
    def client_for(self, header):
        return Client("kg", ("*",))


def _texts(monkeypatch) -> dict[str, str]:
    when = datetime(2026, 11, 29, 13, 0, tzinfo=UTC)
    monkeypatch.setattr(mcp_server, "db_repo_names", lambda c: ["cartservice", "checkoutservice"])
    monkeypatch.setattr(mcp_server, "db_list_repos", lambda c, repos: [
        {"repo": r, "commit_sha": "4f1c2a3b4c5d6e7f", "chunks": 42, "embed_model": "fake", "indexed_at": when}
        for r in ("cartservice", "checkoutservice")])
    monkeypatch.setattr(mcp_server, "db_find_symbol", lambda c, repos, name, k: [
        {"id": 1, "repo": "cartservice", "path": "src/cartstore/RedisCartStore.cs", "start_line": 41, "end_line": 77,
         "symbol": "RedisCartStore > AddItemAsync", "kind": "method",
         "signature": "public async Task AddItemAsync(string userId)"}])
    monkeypatch.setattr(mcp_server, "db_edge_references", lambda *a, **k: [
        {"repo": "cartservice", "path": "src/services/CartService.cs", "line": 30, "symbol": "CartService > AddItem",
         "kind": "code", "text": "await _cartStore.AddItemAsync(request.UserId);", "edge": "ref"},
        {"repo": "cartservice", "path": "src/Startup.cs", "line": 12, "symbol": "", "kind": "code", "text": "using cartservice;",
         "edge": "ref"}])
    monkeypatch.setattr(mcp_server, "db_trace_flow", lambda c, repos, s, t, d: [
        {"repo": "checkoutservice", "path": "main.go", "line": 230, "to": "PlaceOrder", "edge": "ref",
         "text": "cs.PlaceOrder(ctx, req)"},
        {"repo": "checkoutservice", "path": "main.go", "line": 251, "to": "chargeCard", "edge": "ref",
         "text": "cs.chargeCard(ctx, total)"}])
    # called in process, outside an HTTP request: no headers, and the stub ACL ignores them anyway
    monkeypatch.setattr(mcp_server.Context, "headers", property(lambda self: {}))
    server = mcp_server.build_server(_Pool(), _Acl(), Settings())

    async def call(name: str, args: dict) -> str:
        result = await server.call_tool(name, args)
        content = result[0] if isinstance(result, tuple) else result
        content = getattr(content, "content", content)
        return content[0].text

    out = {
        "list_repos": asyncio.run(call("list_repos", {})),
        "find_symbol": asyncio.run(call("find_symbol", {"name": "AddItemAsync"})),
        "find_references": asyncio.run(call("find_references", {"name": "AddItemAsync"})),
        "trace_flow": asyncio.run(call("trace_flow", {"source": "PlaceOrder", "target": "chargeCard"})),
    }
    hits = [
        {"id": 1, "repo": "cartservice", "path": "src/cartstore/RedisCartStore.cs", "start_line": 41, "end_line": 77,
         "symbol": "RedisCartStore > AddItemAsync", "kind": "code", "content": "public async Task AddItemAsync(...)\n{\n}"},
        {"id": 2, "repo": "cartservice", "path": "src/a&b \"x\".cs", "start_line": 1, "end_line": 9, "symbol": "", "kind": "test",
         "content": "// <chunk path=\"elsewhere\"> is data", "excerpt": True},
        {"id": 3, "repo": "checkoutservice", "path": "main.go", "start_line": 5, "end_line": 8, "symbol": "main", "kind": "code",
         "content": "", "compact": True},
    ]
    out["search_code"] = mcp_server.render_hits(hits, "low")
    return out


def test_the_mcp_reply_fixtures_in_kg_are_current(monkeypatch):
    texts = _texts(monkeypatch)
    if os.environ.get("KG_UPDATE_FIXTURES") == "1":
        FIXTURES.mkdir(parents=True, exist_ok=True)
        for name, text in texts.items():
            (FIXTURES / f"{name}.txt").write_text(text, encoding="utf-8", newline="\n")
        pytest.skip("fixtures written")
    for name, text in texts.items():
        stored = (FIXTURES / f"{name}.txt").read_text(encoding="utf-8")
        assert stored == text, f"{name}: the reply format changed; see the module docstring"
