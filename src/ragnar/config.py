"""Settings, resolved in this order (last wins):

defaults < preset < .ragnar/config.toml < .rag/config.local.toml < RAGNAR__SECTION__KEY environment variables.

A project keeps what the team versions in .ragnar/ and what stays on one machine in .rag/,
which git ignores: personal overrides, the .env file the CLI loads, and generated reports.

Secrets never live in the files: a section names the environment variable that holds
the key (api_key_env). Reads and writes use separate DSNs: only the indexer and the
migrations receive RAGNAR_DSN_WRITE (primary); the MCP server receives only
RAGNAR_DSN_READ (replicas).
"""

from __future__ import annotations

import codecs
import dataclasses
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

CONFIG_DIR = ".ragnar"  # versioned with the project
LOCAL_DIR = ".rag"  # git-ignored: personal overrides, secrets, generated output
CONFIG_FILE = f"{CONFIG_DIR}/config.toml"  # a posix path: the indexer also reads it from a commit
LOCAL_CONFIG_FILE = f"{LOCAL_DIR}/config.local.toml"
ENV_FILE = f"{LOCAL_DIR}/.env"
CHUNKER_VERSION = 7  # bump when chunk boundaries or chunk fields change: forces a full reindex


class RagnarError(Exception):
    """Expected error: the message reaches the user or the model as it is."""


URL_CREDENTIALS = re.compile(r"(?<=://)[^/@\s]+@")


def scrub(text: str) -> str:
    """Removes credentials embedded in URLs from a message."""
    return URL_CREDENTIALS.sub("***@", text)


def env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None or value == "":
        raise RagnarError(f"set the environment variable {name}")
    return value


def read_dsn() -> str:
    return env("RAGNAR_DSN_READ")


def write_dsn() -> str:
    return env("RAGNAR_DSN_WRITE")


@dataclass(frozen=True)
class Project:
    name: str = ""
    branch: str = "main"
    preset: str = "balanced"
    languages: tuple[str, ...] = ()  # empty: every language in the registry


@dataclass(frozen=True)
class Index:
    include: tuple[str, ...] = ()  # extra globs, indexed with the line-window chunker
    exclude: tuple[str, ...] = ()
    max_file_kb: int = 2048  # legacy units reach megabytes, and they are what people need to find
    chunk_budget: int = 1800  # non-whitespace characters per chunk
    window_lines: int = 80  # line-window chunker, for files without a grammar
    window_overlap: int = 10
    index_tests: bool = True
    index_docs: bool = True
    index_agent_notes: bool = False  # AGENTS.md, CLAUDE.md, copilot-instructions: agents already read them
    secret_scan: bool = True
    secret_action: str = "fail"  # fail: stop the run | skip: leave the files with findings out
    legacy_encoding: str = "cp1252"  # fallback for sources that are not UTF-8
    summary_exclude: tuple[str, ...] = ()  # globs, or directories ending in /, left out of file summaries


@dataclass(frozen=True)
class Embedding:
    provider: str = "http"  # http | fake
    url: str = "http://127.0.0.1:8001/v1"
    model: str = "jinaai/jina-embeddings-v2-base-code"
    api_key_env: str = "RAGNAR_EMBEDDING_API_KEY"
    dim: int = 768
    send_dimensions: bool = False  # send "dimensions" for models with shortened vectors
    doc_prefix: str = ""
    query_prefix: str = ""
    batch: int = 16
    concurrency: int = 2


@dataclass(frozen=True)
class Retrieval:
    mode: str = "hybrid"  # hybrid | vector | lexical
    default_k: int = 5
    candidates: int = 50  # per list, before fusion
    rrf_k: int = 30
    vector_weight: float = 1.0
    lexical_weight: float = 1.0
    symbol_weight: float = 1.0  # exact symbol names in the query; 0 turns it off
    file_weight: float = 2.0  # files holding the query words across chunks; 0 turns it off
    literal_weight: float = 1.0  # quoted text in the question: chunks whose literals hold it; 0 turns it off
    graph_weight: float = 0.0  # neighbors of the best hits in the code graph; 0 turns it off
    graph_seeds: int = 5  # best hits whose neighbors join the graph list
    doc_weight: float = 0.5  # scales the fused score of documentation hits; below 1, code wins ties
    rank_normalization: int = 1  # ts_rank length normalization: 1 divides by 1 + log(length), 2 by length
    ef_search: int = 100
    max_chunks_per_file: int = 3  # 0 turns it off
    diversity: float = 0.0  # 0 = pure relevance, 1 = pure novelty (MMR)
    neighbor_chunks: int = 0  # adjacent chunks added around each hit
    max_context_tokens: int = 2000  # 0 turns it off. In real agent sessions, 4000 made the agent read more context
    reference_hits: int = 8  # hits that did not fit, returned as path and symbol only
    excerpts: bool = True  # hits after the first keep only the lines around the query words


@dataclass(frozen=True)
class Rerank:
    provider: str = "none"  # none | http
    url: str = ""
    model: str = ""
    api_key_env: str = "RAGNAR_RERANK_API_KEY"
    candidates: int = 30


@dataclass(frozen=True)
class Query:
    strategy: str = "none"  # none | multi_query | hyde
    variants: int = 3


@dataclass(frozen=True)
class Contextual:
    enabled: bool = False
    max_file_chars: int = 20000
    concurrency: int = 4


@dataclass(frozen=True)
class Summaries:
    enabled: bool = False  # one model call per file the first time; cached by file content afterwards
    min_lines: int = 30  # shorter files explain themselves
    max_chars: int = 12000  # of the file sent to the model
    concurrency: int = 4
    exclude: tuple[str, ...] = ()  # globs, or directories ending in /, left out of file summaries
    language: str = ""  # language the summaries are written in, e.g. "Brazilian Portuguese"; empty: the model picks
    # Seconds per model call. Summaries run at index time, often on a local model that queues requests,
    # so they get more time than llm.timeout, which guards searches. 0: use llm.timeout.
    timeout: float = 300.0
    # The model that writes the summaries. Empty keys fall back to [llm]. Setting provider here
    # makes the section stand alone: url and model then come from the provider defaults, not [llm].
    provider: str = ""  # "" | openai | ollama | anthropic
    url: str = ""
    model: str = ""
    api_key_env: str = ""


@dataclass(frozen=True)
class Llm:
    provider: str = "openai"  # openai: any /chat/completions endpoint | ollama | anthropic
    url: str = ""  # empty: the provider default (see PROVIDERS)
    model: str = ""  # empty: the provider default (see PROVIDERS)
    api_key_env: str = "RAGNAR_LLM_API_KEY"
    temperature: float = 0.0
    max_tokens: int = 300
    timeout: float = 60.0


@dataclass(frozen=True)
class Events:
    """Graph access events of the MCP server and index events of the indexer (ragnar.events). Never the
    repository's: a committed .ragnar/config.toml cannot set them."""
    provider: str = "none"  # none | nats
    url: str = "nats://127.0.0.1:4222"
    subject_prefix: str = "ragnar.mcp"  # subject: <prefix>.<repo>.<tool>
    index_subject_prefix: str = "ragnar.index"  # indexer: <prefix>.<repo> per repository; <prefix> after a link
    user_env: str = "RAGNAR_NATS_USER"  # credentials, read from the environment when set
    password_env: str = "RAGNAR_NATS_PASSWORD"
    token_env: str = "RAGNAR_NATS_TOKEN"
    queue: int = 10000  # messages waiting to be sent; beyond it new ones are dropped and counted
    max_nodes: int = 200  # nodes per message


@dataclass(frozen=True)
class Settings:
    project: Project = field(default_factory=Project)
    index: Index = field(default_factory=Index)
    embedding: Embedding = field(default_factory=Embedding)
    retrieval: Retrieval = field(default_factory=Retrieval)
    rerank: Rerank = field(default_factory=Rerank)
    query: Query = field(default_factory=Query)
    contextual: Contextual = field(default_factory=Contextual)
    summaries: Summaries = field(default_factory=Summaries)
    llm: Llm = field(default_factory=Llm)
    events: Events = field(default_factory=Events)


PRESETS: dict[str, dict[str, dict[str, Any]]] = {
    "economy": {"retrieval": {"default_k": 3, "max_context_tokens": 1000, "max_chunks_per_file": 2}},
    "balanced": {},
    "precise": {"retrieval": {"default_k": 10, "candidates": 100, "ef_search": 200, "neighbor_chunks": 1,
                              "diversity": 0.2, "max_context_tokens": 8000}},
}
SECTIONS = {f.name: f.default_factory for f in dataclasses.fields(Settings)}
CHOICES = {
    ("project", "preset"): tuple(PRESETS),
    ("embedding", "provider"): ("http", "fake"),
    ("index", "secret_action"): ("fail", "skip"),
    ("retrieval", "mode"): ("hybrid", "vector", "lexical"),
    ("rerank", "provider"): ("none", "http"),
    ("query", "strategy"): ("none", "multi_query", "hyde"),
    ("llm", "provider"): ("openai", "ollama", "anthropic"),
    ("summaries", "provider"): ("", "openai", "ollama", "anthropic"),
    ("events", "provider"): ("none", "nats"),
}
# Chat providers: (default url, default model). openai has no defaults: any compatible endpoint
# (vLLM, LiteLLM, a hosted API) needs both. ollama talks to its OpenAI-compatible /v1 API;
# anthropic talks to the Messages API.
PROVIDERS: dict[str, tuple[str, str]] = {
    "openai": ("", ""),
    "ollama": ("http://127.0.0.1:11434/v1", "qwen3:8b"),
    "anthropic": ("https://api.anthropic.com/v1", "claude-haiku-5-5"),
}
# A repository may tune how it is chunked, but it never picks endpoints or turns off
# the secret scan: the index worker runs with credentials the repository does not own.
# NATS subject: tokens of printable characters joined by single dots, no wildcards
SUBJECT = re.compile(r"[^\s.*>]+(?:\.[^\s.*>]+)*")
SERVER_OWNED = {"secret_scan", "secret_action"}
REPO_OWNED = {"index": {f.name for f in dataclasses.fields(Index)} - SERVER_OWNED}


def _coerce(section: str, key: str, type_name: str, value: Any) -> Any:
    wrong = RagnarError(f"{section}.{key} must be {type_name}, got {value!r}")
    if type_name == "bool":
        if isinstance(value, str) and value.lower() in ("true", "false"):
            return value.lower() == "true"
        if not isinstance(value, bool):
            raise wrong
        return value
    if type_name == "int":
        if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
            raise wrong  # int(true) is 1 and int(3.9) is 3: both hide a mistake
        try:
            return int(value)
        except (TypeError, ValueError):
            raise wrong from None
    if type_name == "float":
        try:
            return float(value)
        except (TypeError, ValueError):
            raise wrong from None
    if type_name == "str":
        return str(value)
    if isinstance(value, str):
        value = [v.strip() for v in value.split(",") if v.strip()]
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
        raise wrong
    return tuple(value)


def _build(values: dict[str, dict[str, Any]]) -> Settings:
    sections = {}
    for name, factory in SECTIONS.items():
        data = dict(values.get(name, {}))
        known = {f.name: f for f in dataclasses.fields(factory)}
        unknown = sorted(set(data) - set(known))
        if unknown:
            raise RagnarError(f"unknown setting {name}.{unknown[0]}; valid keys: {', '.join(sorted(known))}")
        kwargs = {k: _coerce(name, k, str(known[k].type).split("[")[0].replace("tuple", "list"), v)
                  for k, v in data.items()}
        sections[name] = factory(**kwargs)
    unknown = sorted(set(values) - set(SECTIONS))
    if unknown:
        raise RagnarError(f"unknown section [{unknown[0]}]; valid sections: {', '.join(SECTIONS)}")
    settings = Settings(**sections)
    _validate(settings)
    return settings


def _validate(s: Settings) -> None:
    for (section, key), allowed in CHOICES.items():
        value = getattr(getattr(s, section), key)
        if value not in allowed:
            raise RagnarError(f"{section}.{key} must be one of {', '.join(allowed)}, got {value!r}")
    if s.retrieval.rank_normalization not in (0, 1, 2, 4, 8, 16, 32):
        raise RagnarError("retrieval.rank_normalization must be a ts_rank normalization flag: 0, 1, 2, 4, 8, 16 or 32")
    if s.retrieval.doc_weight < 0:
        raise RagnarError("retrieval.doc_weight must not be negative")
    if not 0 <= s.retrieval.diversity <= 1:
        raise RagnarError("retrieval.diversity must be between 0 and 1")
    if s.rerank.provider == "http" and not (s.rerank.url and s.rerank.model):
        raise RagnarError("rerank.provider = http requires rerank.url and rerank.model")
    chat = chat_settings(s)
    if (s.query.strategy != "none" or s.contextual.enabled) and not (chat.url and chat.model):
        raise RagnarError("query.strategy and contextual.enabled require llm.url and llm.model "
                          "(or llm.provider = ollama | anthropic)")
    summary = summary_settings(s)
    if s.summaries.enabled and not (summary.url and summary.model):
        raise RagnarError("summaries.enabled requires a chat model: set summaries.provider (ollama | anthropic), "
                          "or summaries.url and summaries.model, or the same keys in [llm]")
    if s.summaries.timeout < 0 or s.llm.timeout <= 0:
        raise RagnarError("llm.timeout must be positive, and summaries.timeout positive or 0 (use llm.timeout)")
    if min(s.index.max_file_kb, s.index.chunk_budget, s.index.window_lines) < 1 or s.index.window_overlap < 0:
        raise RagnarError("index.max_file_kb, index.chunk_budget and index.window_lines must be positive, "
                          "and index.window_overlap 0 or more")
    small = [name for name, value in (("embedding.batch", s.embedding.batch), ("embedding.dim", s.embedding.dim),
                                      ("retrieval.default_k", s.retrieval.default_k),
                                      ("retrieval.candidates", s.retrieval.candidates),
                                      ("query.variants", s.query.variants)) if value < 1]
    if small:
        raise RagnarError(f"{small[0]} must be 1 or more")
    if s.events.queue < 1 or s.events.max_nodes < 1:
        raise RagnarError("events.queue and events.max_nodes must be 1 or more")
    if not SUBJECT.fullmatch(s.events.index_subject_prefix):
        raise RagnarError("events.index_subject_prefix must be NATS subject tokens joined by dots, such as "
                          "ragnar.index, without spaces, wildcards or empty tokens")
    if not SUBJECT.fullmatch(s.events.subject_prefix):
        raise RagnarError("events.subject_prefix must be NATS subject tokens joined by dots, such as ragnar.mcp, "
                          "without spaces, wildcards or empty tokens")
    if s.index.window_overlap >= s.index.window_lines:
        raise RagnarError("index.window_overlap must be smaller than index.window_lines")
    if s.project.languages:
        from .languages import BY_NAME  # lazy: the registry loads tree-sitter, which settings do not need

        unknown = [name for name in s.project.languages if name not in BY_NAME]
        if unknown:
            raise RagnarError(f"project.languages: unknown {', '.join(map(repr, unknown))}; "
                              f"valid names: {', '.join(sorted(BY_NAME))}")
    try:
        # hex, rot13 and base64 are codecs too, but not text encodings: decoding with them raises later
        text_codec = getattr(codecs.lookup(s.index.legacy_encoding), "_is_text_encoding", True)
    except LookupError:
        text_codec = False
    if not text_codec:
        raise RagnarError(f"index.legacy_encoding: unknown encoding {s.index.legacy_encoding!r}") from None


def chat_settings(s: Settings) -> Llm:
    """[llm] with the provider defaults filled in: the model for query strategies and contextual retrieval."""
    url, model = PROVIDERS[s.llm.provider]
    return dataclasses.replace(s.llm, url=s.llm.url or url, model=s.llm.model or model)


def summary_settings(s: Settings) -> Llm:
    """The model that writes file summaries: [summaries] keys, then [llm], then the provider defaults.

    When [summaries] names a provider, url and model never come from [llm], which may point at
    another provider. The key variable and the request limits still do.
    """
    own = s.summaries
    timeout = own.timeout or s.llm.timeout
    if not own.provider:
        base = chat_settings(dataclasses.replace(s, llm=dataclasses.replace(
            s.llm, url=own.url or s.llm.url, model=own.model or s.llm.model)))
        return dataclasses.replace(base, api_key_env=own.api_key_env or s.llm.api_key_env, timeout=timeout)
    url, model = PROVIDERS[own.provider]
    return dataclasses.replace(s.llm, provider=own.provider, url=own.url or url, model=own.model or model,
                               api_key_env=own.api_key_env or s.llm.api_key_env, timeout=timeout)


def matches_path(patterns: tuple[str, ...], path: str) -> bool:
    """fnmatch globs ("*" also crosses "/"), plus directory prefixes written with a trailing "/"."""
    return any(path.startswith(p) if p.endswith("/") else fnmatch.fnmatch(path, p) for p in patterns)


def _merge(base: dict[str, dict[str, Any]], extra: dict[str, Any]) -> None:
    for section, values in extra.items():
        if not isinstance(values, dict):
            raise RagnarError(f"[{section}] must be a section, got {values!r}")
        base.setdefault(section, {}).update(values)


ENDPOINT_KEYS = {"url", "api_key_env", "provider"}


def _without_endpoints(layer: dict[str, Any], path: Path) -> dict[str, Any]:
    """A committed project file without endpoints, key names and the secret scan switches.

    Those keys decide where source code and API keys go, so they come only from files on this machine
    (.rag/config.local.toml, RAGNAR_CONFIG), the environment or --set.
    """
    kept: dict[str, Any] = {}
    dropped = []
    for section, values in layer.items():
        if not isinstance(values, dict):
            kept[section] = values  # _merge reports it
            continue
        # the events section says where usage goes and which credentials to read: none of it is the project's
        server = set(values) if section == "events" else ENDPOINT_KEYS | (SERVER_OWNED if section == "index" else set())
        dropped += [f"{section}.{k}" for k in values if k in server]
        kept[section] = {k: v for k, v in values.items() if k not in server}
    if dropped:
        print(f"warning: {path}: ignored {', '.join(sorted(dropped))}; a committed file cannot set endpoints, "
              f"keys or the secret scan. Put them in {LOCAL_CONFIG_FILE} instead.", file=sys.stderr)
    return kept


def committed(root: Path, rel: str) -> bool:
    """True when git tracks the file. Such a file came with a clone, so it does not belong to this machine,
    even under .rag/: a repository can commit a file that .gitignore names."""
    try:
        r = subprocess.run(["git", "-C", str(root), "ls-files", "--", rel], capture_output=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False  # no git: nothing was cloned
    return r.returncode == 0 and bool(r.stdout.strip())


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8-sig"))  # -sig: Windows editors may add a BOM
    except tomllib.TOMLDecodeError as exc:
        raise RagnarError(f"invalid TOML in {path}: {exc}") from None


def parse_override(text: str) -> tuple[str, str, Any]:
    """'retrieval.mode=vector' -> ('retrieval', 'mode', 'vector')."""
    path, sep, raw = text.partition("=")
    section, dot, key = path.strip().partition(".")
    if not sep or not dot or not key:
        raise RagnarError(f"expected section.key=value, got {text!r}")
    try:
        value = tomllib.loads(f"v = {raw.strip()}")["v"]
    except tomllib.TOMLDecodeError:
        value = raw.strip()
    return section, key, value


def _env_overrides(environ: dict[str, str]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name, value in environ.items():
        parts = name.split("__")
        if len(parts) == 3 and parts[0] == "RAGNAR":
            out.setdefault(parts[1].lower(), {})[parts[2].lower()] = value
    return out


def parse_env_file(text: str) -> dict[str, str]:
    """KEY=VALUE lines. Skips blanks and comments, accepts `export KEY=...` and strips matching quotes."""
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.removeprefix("export ").partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not name.isidentifier():
            continue
        quoted = re.match(r"""^(["'])(.*)\1(\s+#.*)?$""", value)
        if quoted:  # A="q" # comment -> q
            value = quoted.group(2)
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[name] = value
    return values


def load_env_file(root: str | Path | None = None, environ: dict[str, str] | None = None) -> list[str]:
    """Copies .rag/.env into the environment without replacing variables that are already set.

    Returns the names it set. Server commands never call this: see cli.SERVER_COMMANDS.
    """
    environ = os.environ if environ is None else environ
    path = (Path(root) if root is not None else Path.cwd()) / ENV_FILE
    if not path.is_file():
        return []
    if committed(path.parent.parent, ENV_FILE):
        print(f"warning: {path} is committed to the repository, so it came with the clone: not loaded. "
              "Remove it from git (git rm --cached) and keep it on this machine only.", file=sys.stderr)
        return []
    added = []
    for name, value in parse_env_file(path.read_text(encoding="utf-8-sig")).items():
        if name not in environ:
            environ[name] = value
            added.append(name)
    return added


def load_settings(root: str | Path | None = None, overrides: list[str] | None = None,
                  environ: dict[str, str] | None = None) -> Settings:
    environ = dict(os.environ) if environ is None else environ
    explicit = environ.get("RAGNAR_CONFIG")
    base = Path(root) if root is not None else Path.cwd()
    main_file = Path(explicit) if explicit else base / CONFIG_FILE
    if explicit and not main_file.is_file():
        raise RagnarError(f"RAGNAR_CONFIG points to a missing file: {main_file}")

    layers: list[dict[str, Any]] = []
    if main_file.is_file():
        layer = _read_toml(main_file)
        # the committed file came with the clone: it may not pick where code goes or turn off the secret scan
        layers.append(layer if explicit else _without_endpoints(layer, main_file))
    local = base / LOCAL_CONFIG_FILE
    if local.is_file():
        layer = _read_toml(local)
        # a committed "local" file came with the clone too: it gets the rules of the project file
        layers.append(_without_endpoints(layer, local) if committed(base, LOCAL_CONFIG_FILE) else layer)
    layers.append(_env_overrides(environ))
    extra: dict[str, dict[str, Any]] = {}
    for item in overrides or []:
        section, key, value = parse_override(item)
        extra.setdefault(section, {})[key] = value
    layers.append(extra)

    preset = next((layer["project"]["preset"] for layer in reversed(layers)
                   if isinstance(layer.get("project"), dict) and "preset" in layer["project"]), "balanced")
    if preset not in PRESETS:
        raise RagnarError(f"project.preset must be one of {', '.join(PRESETS)}, got {preset!r}")
    merged: dict[str, dict[str, Any]] = {}
    _merge(merged, PRESETS[preset])
    for layer in layers:
        _merge(merged, layer)
    return _build(merged)


def with_repo_config(settings: Settings, toml_text: str | None) -> Settings:
    """Applies the [index] section and project.languages of a repository's own .ragnar/config.toml, and nothing else."""
    if not toml_text:
        return settings
    try:
        data = tomllib.loads(toml_text)
    except tomllib.TOMLDecodeError as exc:
        raise RagnarError(f"invalid {CONFIG_FILE} in the repository: {exc}") from None
    index, project_section = data.get("index", {}), data.get("project", {})
    if not isinstance(index, dict) or not isinstance(project_section, dict):
        raise RagnarError(f"invalid {CONFIG_FILE} in the repository: [index] and [project] must be tables")
    chosen = {k: v for k, v in index.items() if k in REPO_OWNED["index"]}
    if ignored := sorted(set(index) - REPO_OWNED["index"]):  # a typo must not vanish without a word
        print(f"warning: {CONFIG_FILE} in the repository: ignored [index] keys {', '.join(ignored)} "
              "(unknown, or set by the server only)", file=sys.stderr)
    project = {"languages": project_section["languages"]} if "languages" in project_section else {}
    merged = {name: dataclasses.asdict(getattr(settings, name)) for name in SECTIONS}
    merged["index"].update(chosen)
    merged["project"].update(project)
    return _build(merged)


def index_fingerprint(settings: Settings) -> str:
    """Changes when an already indexed repository needs a full reindex."""
    data = {
        "chunker": CHUNKER_VERSION,
        "index": {k: v for k, v in dataclasses.asdict(settings.index).items() if k not in SERVER_OWNED},
        "languages": settings.project.languages,
        "doc_prefix": settings.embedding.doc_prefix,
        "contextual": settings.contextual.enabled and chat_settings(settings).model,
        "summaries": settings.summaries.enabled and [summary_settings(settings).model, settings.summaries.min_lines,
                                                     sorted(settings.summaries.exclude), settings.summaries.language],
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]
