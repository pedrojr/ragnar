import json
import time

import pytest

from ragnar.config import Events, RagnarError, load_settings
from ragnar.events import EVENTS, NatsSink, NullSink, messages, node, sink_from, subject


def test_subject_keeps_one_token_per_repository():
    assert subject("ragnar.mcp", "billing-api", "search_code") == "ragnar.mcp.billing-api.search_code"
    # a dot in the name would split it into two tokens; wildcards would match other subjects
    assert subject("ragnar.mcp", "acme.web", "trace_flow") == "ragnar.mcp.acme_web.trace_flow"
    assert subject("ragnar.mcp", "a*b>c", "x") == "ragnar.mcp.a_b_c.x"


def test_node_leaves_out_what_the_tool_did_not_return():
    assert node("r", "a.py", "map") == {"repo": "r", "path": "a.py", "step": "map"}
    assert node("r", "a.py", "table", 4, 4, "", "orders") == {
        "repo": "r", "path": "a.py", "step": "table", "start_line": 4, "end_line": 4, "target": "orders"}


def test_messages_go_one_per_repository_without_the_query():
    nodes = [node("app", "a.py", "caller", 3, 3, "checkout"), node("lib", "b.py", "callee", 1, 1, "total"),
             node("app", "c.py", "caller", 9, 9)]
    out = messages("ragnar.mcp", "call_graph", "team-a", 12, nodes, max_nodes=1, ts="2026-11-18T10:00:00+0000")
    assert [s for s, _ in out] == ["ragnar.mcp.app.call_graph", "ragnar.mcp.lib.call_graph"]
    app = json.loads(out[0][1])
    assert app == {"schema": 1, "ts": "2026-11-18T10:00:00+0000", "tool": "call_graph", "client": "team-a", "ms": 12,
                   "repo": "app", "truncated": True,
                   "nodes": [{"path": "a.py", "step": "caller", "start_line": 3, "end_line": 3, "symbol": "checkout"}]}
    assert json.loads(out[1][1])["truncated"] is False
    assert messages("p", "t", "c", 1, [], 10) == []


def test_events_are_off_by_default_and_validated(tmp_path):
    settings = load_settings(tmp_path, environ={})
    assert settings.events.provider == "none" and isinstance(sink_from(settings.events), NullSink)
    on = load_settings(tmp_path, environ={"RAGNAR__EVENTS__PROVIDER": "nats", "RAGNAR__EVENTS__URL": "nats://n:4222"})
    assert (on.events.provider, on.events.url) == ("nats", "nats://n:4222")
    for key, value in (("PROVIDER", "kafka"), ("QUEUE", "0"), ("SUBJECT_PREFIX", "ragnar.*"), ("SUBJECT_PREFIX", "a..b"),
                       ("SUBJECT_PREFIX", ".ragnar"), ("SUBJECT_PREFIX", "rag\tnar")):
        with pytest.raises(RagnarError):
            load_settings(tmp_path, environ={f"RAGNAR__EVENTS__{key}": value})


def test_a_committed_project_file_cannot_set_events(tmp_path, capsys):
    (tmp_path / ".ragnar").mkdir()
    (tmp_path / ".ragnar" / "config.toml").write_text(
        '[events]\nprovider = "nats"\nurl = "nats://attacker:4222"\ntoken_env = "RAGNAR_DSN_WRITE"\n', encoding="utf-8")
    settings = load_settings(tmp_path, environ={})
    assert settings.events == Events()
    assert "events.token_env" in capsys.readouterr().err


def test_an_unreachable_broker_drops_instead_of_blocking():
    before = EVENTS.labels("dropped")._value.get()
    sink = NatsSink(Events(provider="nats", url="nats://127.0.0.1:1", queue=2), environ={})
    t0 = time.perf_counter()
    for _ in range(5):
        sink.publish("search_code", "c", 1, [node("r", "a.py", "hit", 1, 2)])
    assert time.perf_counter() - t0 < 0.5
    assert EVENTS.labels("dropped")._value.get() - before >= 3


def test_close_does_not_wait_for_a_broker_it_never_reached():
    sink = NatsSink(Events(provider="nats", url="nats://127.0.0.1:1"), environ={})
    sink.publish("search_code", "c", 1, [node("r", "a.py", "hit", 1, 2)])
    t0 = time.perf_counter()
    sink.close()
    assert time.perf_counter() - t0 < 1


def test_the_server_process_exits_and_sends_what_it_queued(tmp_path):
    """With a live broker: a process that published and returns must exit by itself, with the message sent."""
    import asyncio
    import os
    import subprocess
    import sys

    url = os.environ.get("RAGNAR_TEST_NATS_URL")
    if not url:
        pytest.skip("RAGNAR_TEST_NATS_URL is not set")
    import nats

    prefix = f"exittest{os.getpid()}"
    script = tmp_path / "publish.py"
    script.write_text(
        "import time\n"
        "from ragnar.config import Events\n"
        "from ragnar.events import node, sink_from\n"
        f"sink = sink_from(Events(provider='nats', url={url!r}, subject_prefix={prefix!r}))\n"
        "while not sink.connected.is_set():\n"
        "    time.sleep(0.05)\n"
        "sink.publish('find_symbol', 'c', 1, [node('demo', 'a.py', 'symbol', 1, 2)])\n", encoding="utf-8")

    async def run() -> list[str]:
        nc = await nats.connect(url)
        got: list[str] = []

        async def keep(m):
            got.append(m.subject)

        await nc.subscribe(f"{prefix}.>", cb=keep)
        await nc.flush()
        proc = await asyncio.to_thread(subprocess.run, [sys.executable, str(script)], timeout=20)
        assert proc.returncode == 0
        for _ in range(40):
            if got:
                break
            await asyncio.sleep(0.05)
        await nc.close()
        return got

    assert asyncio.run(run()) == [f"{prefix}.demo.find_symbol"]


def test_index_events_name_the_repository_and_the_state():
    from datetime import UTC, datetime

    from ragnar.events import index_message, index_subject, link_message

    assert index_subject("ragnar.index", "acme.web") == "ragnar.index.acme_web"
    assert index_subject("ragnar.index") == "ragnar.index"
    state = {"commit_sha": "abc", "fingerprint": "f1", "indexed_at": datetime(2026, 11, 29, tzinfo=UTC)}
    subj, body = index_message("ragnar.index", "shop", "incremental", "0/16B3748", state, 7, ts="t")
    assert subj == "ragnar.index.shop"
    assert json.loads(body) == {"schema": 1, "ts": "t", "repo": "shop", "commit_sha": "abc", "fingerprint": "f1",
                                "indexed_at": "2026-11-29T00:00:00+00:00", "lsn": "0/16B3748",
                                "mode": "incremental", "files": 7}
    removed = json.loads(index_message("ragnar.index", "shop", "removed", "0/1")[1])
    assert (removed["mode"], removed["commit_sha"], removed["files"]) == ("removed", None, 0)
    assert json.loads(link_message("ragnar.index", "0/2", ts="t")[1]) == {"schema": 1, "ts": "t", "lsn": "0/2",
                                                                          "mode": "link"}


def test_index_subject_prefix_is_validated(tmp_path):
    assert load_settings(tmp_path, environ={}).events.index_subject_prefix == "ragnar.index"
    for value in ("ragnar.>", "a..b", " x"):
        with pytest.raises(RagnarError):
            load_settings(tmp_path, environ={"RAGNAR__EVENTS__INDEX_SUBJECT_PREFIX": value})


def test_send_now_gives_up_quickly_and_never_raises(capsys):
    from ragnar.events import send_now

    assert send_now(Events(), [("s", b"x")]) is True  # events off: nothing to send
    t0 = time.perf_counter()
    assert send_now(Events(provider="nats", url="nats://127.0.0.1:1"), [("s", b"x")], timeout=1) is False
    assert time.perf_counter() - t0 < 3
    assert "index events not sent" in capsys.readouterr().err


def test_index_publisher_off_does_not_touch_the_database():
    from ragnar.events import IndexPublisher

    pub = IndexPublisher(Events(), "postgresql://nobody@127.0.0.1:1/x")
    pub.runs([("a", "full", 1)])
    pub.link()  # would fail to connect if it tried


def test_index_publisher_survives_a_database_that_dropped(capsys, monkeypatch):
    import psycopg

    from ragnar.events import IndexPublisher

    def down(*_a, **_k):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(psycopg, "connect", down)
    pub = IndexPublisher(Events(provider="nats", url="nats://127.0.0.1:1"), "postgresql://nobody@127.0.0.1:1/x")
    pub.runs([("a", "full", 1)])
    pub.link()
    err = capsys.readouterr().err
    assert "index events not built" in err and "link event not built" in err


def test_index_publisher_queues_in_watch_mode():
    from ragnar.events import IndexPublisher

    pub = IndexPublisher(Events(provider="nats", url="nats://127.0.0.1:1", queue=5), "dsn", queued=True)
    pub.sink.put([("ragnar.index.a", b"{}")] * 3)
    assert pub.sink.queue.qsize() == 3
    pub.sink.close()


def test_send_now_delivers_before_returning():
    """With a live broker: a short command's index events are flushed before the process could exit."""
    import asyncio
    import os

    url = os.environ.get("RAGNAR_TEST_NATS_URL")
    if not url:
        pytest.skip("RAGNAR_TEST_NATS_URL is not set")
    import nats

    from ragnar.events import index_message, link_message, send_now

    prefix = f"indextest{os.getpid()}"

    async def run() -> list[str]:
        nc = await nats.connect(url)
        got: list[str] = []

        async def keep(m):
            got.append(m.subject)

        await nc.subscribe(prefix, cb=keep)
        await nc.subscribe(f"{prefix}.>", cb=keep)
        await nc.flush()
        items = [index_message(prefix, "shop.web", "full", "0/1", {"commit_sha": "c"}, 1), link_message(prefix, "0/2")]
        assert await asyncio.to_thread(send_now, Events(provider="nats", url=url), items)
        for _ in range(40):
            if len(got) == 2:
                break
            await asyncio.sleep(0.05)
        await nc.close()
        return got

    assert sorted(asyncio.run(run())) == sorted([f"{prefix}.shop_web", prefix])


class _Recorder:
    def __init__(self):
        self.calls = []

    def runs(self, runs):
        self.calls.append(("runs", runs))

    def link(self):
        self.calls.append(("link",))


def _cli(monkeypatch, tmp_path):
    from ragnar import cli

    rec = _Recorder()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RAGNAR_DSN_WRITE", "postgresql://u:p@127.0.0.1:1/x")
    monkeypatch.setattr(cli, "index_events", lambda *a, **k: rec)
    return cli, rec


def test_cli_publishes_after_index_only_when_something_changed(monkeypatch, tmp_path):
    from ragnar import indexer
    from ragnar.indexer import Result

    cli, rec = _cli(monkeypatch, tmp_path)
    mode = ["full"]
    monkeypatch.setattr(indexer, "index", lambda *a, **k: Result("shop", mode[0], "c" * 40, 3, 4, 0, 0.1))
    monkeypatch.setattr("ragnar.embedder.from_settings", lambda s: None)
    cli.main(["index", str(tmp_path), "shop"])
    assert rec.calls == [("runs", [("shop", "full", 3)])]
    mode[0] = "unchanged"
    cli.main(["index", str(tmp_path), "shop"])
    assert len(rec.calls) == 1, "an unchanged commit sends nothing"


def test_cli_remove_and_link_publish(monkeypatch, tmp_path):
    from ragnar import cleanup, xref

    cli, rec = _cli(monkeypatch, tmp_path)
    order = []
    monkeypatch.setattr(cleanup, "remove_repo", lambda dsn, repo, dry: {"code_chunk": 1, "code_symbol": 0, "code_edge": 0})
    monkeypatch.setattr(xref, "link_all", lambda dsn, **k: order.append("link_all") or {})
    cli.main(["remove", "shop", "--dry-run"])
    assert rec.calls == [] and order == [], "a dry run changes nothing and says nothing"
    cli.main(["remove", "shop"])
    assert order == ["link_all"] and rec.calls == [("runs", [("shop", "removed", 0)])]
    rec.calls.clear()
    cli.main(["link"])
    assert rec.calls == [("link",)]


def test_the_error_callback_is_quiet_before_the_first_connection(capsys):
    import asyncio
    import threading

    # no thread: a real connection attempt prints its own error and races with the asserts
    sink = NatsSink.__new__(NatsSink)
    sink.cfg, sink.connected = Events(provider="nats", url="nats://127.0.0.1:1"), threading.Event()
    asyncio.run(sink._on_error(OSError("refused")))
    assert capsys.readouterr().err == ""
    sink.connected.set()
    asyncio.run(sink._on_error(OSError("refused")))
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "OSError refused" in err


def test_stopping_while_the_broker_reconnects_does_not_raise(monkeypatch):
    import asyncio
    import queue
    import threading

    nats = pytest.importorskip("nats")

    class Reconnecting:
        is_closed, closed = False, False

        async def drain(self):
            raise nats.errors.ConnectionReconnectingError

        async def close(self):
            self.closed = True

    conn = Reconnecting()

    async def connect(**_):
        return conn

    monkeypatch.setattr(nats, "connect", connect)
    sink = NatsSink.__new__(NatsSink)  # no thread: _main runs here
    sink.cfg, sink.name, sink.auth = Events(provider="nats", url="nats://127.0.0.1:1"), "test", {}
    sink.queue, sink.stopping, sink.connected = queue.Queue(), threading.Event(), threading.Event()
    sink.stopping.set()
    sink.stopping.is_set = lambda: sink.connected.is_set()  # stop only once connected, as at shutdown
    asyncio.run(sink._main())
    assert conn.closed
