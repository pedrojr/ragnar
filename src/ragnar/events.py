"""Graph access events: where in the index each MCP tool call read, published to NATS.

One message per repository a call touched, on the subject <subject_prefix>.<repo>.<tool>, so a consumer
subscribes by topic: ragnar.mcp.billing.> for one repository, ragnar.mcp.*.trace_flow for one tool.
The message lists the nodes the call returned (file, symbol, lines, and the step that reached them),
never the query text.

Publishing only observes. A call puts its messages on a bounded queue and returns; a thread with its own
event loop sends them. When NATS is down or slow, the queue fills and new messages are dropped and
counted (ragnar_events_total{result="dropped"}): a tool call never waits for the broker.

The indexer publishes index events on <index_subject_prefix>.<repo> after each run, once the index and
the cross-repository edges are committed, so a consumer such as kg rebuilds its view without polling.
`ragnar sync --watch` queues them like the MCP server; the short commands (index, remove, link and a single
sync pass) send them before exiting and wait at most two seconds. The index never waits for, nor fails
because of, the broker.
"""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import json
import os
import queue
import sys
import threading
import time
from collections.abc import Mapping

from prometheus_client import Counter

from .config import Events

EVENTS = Counter("ragnar_events_total", "Graph access events", ["result"])
SCHEMA = 1
# NATS subjects are tokens split by "."; a repository name may hold a dot
NOT_IN_TOKEN = str.maketrans({".": "_", "*": "_", ">": "_", " ": "_"})


def subject(prefix: str, repo: str, tool: str) -> str:
    return f"{prefix}.{repo.translate(NOT_IN_TOKEN)}.{tool}"


def index_subject(prefix: str, repo: str | None = None) -> str:
    """<prefix>.<repo> for a repository; the bare prefix for a link run, which touches every repository."""
    return prefix if repo is None else f"{prefix}.{repo.translate(NOT_IN_TOKEN)}"


def index_message(prefix: str, repo: str, mode: str, lsn: str | None, state: Mapping | None = None,
                  files: int = 0, ts: str | None = None) -> tuple[str, bytes]:
    """mode: full | incremental | removed. state: the repository's index_state row (commit_sha, fingerprint,
    indexed_at); None for removed. lsn: the primary's WAL position after the last commit, so a reader of a
    replica waits until the replica has replayed it."""
    state = state or {}
    indexed_at = state.get("indexed_at")
    payload = {"schema": SCHEMA, "ts": ts or time.strftime("%Y-%m-%dT%H:%M:%S%z"), "repo": repo,
               "commit_sha": state.get("commit_sha"), "fingerprint": state.get("fingerprint"),
               "indexed_at": indexed_at.isoformat() if hasattr(indexed_at, "isoformat") else indexed_at,
               "lsn": lsn, "mode": mode, "files": files}
    return index_subject(prefix, repo), json.dumps(payload, ensure_ascii=False).encode()


def link_message(prefix: str, lsn: str | None, ts: str | None = None) -> tuple[str, bytes]:
    payload = {"schema": SCHEMA, "ts": ts or time.strftime("%Y-%m-%dT%H:%M:%S%z"), "lsn": lsn, "mode": "link"}
    return index_subject(prefix), json.dumps(payload).encode()


def index_messages(dsn: str, prefix: str, runs: list[tuple[str, str, int]]) -> list[tuple[str, bytes]]:
    """Reads the committed state of each (repo, mode, files) run and the WAL position, and builds the
    messages. A repository missing from index_state is reported as removed."""
    import psycopg

    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as conn:
        lsn = str(conn.execute("SELECT pg_current_wal_lsn()").fetchone()[0])
        rows = {r[0]: {"commit_sha": r[1], "fingerprint": r[2], "indexed_at": r[3]} for r in conn.execute(
            "SELECT repo, commit_sha, fingerprint, indexed_at FROM index_state WHERE repo = ANY(%s)",
            ([repo for repo, _, _ in runs],))}
    return [index_message(prefix, repo, mode if repo in rows else "removed", lsn, rows.get(repo), files)
            for repo, mode, files in runs]


def wal_lsn(dsn: str) -> str:
    import psycopg

    with psycopg.connect(dsn, autocommit=True, connect_timeout=5) as conn:
        return str(conn.execute("SELECT pg_current_wal_lsn()").fetchone()[0])


def auth_from(cfg: Events, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    environ = os.environ if environ is None else environ
    return {k: environ[name] for k, name in (("user", cfg.user_env), ("password", cfg.password_env),
                                             ("token", cfg.token_env)) if name and environ.get(name)}


def send_now(cfg: Events, items: list[tuple[str, bytes]], timeout: float = 2) -> bool:
    """Publishes and flushes before returning, for a process about to exit. Gives up after `timeout`
    seconds with a warning: the index is already committed and a consumer's poller catches up."""
    if cfg.provider != "nats" or not items:
        return True

    async def run() -> None:
        import nats

        nc = await nats.connect(servers=[cfg.url], connect_timeout=timeout, max_reconnect_attempts=0,
                                allow_reconnect=False, name="ragnar-indexer", **auth_from(cfg))
        try:
            for item in items:
                await nc.publish(*item)
            await nc.flush(timeout=timeout)
        finally:
            await nc.close()

    try:
        asyncio.run(asyncio.wait_for(run(), timeout))
        EVENTS.labels("published").inc(len(items))
        return True
    except Exception as exc:  # noqa: BLE001 - any failure: warn, the command still succeeds
        EVENTS.labels("dropped").inc(len(items))
        print(f"events: index events not sent to {cfg.url}: {type(exc).__name__} {exc}".rstrip(),
              file=sys.stderr, flush=True)
        return False


def node(repo: str, path: str, step: str, start_line: int | None = None, end_line: int | None = None,
         symbol: str | None = None, target: str | None = None) -> dict:
    """A place a tool call returned. step: how the call reached it (hit, symbol, reference, caller,
    callee, trace, table, map, outline, read)."""
    out = {"repo": repo, "path": path, "step": step, "start_line": start_line, "end_line": end_line,
           "symbol": symbol or None, "target": target}
    return {k: v for k, v in out.items() if v is not None}


def messages(prefix: str, tool: str, client: str, ms: int, nodes: list[dict], max_nodes: int,
             ts: str | None = None) -> list[tuple[str, bytes]]:
    """(subject, payload) per repository touched, in the order the call returned them."""
    by_repo: dict[str, list[dict]] = {}
    for n in nodes:
        by_repo.setdefault(n["repo"], []).append({k: v for k, v in n.items() if k != "repo"})
    ts = ts or time.strftime("%Y-%m-%dT%H:%M:%S%z")
    out = []
    for repo, found in by_repo.items():
        payload = {"schema": SCHEMA, "ts": ts, "tool": tool, "client": client, "ms": ms, "repo": repo,
                   "nodes": found[:max_nodes], "truncated": len(found) > max_nodes}
        out.append((subject(prefix, repo, tool), json.dumps(payload, ensure_ascii=False).encode()))
    return out


class NullSink:
    def publish(self, tool: str, client: str, ms: int, nodes: list[dict]) -> None:
        pass

    def put(self, items: list[tuple[str, bytes]]) -> None:
        pass

    def close(self) -> None:
        pass


class NatsSink:
    """Sends from a daemon thread. Reconnects on its own; drops what does not fit the queue."""

    def __init__(self, cfg: Events, environ: Mapping[str, str] | None = None, name: str = "ragnar-mcp"):
        self.cfg = cfg
        self.name = name
        self.auth = auth_from(cfg, environ)
        self.queue: queue.Queue = queue.Queue(maxsize=cfg.queue)
        self.stopping = threading.Event()
        self.connected = threading.Event()
        self.thread = threading.Thread(target=lambda: asyncio.run(self._main()), name="ragnar-events", daemon=True)
        self.thread.start()

    def publish(self, tool: str, client: str, ms: int, nodes: list[dict]) -> None:
        for item in messages(self.cfg.subject_prefix, tool, client, ms, nodes, self.cfg.max_nodes):
            try:
                self.queue.put_nowait(item)
            except queue.Full:
                EVENTS.labels("dropped").inc()

    def put(self, items: list[tuple[str, bytes]]) -> None:
        """Queues ready (subject, payload) pairs, such as index events; never waits."""
        for item in items:
            try:
                self.queue.put_nowait(item)
            except queue.Full:
                EVENTS.labels("dropped").inc()

    def close(self, timeout: float = 5) -> None:
        """Sends what is queued and disconnects. Without a connection there is nothing to wait for."""
        self.stopping.set()
        if self.connected.is_set():
            self.thread.join(timeout=timeout)

    async def _on_error(self, exc: Exception) -> None:
        # nats-py prints a traceback per failed reconnection by default: one line is enough, it keeps retrying.
        # Before the first connection the loop below already said it once.
        if not self.connected.is_set():
            return
        print(f"events: {self.cfg.url}: {type(exc).__name__} {exc}".rstrip(), file=sys.stderr, flush=True)

    async def _main(self) -> None:
        import nats  # the events extra; imported here so the server starts without it when events are off

        nc = None
        warned = False
        while True:
            if nc is None:
                if self.stopping.is_set():
                    return
                try:
                    nc = await nats.connect(servers=[self.cfg.url], connect_timeout=5, max_reconnect_attempts=-1,
                                            reconnect_time_wait=2, name=self.name, error_cb=self._on_error,
                                            **self.auth)
                    self.connected.set()
                    warned = False
                except Exception as exc:  # noqa: BLE001 - any failure means: try again later
                    if not warned:
                        print(f"events: cannot reach {self.cfg.url}: {exc}; retrying", file=sys.stderr, flush=True)
                        warned = True
                    await asyncio.sleep(5)
                    continue
            # Never a blocking get in an executor: its worker thread is not a daemon, and the process could
            # not exit while it waits. A short poll keeps the loop free and sees the stop flag.
            try:
                item = self.queue.get_nowait()
            except queue.Empty:
                if self.stopping.is_set():
                    try:
                        await nc.drain()
                    except Exception:  # noqa: BLE001 - reconnecting or closed: the buffered messages are lost, uncounted
                        with contextlib.suppress(Exception):
                            await nc.close()
                    return
                await asyncio.sleep(0.05)
                continue
            try:
                await nc.publish(*item)
                EVENTS.labels("published").inc()
            except Exception:  # noqa: BLE001 - a full outbound buffer while reconnecting, a closed connection
                EVENTS.labels("dropped").inc()
                if nc.is_closed:
                    nc = None
                    self.connected.clear()


def sink_from(cfg: Events, name: str = "ragnar-mcp") -> NullSink | NatsSink:
    if cfg.provider != "nats":
        return NullSink()
    sink = NatsSink(cfg, name=name)
    atexit.register(sink.close)  # the queued messages go out when the server stops
    return sink


class IndexPublisher:
    """Index events of one indexer process. queued: the long-running `sync --watch` uses a NatsSink and
    never waits; otherwise each batch is sent at once with send_now, before the process exits."""

    def __init__(self, cfg: Events, dsn: str, queued: bool = False):
        self.cfg, self.dsn = cfg, dsn
        self.sink = sink_from(cfg, name="ragnar-indexer") if queued else None

    @property
    def on(self) -> bool:
        return self.cfg.provider == "nats"

    def _send(self, items: list[tuple[str, bytes]]) -> None:
        if self.sink is not None:
            self.sink.put(items)
        else:
            send_now(self.cfg, items)

    def runs(self, runs: list[tuple[str, str, int]]) -> None:
        """(repo, mode, files) per repository that changed, after its index and links are committed."""
        if not self.on or not runs:
            return
        try:
            items = index_messages(self.dsn, self.cfg.index_subject_prefix, runs)
        except Exception as exc:  # noqa: BLE001 - the database dropped after the commit: nothing to tell
            print(f"events: index events not built: {exc}", file=sys.stderr, flush=True)
            return
        self._send(items)

    def link(self) -> None:
        if not self.on:
            return
        try:
            lsn = wal_lsn(self.dsn)
        except Exception as exc:  # noqa: BLE001
            print(f"events: link event not built: {exc}", file=sys.stderr, flush=True)
            return
        self._send([link_message(self.cfg.index_subject_prefix, lsn)])
