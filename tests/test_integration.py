"""Tests with a real Postgres + pgvector. Skipped without RAGNAR_TEST_ADMIN_DSN.

With the example Compose running:
  RAGNAR_TEST_ADMIN_DSN="postgresql://postgres:$POSTGRES_PASSWORD@127.0.0.1:15432/postgres" uv run pytest -m integration
With RAGNAR_TEST_NATS_URL="nats://127.0.0.1:14222" (the Compose nats service), the events test runs too.
Creates and drops the ragnar_test database; never touches the ragnar database.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import threading
import time

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from ragnar.acl import hash_token
from ragnar.config import RagnarError, load_settings
from ragnar.embedder import FakeEmbedder
from ragnar.indexer import index
from ragnar.migrate import migrate, resize_embeddings
from ragnar.ops import TOOLS
from ragnar.search import Pipeline, file_outline, find_references, find_symbol, list_repos, read_code

from .test_unit import _git, make_repo

ADMIN = os.environ.get("RAGNAR_TEST_ADMIN_DSN")
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not ADMIN, reason="RAGNAR_TEST_ADMIN_DSN is not set")]


@pytest.fixture(scope="module")
def dsn():
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS ragnar_test WITH (FORCE)")
        c.execute("CREATE DATABASE ragnar_test")
    test_dsn = make_conninfo(ADMIN, dbname="ragnar_test")
    migrate(test_dsn)
    yield test_dsn
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS ragnar_test WITH (FORCE)")


def test_full_incremental_and_unchanged(dsn, tmp_path):
    repo, emb = make_repo(tmp_path), FakeEmbedder(768)
    settings = load_settings(tmp_path, environ={})
    r = index(str(repo), "demo", dsn, emb, settings, scan=False)
    assert (r.mode, r.files) == ("full", 2) and r.chunks >= 2

    assert index(str(repo), "demo", dsn, emb, settings, scan=False).mode == "unchanged"

    (repo / "widget" / "label.go").write_text("package widget\n\nfunc NewLabel() string { return \"x\" }\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "label")
    r = index(str(repo), "demo", dsn, emb, settings, scan=False)
    assert (r.mode, r.files, r.deleted_chunks) == ("incremental", 1, 0)

    with psycopg.connect(dsn) as conn:
        pipeline = Pipeline(load_settings(environ={}), emb)
        hits, timing = pipeline.search(conn, ["demo"], "NewButton label", k=5)
        assert hits and hits[0]["path"] == "widget/button.go" and {"embed", "sql"} <= set(timing)
        hits, _ = pipeline.search(conn, ["demo"], "NewButton", k=5, kind="doc")
        assert all(h["kind"] == "doc" for h in hits)

    # the MCP server runs the steps apart, so model calls never hold a pooled connection: same hits
    class NoEmbedInSql:
        dim = emb.dim
        held = False

        def embed_query(self, text):
            assert not self.held, "embedding while a connection is held"
            return emb.embed_query(text)

    steps = Pipeline(load_settings(environ={}), NoEmbedInSql())
    steps.prepare("NewButton label")
    with psycopg.connect(dsn) as conn:
        steps.emb.held = True
        found = steps.rerank("NewButton label", steps.retrieve(conn, ["demo"], "NewButton label", 5))
        stepped, _ = steps.finish(conn, "NewButton label", found)
    with psycopg.connect(dsn) as conn:
        whole, _ = Pipeline(load_settings(environ={}), emb).search(conn, ["demo"], "NewButton label", k=5)
    assert [h["id"] for h in stepped] == [h["id"] for h in whole]

    # an embedder that is down leaves the word lists: the search still answers, marked degraded
    class Down:
        dim = emb.dim

        def embed_query(self, text):
            raise RagnarError("embedder unavailable")

    with psycopg.connect(dsn) as conn:
        degraded = Pipeline(load_settings(environ={}), Down())
        hits, _ = degraded.search(conn, ["demo"], "NewButton label", k=5)
        assert degraded.degraded and hits[0]["path"] == "widget/button.go"

    with psycopg.connect(dsn) as conn:
        names = [s["symbol"] for s in find_symbol(conn, ["demo"], "new")]
        assert names == ["widget > NewLabel", "widget > NewButton"]  # same weight: shorter name first
        assert [r["repo"] for r in list_repos(conn, None)] == ["demo"]
        assert list_repos(conn, ["other"]) == []
        assert [s["symbol"] for s in find_symbol(conn, ["demo"], "Button.Refresh")] == ["widget > Button > Refresh"]
        assert [s["symbol"] for s in find_symbol(conn, ["demo"], "efresh")] == ["widget > Button > Refresh"]
        outline = file_outline(conn, ["demo"], "button.go")
        assert outline and all(o["path"] == "widget/button.go" for o in outline)
        read = read_code(conn, ["demo"], "button.go", 1, 1)
        assert read["path"] == "widget/button.go" and read["lines"][0] == (1, "package widget")
        assert read_code(conn, ["demo"], "missing.go", 1, 1) is None


def test_find_references_leaves_definitions_out(dsn, tmp_path):
    repo, emb = tmp_path / "refs", FakeEmbedder(768)
    repo.mkdir()
    (repo / "main.go").write_text("package main\n\nfunc helper() {}\n\nfunc run() {\n\thelper()\n}\n")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
    index(str(repo), "refs", dsn, emb, load_settings(tmp_path, environ={}), scan=False)
    with psycopg.connect(dsn) as conn:
        hits = find_references(conn, ["refs"], "helper")
    assert [(h["line"], h["text"]) for h in hits] == [(6, "helper()")]


def test_a_quoted_message_finds_the_code_that_raises_it(dsn, tmp_path):
    repo, emb = tmp_path / "msgs", FakeEmbedder(768)
    repo.mkdir()
    (repo / "credit.go").write_text('package credit\n\n// Check runs on every order.\nfunc Check(limit int) error {\n'
                                    '\treturn errors.New("customer over credit limit")\n}\n')
    (repo / "limit.go").write_text("package credit\n\n// limit of the customer credit, over the order total\n"
                                   "func Limit(customer string) int { return 0 }\n")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
    settings = load_settings(tmp_path, overrides=['retrieval.mode="lexical"', "retrieval.file_weight=0"], environ={})
    index(str(repo), "msgs", dsn, emb, settings, scan=False)
    with psycopg.connect(dsn) as conn:
        pipeline = Pipeline(settings, emb)
        hits, _ = pipeline.search(conn, ["msgs"], 'error "customer over credit limit" when saving', k=2)
        assert hits[0]["path"] == "credit.go" and pipeline.literal_ids[:1] == [hits[0]["id"]]


ORDER_FORM = """object FrmOrder: TFrmOrder
  Caption = 'Pedidos'
  object btnSave: TButton
    Caption = 'Gravar'
    OnClick = btnSaveClick
  end
end
"""
ORDER_UNIT = """unit Order;

interface

type
  TFrmOrder = class(TForm)
    procedure btnSaveClick(Sender: TObject);
  end;

implementation

uses OrderRepo;

procedure TFrmOrder.btnSaveClick(Sender: TObject);
begin
  SaveOrderRecord(1);
end;

end.
"""
REPO_UNIT = """unit OrderRepo;

interface

procedure SaveOrderRecord(Id: Integer);

implementation

procedure SaveOrderRecord(Id: Integer);
begin
  Query.SQL.Add('insert into PEDIDOS (ID)');
  Query.SQL.Add('values (:ID)');
  Query.ExecSQL;
end;

end.
"""


def test_code_graph_links_a_button_to_the_table_it_writes(dsn, tmp_path):
    from ragnar.search import callees, edge_references, repo_map, table_usage, trace_flow

    repo, emb = tmp_path / "shop", FakeEmbedder(768)
    repo.mkdir()
    for name, text in (("Order.dfm", ORDER_FORM), ("Order.pas", ORDER_UNIT), ("OrderRepo.pas", REPO_UNIT)):
        (repo / name).write_text(text)
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
    settings = load_settings(tmp_path, overrides=["retrieval.graph_weight=1"], environ={})
    index(str(repo), "shop", dsn, emb, settings, scan=False)
    with psycopg.connect(dsn) as conn:
        refs = edge_references(conn, ["shop"], "SaveOrderRecord")
        assert [(r["path"], r["line"], r["edge"]) for r in refs] == [("Order.pas", 16, "ref")]
        assert refs[0]["symbol"].endswith("btnSaveClick")
        events = edge_references(conn, ["shop"], "TFrmOrder.btnSaveClick")
        assert [(r["path"], r["edge"]) for r in events] == [("Order.dfm", "event")]
        assert "saveorderrecord" in {c["name"] for c in callees(conn, ["shop"], "TFrmOrder.btnSaveClick")}
        writes = table_usage(conn, ["shop"], "pedidos", "write")
        assert [(w["path"], w["line"], w["table"]) for w in writes] == [("OrderRepo.pas", 11, "pedidos")]
        assert {m["path"] for m in repo_map(conn, ["shop"])} == {"Order.pas", "OrderRepo.pas"}  # each referenced once
        steps = trace_flow(conn, ["shop"], "btnSaveClick", "PEDIDOS")
        assert [s["to"] for s in steps] == ["saveorderrecord", "pedidos"]
        one_seed = load_settings(tmp_path, overrides=["retrieval.graph_weight=1", "retrieval.graph_seeds=1"], environ={})
        pipeline = Pipeline(one_seed, emb)
        hits, _ = pipeline.search(conn, ["shop"], "btnSaveClick", k=5)
        assert pipeline.graph_ids and hits[0]["id"] not in pipeline.graph_ids
        # graph neighbors honor the same filters as the other lists
        pipeline.search(conn, ["shop"], "btnSaveClick", k=5)
        everywhere = conn.execute("SELECT DISTINCT path FROM code_chunk WHERE id = ANY(%s)", (pipeline.graph_ids,)).fetchall()
        assert ("OrderRepo.pas",) in everywhere  # the callee of the button handler
        pipeline.search(conn, ["shop"], "btnSaveClick", k=5, path_prefix="Order.")
        paths = conn.execute("SELECT DISTINCT path FROM code_chunk WHERE id = ANY(%s)", (pipeline.graph_ids,)).fetchall()
        assert all(p.startswith("Order.") for (p,) in paths)


def test_file_summaries_are_cached_and_stay_out_of_line_tools(dsn, tmp_path, monkeypatch):
    class FakeChat:
        calls = 0

        def complete(self, prompt: str) -> str:
            FakeChat.calls += 1
            return "Draws the order screen button and refreshes its label."

    monkeypatch.setattr("ragnar.indexer.summary_chat_from", lambda settings: FakeChat())
    repo, emb = make_repo(tmp_path), FakeEmbedder(768)
    settings = load_settings(tmp_path, overrides=["summaries.enabled=true", "summaries.min_lines=3",
                                                  'llm.url="http://llm"', 'llm.model="m"'], environ={})
    index(str(repo), "sums", dsn, emb, settings, scan=False)
    first = FakeChat.calls
    index(str(repo), "sums", dsn, emb, settings, scan=False, full=True)
    assert first >= 1 and FakeChat.calls == first  # the second run reads the cache
    with psycopg.connect(dsn) as conn:
        kinds = dict(conn.execute("SELECT path, kind FROM code_chunk WHERE repo = 'sums' AND kind = 'summary'").fetchall())
        assert "widget/button.go" in kinds
        read = read_code(conn, ["sums"], "widget/button.go", 1, 1)
        assert read["lines"][0] == (1, "package widget")


def test_contextual_notes_get_legacy_files_as_decoded_text(dsn, tmp_path, monkeypatch):
    prompts: list[str] = []

    class FakeChat:
        def complete(self, prompt: str) -> str:
            prompts.append(prompt)
            return "Validates the order."

    monkeypatch.setattr("ragnar.indexer.chat_from", lambda settings: FakeChat())
    repo, emb = make_repo(tmp_path), FakeEmbedder(768)
    (repo / "pedido.py").write_bytes("# Validação do pedido\ndef valida():\n    return 1\n".encode("cp1252"))
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "cp1252 file")
    settings = load_settings(tmp_path, overrides=["contextual.enabled=true", 'llm.url="http://llm"', 'llm.model="m"'],
                             environ={})
    index(str(repo), "ctx", dsn, emb, settings, scan=False)
    legacy = [p for p in prompts if 'path="pedido.py"' in p]
    assert legacy and "Validação do pedido" in legacy[0] and "�" not in legacy[0]


def test_a_file_over_the_size_limit_is_never_read(dsn, tmp_path, monkeypatch):
    import ragnar.indexer as indexer

    requested = []
    real = indexer.read_blobs
    monkeypatch.setattr(indexer, "read_blobs", lambda r, sha, paths: requested.extend(paths) or real(r, sha, paths))
    repo, emb = make_repo(tmp_path), FakeEmbedder(768)
    (repo / "dump.sql").write_text("INSERT INTO t VALUES (1);\n" * 400, encoding="utf-8")  # about 10 KB
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "dump")
    r = index(str(repo), "demo", dsn, emb, load_settings(overrides=["index.max_file_kb=4"], environ={}), scan=False)
    assert r.skipped.get("too large") == 1 and "dump.sql" not in requested and "widget/button.go" in requested


def test_skipped_files_are_kept_per_path_across_incremental_runs(dsn, tmp_path):
    def stored():
        with psycopg.connect(dsn) as conn:
            return conn.execute("SELECT skipped FROM index_state WHERE repo = 'demo'").fetchone()[0]

    repo, emb = make_repo(tmp_path), FakeEmbedder(768)
    settings = load_settings(overrides=["index.max_file_kb=4"], environ={})
    (repo / "dump.sql").write_text("INSERT INTO t VALUES (1);\n" * 400, encoding="utf-8")
    blob = _git(repo, "hash-object", "-w", "widget/button.go").strip()
    subprocess.run(["git", "-C", str(repo), "update-index", "--add", "--index-info"],
                   input=f"100644 {blob}\tRelat".encode() + b"\xf3rio.go\n", check=True)  # a cp1252 name
    _git(repo, "add", "dump.sql")
    _git(repo, "commit", "-q", "-m", "dump")
    r = index(str(repo), "demo", dsn, emb, settings, scan=False)
    assert r.skipped == {"too large": 1, "name not UTF-8": 1}
    assert stored() == {"dump.sql": "too large", "Relat�rio.go": "name not UTF-8"}

    (repo / "widget" / "button.go").write_text("package widget\n\nfunc Other() {}\n", encoding="utf-8")
    _git(repo, "add", "widget/button.go")  # not commit -a: the cp1252 file is only in the index
    _git(repo, "commit", "-qm", "another file")
    r = index(str(repo), "demo", dsn, emb, settings, scan=False)
    assert r.mode == "incremental" and r.skipped == {}  # this run saw no skipped file...
    assert stored() == {"dump.sql": "too large", "Relat�rio.go": "name not UTF-8"}  # ...and kept the others

    _git(repo, "rm", "-q", "dump.sql")
    _git(repo, "commit", "-qm", "remove the dump")
    index(str(repo), "demo", dsn, emb, settings, scan=False)
    assert stored() == {"Relat�rio.go": "name not UTF-8"}  # a deleted file leaves the map


def test_an_unreadable_file_is_left_out_and_the_rest_is_indexed(dsn, tmp_path, monkeypatch, capsys):
    from ragnar.chunker import Chunker

    real = Chunker.chunk_file

    def chunk_file(self, path, src):
        if path == "widget/button.go":
            raise ValueError("chr() arg not in range(0x110000)")  # stands for any parser bug on odd input
        return real(self, path, src)

    monkeypatch.setattr(Chunker, "chunk_file", chunk_file)
    repo, emb = make_repo(tmp_path), FakeEmbedder(768)
    r = index(str(repo), "demo", dsn, emb, load_settings(environ={}), scan=False)
    assert r.mode == "full" and r.skipped.get("unreadable") == 1
    assert "left out widget/button.go" in capsys.readouterr().err
    with psycopg.connect(dsn) as conn:
        paths = {p for (p,) in conn.execute("SELECT DISTINCT path FROM code_chunk WHERE repo = 'demo'")}
    assert paths and "widget/button.go" not in paths


def test_a_failed_summary_keeps_the_others_and_the_index(dsn, tmp_path, monkeypatch):
    class Flaky:
        def complete(self, prompt: str) -> str:
            if 'path="widget/button.go"' in prompt:
                raise RagnarError("chat model unavailable at http://llm (ollama): timed out")
            return "Handles the orders."

    monkeypatch.setattr("ragnar.indexer.summary_chat_from", lambda settings: Flaky())
    repo, emb = make_repo(tmp_path), FakeEmbedder(768)
    (repo / "orders.py").write_text("def total(items):\n    return sum(items)\n\n\ndef count(items):\n"
                                    "    return len(items)\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "orders")
    settings = load_settings(tmp_path, overrides=["summaries.enabled=true", "summaries.min_lines=3",
                                                  'llm.url="http://llm"', 'llm.model="flaky"'], environ={})
    r = index(str(repo), "sumsf", dsn, emb, settings, scan=False)
    assert r.mode == "full" and r.chunks > 0
    with psycopg.connect(dsn) as conn:
        paths = {p for (p,) in conn.execute("SELECT path FROM code_chunk WHERE repo = 'sumsf' AND kind = 'summary'")}
        cached = conn.execute("SELECT count(*) FROM summary_cache WHERE model = 'flaky'").fetchone()[0]
    assert "widget/button.go" not in paths and paths and cached == len(paths)


def test_excluded_directories_get_no_summary(dsn, tmp_path, monkeypatch):
    class FakeChat:
        def complete(self, prompt: str) -> str:
            return "Draws the order screen button."

    monkeypatch.setattr("ragnar.indexer.summary_chat_from", lambda settings: FakeChat())
    repo, emb = make_repo(tmp_path), FakeEmbedder(768)
    settings = load_settings(tmp_path, overrides=["summaries.enabled=true", "summaries.min_lines=3",
                                                  'summaries.exclude=["widget/"]',
                                                  'llm.url="http://llm"', 'llm.model="m"'], environ={})
    index(str(repo), "sumsx", dsn, emb, settings, scan=False)
    with psycopg.connect(dsn) as conn:
        paths = [p for (p,) in conn.execute("SELECT path FROM code_chunk WHERE repo = 'sumsx' AND kind = 'summary'")]
    assert not any(p.startswith("widget/") for p in paths)


def test_settings_change_reuses_vectors(dsn, tmp_path):
    repo, emb = make_repo(tmp_path), FakeEmbedder(768)
    first = load_settings(tmp_path, environ={})
    index(str(repo), "reuse", dsn, emb, first, scan=False)
    changed = load_settings(tmp_path, overrides=["index.window_lines=50"], environ={})
    r = index(str(repo), "reuse", dsn, emb, changed, scan=False)
    assert r.mode == "full" and r.reused_vectors == r.chunks > 0


def test_interrupted_build_resumes_from_its_checkpoint(dsn, tmp_path):
    repo = make_repo(tmp_path)
    settings = load_settings(tmp_path, overrides=["embedding.batch=1"], environ={})

    class Failing(FakeEmbedder):
        calls = 0

        def embed_documents(self, texts):
            Failing.calls += 1
            if Failing.calls > 1:
                raise RuntimeError("embedder died")
            return super().embed_documents(texts)

    with pytest.raises(RuntimeError):
        index(str(repo), "resume", dsn, Failing(768), settings, scan=False)
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT count(*) FROM embedding_checkpoint").fetchone()[0] == 1
    r = index(str(repo), "resume", dsn, FakeEmbedder(768), settings, scan=False)
    assert r.mode == "full" and r.reused_vectors == 1
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT count(*) FROM embedding_checkpoint").fetchone()[0] == 0


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_mcp_over_http(dsn, tmp_path, monkeypatch):
    import uvicorn

    from ragnar.ops import mcp_client

    index(str(make_repo(tmp_path)), "demo", dsn, FakeEmbedder(768), load_settings(tmp_path, environ={}), scan=False, full=True)
    acl = tmp_path / "acl.json"
    acl.write_text(json.dumps({"clients": [
        {"name": "t", "token_sha256": hash_token("tok"), "repos": ["demo"]},
        {"name": "r", "token_sha256": hash_token("restricted"), "repos": ["other"]},
    ]}))
    monkeypatch.setenv("RAGNAR_DSN_READ", dsn)
    monkeypatch.setenv("RAGNAR_ACL_FILE", str(acl))
    monkeypatch.setenv("RAGNAR__EMBEDDING__PROVIDER", "fake")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config("ragnar.mcp_server:build_app", factory=True, port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    url = f"http://127.0.0.1:{port}/mcp"

    async def calls():
        async with mcp_client(url, "tok") as c:
            found = (await c.call_tool("search_code", {"query": "NewButton"})).content[0].text
            sym = (await c.call_tool("find_symbol", {"name": "Refresh"})).content[0].text
            refs = (await c.call_tool("find_references", {"name": "Button"})).content[0].text
            outline = (await c.call_tool("file_outline", {"path": "button.go"})).content[0].text
            code = (await c.call_tool("read_code", {"path": "button.go", "start_line": 1, "end_line": 1})).content[0].text
            tools = {t.name for t in (await c.list_tools()).tools}
            denied = await c.call_tool("search_code", {"query": "x", "repo": "other"})
        async with mcp_client(url, "restricted") as c:
            empty = (await c.call_tool("list_repos", {})).content[0].text
        return found, sym, denied, empty, refs, outline, code, tools

    try:
        found, sym, denied, empty, refs, outline, code, tools = asyncio.run(calls())
    finally:
        server.should_exit = True
        thread.join(5)
    assert '<chunk repo="demo" path="widget/button.go"' in found
    assert "demo:widget/button.go:9-11  widget > Button > Refresh" in sym
    assert denied.is_error and "no permission" in denied.content[0].text
    assert empty == "No repository indexed for this token."
    assert "demo:widget/button.go:" in refs and "[code]" in refs
    assert outline.startswith("demo:widget/button.go\n") and "widget > Button > Refresh" in outline
    assert code == '<code repo="demo" path="widget/button.go">\n1: package widget\n</code>'
    assert tools == TOOLS


@pytest.mark.skipif(not os.environ.get("RAGNAR_TEST_NATS_URL"), reason="RAGNAR_TEST_NATS_URL is not set")
def test_graph_access_events_reach_nats(dsn, tmp_path, monkeypatch):
    import nats
    import uvicorn

    from ragnar.ops import mcp_client

    index(str(make_repo(tmp_path)), "demo", dsn, FakeEmbedder(768), load_settings(tmp_path, environ={}), scan=False, full=True)
    acl = tmp_path / "acl.json"
    acl.write_text(json.dumps({"clients": [{"name": "team-a", "token_sha256": hash_token("tok"), "repos": ["de*"]}]}))
    nats_url = os.environ["RAGNAR_TEST_NATS_URL"]
    prefix = f"ragnartest{os.getpid()}"
    for key, value in (("RAGNAR_DSN_READ", dsn), ("RAGNAR_ACL_FILE", str(acl)), ("RAGNAR__EMBEDDING__PROVIDER", "fake"),
                       ("RAGNAR__EVENTS__PROVIDER", "nats"), ("RAGNAR__EVENTS__URL", nats_url),
                       ("RAGNAR__EVENTS__SUBJECT_PREFIX", prefix)):
        monkeypatch.setenv(key, value)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config("ragnar.mcp_server:build_app", factory=True, port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)

    async def calls():
        nc = await nats.connect(nats_url)
        got = []
        async def keep(m):
            got.append((m.subject, json.loads(m.data)))

        await nc.subscribe(f"{prefix}.>", cb=keep)
        await nc.flush()
        async with mcp_client(f"http://127.0.0.1:{port}/mcp", "tok") as c:
            await c.call_tool("search_code", {"query": "NewButton"})
            await c.call_tool("find_symbol", {"name": "Refresh"})
            await c.call_tool("read_code", {"path": "button.go", "start_line": 1, "end_line": 3})
        for _ in range(100):  # the server sends from its own thread
            if len(got) >= 3:
                break
            await asyncio.sleep(0.05)
        await nc.close()
        return got

    try:
        got = asyncio.run(calls())
    finally:
        server.should_exit = True
        thread.join(5)
    by_tool = {payload["tool"]: (subj, payload) for subj, payload in got}
    assert by_tool["search_code"][0] == f"{prefix}.demo.search_code"
    search = by_tool["search_code"][1]
    assert search["client"] == "team-a" and search["repo"] == "demo" and "query" not in search
    assert search["nodes"][0]["path"] == "widget/button.go" and search["nodes"][0]["step"] == "hit"
    assert by_tool["find_symbol"][1]["nodes"][0]["symbol"] == "widget > Button > Refresh"
    assert by_tool["read_code"][1]["nodes"] == [{"path": "widget/button.go", "step": "read", "start_line": 1, "end_line": 3}]


def _commit(repo, files: dict[str, str], message: str) -> None:
    for rel, text in files.items():
        path = repo / rel
        if text is None:
            path.unlink()
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)


def _new_repo(root, name: str):
    repo = root / name
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    return repo


def test_edges_between_repositories(dsn, tmp_path):
    from ragnar.search import callees, edge_references, trace_flow

    emb, settings = FakeEmbedder(768), load_settings(tmp_path, environ={})
    app, lib = _new_repo(tmp_path, "app"), _new_repo(tmp_path, "lib")
    _commit(app, {"shop/checkout.py": "def checkout_cart(items):\n    total = compute_invoice_total(items)\n"
                                      "    shipping_quote(items)\n    return total\n",
                  # the app has Go code too, so names declared in Go count for it (in its Go files only)
                  "cmd/run.go": "package main\n\nfunc main() {}\n"}, "app")
    _commit(lib, {"billing/invoice.py": "def compute_invoice_total(items):\n    return sum(i.price for i in items)\n"},
            "lib")
    # a Go repository declares shipping_quote: Python code does not call Go by name
    golib = _new_repo(tmp_path, "golib")
    _commit(golib, {"ship/quote.go": "package ship\n\nfunc shipping_quote() int {\n\treturn 1\n}\n"}, "go")
    index(str(golib), "xgo", dsn, emb, settings, scan=False)
    # the caller first: the edge appears when the other repository declares the name
    index(str(app), "xapp", dsn, emb, settings, scan=False)
    with psycopg.connect(dsn) as conn:
        assert not edge_references(conn, ["xapp", "xlib"], "compute_invoice_total")
    index(str(lib), "xlib", dsn, emb, settings, scan=False)
    with psycopg.connect(dsn) as conn:
        refs = edge_references(conn, ["xapp", "xlib"], "compute_invoice_total")
        assert [(r["repo"], r["path"], r["line"], r["edge"]) for r in refs] == [("xapp", "shop/checkout.py", 2, "xref")]
        found = {c["name"]: c for c in callees(conn, ["xapp", "xlib"], "checkout_cart")}
        assert (found["compute_invoice_total"]["decl_repo"], found["compute_invoice_total"]["path"]) == \
            ("xlib", "billing/invoice.py")
        # a client that cannot read xlib does not even learn that some repository declares the name
        assert "compute_invoice_total" not in {c["name"] for c in callees(conn, ["xapp"], "checkout_cart")}
        assert not edge_references(conn, ["xapp"], "compute_invoice_total")
        assert trace_flow(conn, ["xapp"], "checkout_cart", "compute_invoice_total") is None
        assert trace_flow(conn, ["xapp", "xlib"], "checkout_cart", "compute_invoice_total")
        # the graph list of search_code and repo_map follow the edge too
        from ragnar.search import FAMILIES_PARAM, GRAPH_SQL, repo_map
        seed = conn.execute("SELECT id FROM code_chunk WHERE repo = 'xapp' AND path = 'shop/checkout.py' "
                            "AND kind = 'code' LIMIT 1").fetchone()[0]
        near = conn.execute(GRAPH_SQL, {"ids": [seed], "repos": ["xapp", "xlib"], "prefix": "%", "kind": None,
                                        "limit": 10, "families": FAMILIES_PARAM}).fetchall()
        assert conn.execute("SELECT repo, path FROM code_chunk WHERE id = ANY(%s)", ([r[0] for r in near],)).fetchall() \
            == [("xlib", "billing/invoice.py")]
        assert [(r["repo"], r["path"], r["refs"]) for r in repo_map(conn, ["xapp", "xlib"])] == \
            [("xlib", "billing/invoice.py", 1)]
        assert not repo_map(conn, ["xlib"])  # the reference is in a repository this caller cannot read
        assert not edge_references(conn, ["xapp", "xgo"], "shipping_quote")
        # known to the app's Go files only
        assert conn.execute("SELECT family FROM code_xref_name WHERE repo = 'xapp' "
                            "AND name = 'shipping_quote'").fetchall() == [("go",)]

    # an incremental run of the caller keeps the edge
    _commit(app, {"shop/checkout.py": "def checkout_cart(items):\n\n    total = compute_invoice_total(items)\n"
                                      "    return total\n"}, "move")
    assert index(str(app), "xapp", dsn, emb, settings, scan=False).mode == "incremental"
    with psycopg.connect(dsn) as conn:
        assert [r["line"] for r in edge_references(conn, ["xapp", "xlib"], "compute_invoice_total")] == [3]

    # Go declares the name too, then the Python declaration leaves: the name stays known, but only in Go,
    # so the Python edge goes, and does not resolve to the Go function
    _commit(golib, {"ship/total.go": "package ship\n\nfunc compute_invoice_total() int {\n\treturn 2\n}\n"}, "go2")
    index(str(golib), "xgo", dsn, emb, settings, scan=False)
    _commit(lib, {"billing/invoice.py": "def other_helper():\n    return 1\n"}, "drop")
    index(str(lib), "xlib", dsn, emb, settings, scan=False)
    with psycopg.connect(dsn) as conn:
        assert not edge_references(conn, ["xapp", "xlib", "xgo"], "compute_invoice_total")
        assert set(conn.execute("SELECT name, family FROM code_xref_name WHERE repo = 'xapp' "
                                "AND name = 'compute_invoice_total'").fetchall()) == {("compute_invoice_total", "go")}


def test_the_graph_list_keeps_a_caller_at_the_same_path_in_another_repository(dsn, tmp_path):
    from ragnar.search import FAMILIES_PARAM, GRAPH_SQL

    emb, settings = FakeEmbedder(768), load_settings(tmp_path, environ={})
    app, lib = _new_repo(tmp_path, "papp"), _new_repo(tmp_path, "plib")
    _commit(lib, {"core/util.py": "def compute_tax_amount(value):\n    return value * 0.1\n"}, "lib")
    _commit(app, {"core/util.py": "def bill(value):\n    return compute_tax_amount(value)\n"}, "app")
    index(str(lib), "plib", dsn, emb, settings, scan=False)
    index(str(app), "papp", dsn, emb, settings, scan=False)
    with psycopg.connect(dsn) as conn:
        seed = conn.execute("SELECT id FROM code_chunk WHERE repo = 'plib' AND kind = 'code' LIMIT 1").fetchone()[0]
        near = conn.execute(GRAPH_SQL, {"ids": [seed], "repos": ["papp", "plib"], "prefix": "%", "kind": None,
                                        "limit": 10, "families": FAMILIES_PARAM}).fetchall()
        assert conn.execute("SELECT repo, path FROM code_chunk WHERE id = ANY(%s)", ([r[0] for r in near],)).fetchall() \
            == [("papp", "core/util.py")]


def test_an_xref_edge_resolves_only_in_its_language_family(dsn, tmp_path):
    from ragnar.search import callees, edge_references, repo_map, trace_flow

    emb, settings = FakeEmbedder(768), load_settings(tmp_path, environ={})
    app, lib, golib = (_new_repo(tmp_path, n) for n in ("fapp", "flib", "fgo"))
    _commit(app, {"a.py": "def settle_account_now():\n    return apply_ledger_rules(1)\n"}, "a")
    _commit(lib, {"b.py": "def apply_ledger_rules(x):\n    return x\n"}, "b")
    _commit(golib, {"c.go": "package c\n\nfunc apply_ledger_rules() int {\n\treturn 1\n}\n"}, "c")
    for repo, name in ((lib, "flib"), (golib, "fgo"), (app, "fapp")):
        index(str(repo), name, dsn, emb, settings, scan=False)
    with psycopg.connect(dsn) as conn:
        assert [c["decl_repo"] for c in callees(conn, ["fapp", "flib", "fgo"], "settle_account_now")] == ["flib"]
        # a token that reads the Go repository but not the Python one sees no edge, nor a path through it
        assert not edge_references(conn, ["fapp", "fgo"], "apply_ledger_rules")
        assert not callees(conn, ["fapp", "fgo"], "settle_account_now")
        assert trace_flow(conn, ["fapp", "fgo"], "settle_account_now", "apply_ledger_rules") is None
        assert [r["repo"] for r in repo_map(conn, ["fapp", "flib", "fgo"])] == ["flib"]


def test_a_failed_link_leaves_the_index_committed(dsn, tmp_path, monkeypatch, capsys):
    from ragnar import xref

    def broken(conn, repo, refresh=None):
        raise RuntimeError("link exploded")

    monkeypatch.setattr(xref, "link", broken)
    repo = _new_repo(tmp_path, "linkfail")
    _commit(repo, {"a.py": "def lonely_function():\n    return 1\n"}, "a")
    r = index(str(repo), "xlinkfail", dsn, FakeEmbedder(768), load_settings(tmp_path, environ={}), scan=False)
    assert r.mode == "full" and "cross-repository links not updated" in capsys.readouterr().err
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT count(*) FROM index_state WHERE repo = 'xlinkfail'").fetchone()[0] == 1


def test_remove_takes_a_repository_and_the_edges_to_it_out(dsn, tmp_path):
    from ragnar.cleanup import remove_repo
    from ragnar.search import edge_references
    from ragnar.xref import link_all

    emb, settings = FakeEmbedder(768), load_settings(tmp_path, environ={})
    app, lib = _new_repo(tmp_path, "rmapp"), _new_repo(tmp_path, "rmlib")
    _commit(app, {"a.py": "def place_order_now():\n    return price_with_discount(1)\n"}, "a")
    _commit(lib, {"b.py": "def price_with_discount(x):\n    return x\n"}, "b")
    index(str(lib), "rmlib", dsn, emb, settings, scan=False)
    index(str(app), "rmapp", dsn, emb, settings, scan=False)
    with psycopg.connect(dsn) as conn:
        assert edge_references(conn, ["rmapp", "rmlib"], "price_with_discount")
    counted = remove_repo(dsn, "rmlib", dry_run=True)
    assert counted["code_chunk"] > 0 and counted["code_symbol"] > 0
    assert remove_repo(dsn, "rmlib") == counted
    assert remove_repo(dsn, "rmlib") is None
    link_all(dsn)
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT count(*) FROM code_chunk WHERE repo = 'rmlib'").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM index_state WHERE repo = 'rmlib'").fetchone()[0] == 0
        # the app's edge to the removed declaration goes with the next link
        assert conn.execute("SELECT count(*) FROM code_edge WHERE repo = 'rmapp' AND kind = 'xref'").fetchone()[0] == 0


def test_gc_removes_only_old_unused_rows(dsn):
    from ragnar.cleanup import collect

    with psycopg.connect(dsn) as conn:
        conn.execute("DELETE FROM summary_cache")
        conn.execute("DELETE FROM embedding_checkpoint")
        old = "now() - interval '10 days'"
        conn.execute(f"INSERT INTO summary_cache (model, source_hash, summary, created_at) VALUES "
                     f"('m', 'old-unused', 'Nobody uses this.', {old}), ('m', 'new-unused', 'Written just now.', now()), "
                     f"('m', 'old-used', 'Formats the invoice.', {old})")
        conn.execute("INSERT INTO code_chunk (repo, path, symbol, language, kind, start_line, end_line, commit_sha, "
                     "content, search_text, embedding, content_hash) SELECT 'gcdemo', 'a.py', '(summary)', 'python', "
                     "'summary', 1, 3, 'x', '# file: a.py\n# symbol: (summary)\nFormats the invoice.', 'x', "
                     "array_fill(0, ARRAY[768])::vector, 'h'")
        conn.execute(f"INSERT INTO embedding_checkpoint (model, content_hash, embedding, created_at) VALUES "
                     f"('m', 'old', '[0]', {old}), ('m', 'new', '[0]', now())")
        conn.execute("INSERT INTO code_xref_name (repo, name, family) VALUES ('gone-repo', 'something', 'python')")
    counted = collect(dsn, dry_run=True)
    assert (counted.summaries, counted.checkpoints, counted.xref_names) == (1, 1, 1)
    removed = collect(dsn)
    assert (removed.summaries, removed.checkpoints, removed.xref_names) == (1, 1, 1)
    with psycopg.connect(dsn) as conn:
        assert {r[0] for r in conn.execute("SELECT source_hash FROM summary_cache")} == {"new-unused", "old-used"}
        assert {r[0] for r in conn.execute("SELECT content_hash FROM embedding_checkpoint")} == {"new"}
        conn.execute("DELETE FROM code_chunk WHERE repo = 'gcdemo'")


def test_resize_embeddings_clears_every_index_table(dsn, tmp_path, monkeypatch):
    # runs last: it empties the module's database
    index(str(make_repo(tmp_path)), "demo", dsn, FakeEmbedder(768), load_settings(tmp_path, environ={}), scan=False, full=True)
    with psycopg.connect(dsn) as conn:
        conn.execute("INSERT INTO code_edge (repo, path, line, src_symbol, dst_name, kind, text, commit_sha) "
                     "VALUES ('demo', 'a.go', 1, '', 'thing', 'ref', 'thing()', 'x')")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RAGNAR__EMBEDDING__DIM", "768")
    assert resize_embeddings(dsn) == 768
    with psycopg.connect(dsn) as conn:
        for table in ("code_chunk", "code_symbol", "code_edge", "code_xref_name", "index_state", "embedding_checkpoint"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table
