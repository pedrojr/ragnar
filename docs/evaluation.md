# Evaluation

Ragnar measures itself against the alternative: an agent with grep. Do this before you trust the index, and before you change the model, the chunking or the retrieval settings.

[Português (Brasil)](pt-BR/evaluation.md)

The `evaluate` and `tune` skills run this for you. This page explains what they do.

## Method

Each commit is a real question with a known answer. Its message is the query, and the files it changed are the expected result. Messages that say nothing ("ajustes gerais", "minor fixes") are skipped, and files changed by more than 5% of the commits, such as a project file that lists every unit, leave the expected result: they change in passing.

1. Pick a cutoff date. Index the repository as it was then, under another name, such as `myapp-snap`.
2. Build questions from the commits after that date. The snapshot predates them, so the answers cannot leak into the index.
3. Run the same questions through grep and through each configuration.
4. Compare them in pairs, question by question.

```bash
SNAP=$(git rev-list -1 --before="2026-09-01" main)
./scripts/index.sh /path/to/myapp myapp-snap --ref "$SNAP"     # from example/
ragnar eval golden /path/to/myapp "$SNAP" --branch main
ragnar eval run /path/to/myapp "$SNAP" myapp-snap
```

`ragnar eval run` needs `RAGNAR_DSN_READ` and the embedding settings.

Questions go to `.ragnar/eval/golden.jsonl`, which the team commits. The report goes to `.rag/eval/report.json`, which git ignores.

## Reading the report

```text
42 questions
system           Recall@10    MRR   tokens
grep                 0.512  0.301    18400
configured           0.690  0.455     2900
configured vs_grep: recall gain +0.178, 95% CI [+0.081, +0.270]
```

| Column | Meaning |
| --- | --- |
| Recall@10 | Share of the expected files found in the top 10 |
| MRR | How high the first expected file appears. 1 means first place |
| tokens | Context per question. See the note below |
| 95% CI | Range of the gain, from a paired bootstrap |

These numbers illustrate the format. They are not a benchmark.

**A gain counts only if its whole interval is above zero.** An interval that contains zero is no evidence of gain.

**Set the decision rule before running.** Otherwise it is easy to rationalize any result.

**Below 30 questions, the report says the result is indicative.** Add questions written by your team, one JSON object per line:

```json
{"id": "q1", "query": "where do we retry failed payments?", "relevant": ["src/payments/retry.py"]}
```

**The tokens column compares orders of magnitude.** For grep, it estimates reading the top five files in full, which is what grep leaves for the agent to do. For Ragnar, it is the context actually returned. Both use four characters per token.

## Comparing configurations

`--variant` scores other settings on the same questions:

```bash
ragnar eval run /path/to/myapp "$SNAP" myapp-snap \
  --variant economy:project.preset=economy \
  --variant wide:retrieval.candidates=100,retrieval.neighbor_chunks=1
```

Each variant reports its gain over grep and over the current configuration. Settings under `[index]` change the chunks, so they need a snapshot built with those values.

## Questions from real use

The MCP server writes one JSON line per tool call to stdout. `ragnar stats` reads those lines into a usage report: calls per tool, tokens returned, searches with no result or low confidence, and repeated questions.

```bash
kubectl -n ragnar logs -l app=ragnar-mcp --tail=-1 > audit.log   # every pod; or: docker compose logs ragnar-mcp
ragnar stats audit.log --labels questions.jsonl
ragnar eval run --golden questions.jsonl ...
```

`--labels` turns use into questions: a search followed, within ten minutes and by the same client, by `read_code` on a file the search returned says that file answered it. These questions come from what people ask, not from commit messages.

## Public benchmark

[`benchmark/`](../benchmark/README.md) runs this comparison on pinned open source projects, with curated questions and real agent sessions. Its report is `benchmark/report.html`. In the 2026-12-02 round, on 605 holdout questions in 9 projects, Ragnar had MRR 0.53 against 0.23 for grep, and solved 63% of the questions against 39%. Each search used a median of 2,279 tokens, against 85,569 for grep with reads. Without ACBr, the largest project, MRR was 0.70 against 0.36.

## Limits

- Commit messages are imperfect questions. They read differently from what a developer would ask.
- Recall measures retrieval, not whether a task got done. The final test is whether your team finishes work faster and spends less.
- History reflects the past. Run the evaluation again after large changes.
