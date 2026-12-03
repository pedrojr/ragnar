# Benchmark

Measures Ragnar against what an agent does without it, on pinned open source projects in Delphi, Java, C# and Go.

[Português (Brasil)](README.pt-BR.md)

Clones and run output stay out of git, in `repos/` and `work/`. The questions, the commit pins and the report are versioned. The report comes in two languages: [English](report.html) and [Portuguese](report.pt-BR.html).

## What it measures

Every question runs twice on the same snapshot.

| Arm | What it does |
| --- | --- |
| Before Ragnar | One `git grep` per term, files ranked by distinct terms, then the top five files read in turn until the answer shows up. This is the best case for grep: a real agent cannot always tell it has the answer |
| After Ragnar | One `search_code` call, or `find_symbol` for a symbol question |

`agent.py` adds a third measurement: Claude Code answers a sample of questions, with local tools only and with the Ragnar tools too. Scripted arms show retrieval quality. Agent runs show whether that quality reaches a real session.

## Questions

| Source | Where | How the answer is known |
| --- | --- | --- |
| Curated | `questions/curated/` | Written by reading the code. Each has an expected file and evidence, a regular expression checked against the snapshot |
| History | `questions/history/` | The subject of a commit after the snapshot, and the files it changed |

Curated questions cover concepts, symbols, callers, cross-file flows, configuration, Portuguese questions about English code, English questions about Portuguese code (`crosslang`), Portuguese with English terms (`mixed`), Delphi forms, and questions with no answer in the repository.

**Questions split into `dev` and `holdout` by a hash of their id.** Failures of `dev` guided the fixes. `holdout` stays unread until the final report, so tuning cannot inflate it.

## Metrics

| Metric | Meaning |
| --- | --- |
| MRR | How high the first expected file ranks. 1 means first place |
| Recall@5, Recall@10 | Share of expected files in the top 5 or 10 |
| Solved | The answer reached the agent: the expected file appeared, and its evidence was in what the arm returned |
| Tokens | What the arm put in the context, at four characters per token |

Agent runs add two checks that need no model. On a question with no answer in the repository, the answer is correct only when it starts with NOT FOUND. A cited `path:line` is invented when the file or the line does not exist at the snapshot.

## Results

Round of 2026-12-02, on the current code. The numbers below come from the 605 holdout questions. MRR is how high the first right file ranks, and solved means the evidence reached the context. Tokens are medians per question: for grep, its output plus the files read until the answer shows up; for Ragnar, one search.

| Repository | Questions | MRR grep | MRR Ragnar | Solved grep | Solved Ragnar | Tokens grep | Tokens Ragnar |
| --- | --- | --- | --- | --- | --- | --- | --- |
| gin (Go) | 44 | 0.26 | 0.67 | 50% | 77% | 46,209 | 2,032 |
| serilog (C#) | 33 | 0.30 | 0.52 | 52% | 73% | 17,172 | 2,274 |
| jsoup (Java) | 43 | 0.23 | 0.72 | 53% | 79% | 74,711 | 2,275 |
| polly (C#) | 14 | 0.12 | 0.49 | 14% | 57% | 61,142 | 2,141 |
| caddy (Go) | 67 | 0.43 | 0.69 | 67% | 81% | 42,793 | 2,330 |
| heidisql (Delphi) | 71 | 0.54 | 0.68 | 77% | 92% | 63,780 | 2,237 |
| commons-lang (Java) | 40 | 0.34 | 0.97 | 72% | 98% | 135,605 | 2,336 |
| dmvc (Delphi) | 38 | 0.35 | 0.68 | 47% | 84% | 54,716 | 2,258 |
| **8 smaller projects** | **350** | **0.36** | **0.70** | **60%** | **83%** | **56,221** | **2,254** |
| acbr (Delphi) | 255 | 0.05 | 0.30 | 9% | 36% | 116,181 | 2,328 |
| **All 9** | **605** | **0.23** | **0.53** | **39%** | **63%** | **85,569** | **2,279** |

- Ragnar puts 2,000 to 2,400 tokens in the context per search, whatever the repository. Grep with reads goes from 17,000 on serilog to 136,000 on commons-lang, whose core files are large.
- ACBr is the hard case: commit subjects in Portuguese, about 1,900 units, and many files that could answer the same question. English questions about its Portuguese code are the weakest group: MRR 0.03 on 4 questions.
- On curated questions, Ragnar often brings the right file first but the wrong chunk of it. On concept questions, MRR is 0.68, but the evidence reached the context in 40%.
- All numbers above are for search without file summaries, the default. Summaries were tried as an experiment on four of the smaller repositories, with a small gain inside the noise; they were not measured on a large project such as ACBr, where they may matter more. See the report's experiments and [file summaries](../docs/summaries.md).
- This round measures search only. An older real-agent run, from 2026-11-14 on code from before this round, is out of the results; the agent still has to be measured on the current code.

The [report](report.html) has the breakdown by language and question type, the experiments and the limits.

## Running

You need Docker, `uv`, about 3 GB of disk, and a few hours on a CPU: embedding is the slow step. Each command is safe to run again.

```bash
uv sync --extra embed
docker compose -f benchmark/compose.yaml up -d --wait
RAGNAR_EMBED_THREADS=10 uv run ragnar embedder --host 127.0.0.1 --port 8001 &

uv run python benchmark/bench.py prepare                  # clones, snapshots, history questions
uv run python benchmark/validate_questions.py             # curated answers against the snapshots
uv run python benchmark/bench.py index --label final      # empty database, then every repository
uv run python benchmark/bench.py evaluate --label final
uv run python benchmark/report.py
```

File summaries need a chat model. The compose file has an Ollama service under the `summaries` profile. Index again with `--keep`: vectors are reused, so only the summaries cost time. `--repo` runs one repository, and `evaluate` keeps the rows of the others:

```bash
docker compose -f benchmark/compose.yaml --profile summaries up -d --wait
docker exec ragnar-benchmark-ollama-1 ollama pull qwen2.5:3b
SUM='--set summaries.enabled=true --set summaries.provider=ollama --set summaries.model="qwen2.5:3b" --set summaries.concurrency=1 --set summaries.timeout=1800'
uv run python benchmark/bench.py index --label final --repo gin --keep $SUM
uv run python benchmark/bench.py evaluate --label final --repo gin --out eval-summaries $SUM
```

On a CPU, a summary takes one to two minutes per file, and Ollama competes with the embedder for the same cores: run one at a time.

`PYTHONPATH` selects the Ragnar under test, so an older tree runs through the same scripts:

```bash
git worktree add benchmark/work/v0-src <commit>
PYTHONPATH=benchmark/work/v0-src/src uv run python benchmark/bench.py index --label v0
```

`RAGNAR_BENCH_SUITE` points the same scripts at another folder, with its own `repos.toml`, `questions/`, `repos/` and `work/`. Use it for a private repository: its code, questions and results stay out of this repository. `RAGNAR_BENCH_DSN` points them at another Postgres server. It is an admin DSN with `{db}` in place of the database name, which the scripts fill in, such as `postgresql://postgres:<POSTGRES_PASSWORD>@127.0.0.1:15432/{db}` for the primary of the example infrastructure. `RAGNAR_BENCH_EMBEDDER` points them at another embeddings endpoint, instead of `http://127.0.0.1:8001/v1`.

```bash
RAGNAR_BENCH_SUITE=/path/to/private-suite uv run python benchmark/bench.py prepare
```

For agent runs, start an MCP server on the benchmark database with `benchmark/serve.py`, which listens on port 18080. Set the same `RAGNAR_BENCH_TOKEN` in both shells. Runs spend model usage, so the question count is explicit and each run has a budget cap:

```bash
RAGNAR_BENCH_TOKEN=<any string> uv run python benchmark/serve.py --db final
uv run python benchmark/agent.py --label final --questions 3 --model haiku
uv run python benchmark/agent.py --label negative --category negative --split all --questions 1
uv run python benchmark/agent.py --rescore final      # saved answers, scored again without model calls
```

## Limits

- Commit subjects are imperfect questions, and they favor files that change often.
- A question answered by a large file favors grep: that file holds every word.
- The scripted grep arm drops English and Portuguese stopwords: an agent does not grep for "the" or "com".
- The scripted grep arm reads Portuguese questions through an English `grep_query`, written by hand. Agent runs show what a real translation costs.
- Latency here comes from one database with no replicas, while the CPU was also embedding. It is not a production figure.
