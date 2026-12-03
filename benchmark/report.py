"""Builds report.html and report.pt-BR.html from the run output in work/. Every number comes from those files.

Run: uv run python benchmark/report.py [--final final] [--baseline v0]
"""

from __future__ import annotations

import argparse
import html
import json
import random
import sys
from datetime import datetime
from pathlib import Path
from statistics import mean, median

sys.path.insert(0, str(Path(__file__).parent))
from bench import ROOT, WORK, manifest  # noqa: E402

LANGUAGE_NAMES = {"delphi": "Delphi", "java": "Java", "csharp": "C# / .NET", "go": "Go"}
CATEGORIES = ("concept", "symbol", "callers", "flow", "config", "ptbr", "crosslang", "mixed", "form")
OUTPUTS = {"en": "report.html", "pt-BR": "report.pt-BR.html"}
TEXT = {
    "en": {
        "categories": ("Concept", "Symbol", "Callers", "Cross-file flow", "Configuration", "Question in Portuguese",
                       "English question, Portuguese code", "Portuguese with English terms", "Delphi form"),
        "compare_head": ["Group", "Questions", "grep MRR", "Ragnar MRR", "grep solved", "Ragnar solved",
                         "grep tokens (median)", "Ragnar tokens (median)"],
        "problem": "Problem", "fix": "Fix", "evidence": "Evidence",
        "local_only": "Local tools only", "local_ragnar": "Local tools + Ragnar",
        "agent_note": ("Median context with Ragnar: {relative} of the median without it. Ragnar used less context in {wins} of {pairs} "
                       "pairs. Mean difference of {delta} tokens, with a 95% interval from {lo} to {hi}. "
                       "The agent called Ragnar in {used} of {pairs} runs."),
        "agent_failed": " {failed} runs failed and were left out.",
        "agent_title": "Real agent, before and after", "agent_nav": "Real agent",
        "agent_intro": ("Claude Code answered the same holdout questions in both modes, in {pairs} pairs. An answer counts as correct "
                        "when it cites an expected file. The Ragnar mode still has Grep, Read and Glob: the agent chooses what to use."),
        "agent_checks": ("A question with no answer in the repository counts as correct when the agent says NOT FOUND: "
                         "{grep_abstain} of {negatives} without Ragnar and {ragnar_abstain} with it. A citation is invented when its "
                         "file or line does not exist at the snapshot: {grep_invented} of {grep_cited} without Ragnar, "
                         "{ragnar_invented} of {ragnar_cited} with it."),
        "agent_head": ["Mode", "Runs", "Correct answers", "Turns (mean)", "Context read (median)", "Tokens generated (median)",
                       "Time (median)", "Total cost"],
        "agent_context": "Context adds up new and cached tokens across all turns.",
        "agent_lang_head": ["Language", "Pairs", "Correct without Ragnar", "Correct with Ragnar", "Context without Ragnar",
                            "Context with Ragnar", "Cost without Ragnar", "Cost with Ragnar"],
        "sources": {"curated": "Curated", "history": "Commit history"},
        "split_dev": "dev (guided the tuning)", "split_holdout": "holdout (never read during tuning)",
        "negative": ("On the {n} questions with no answer in the repository, the median was {grep} tokens with grep and {ragnar} with "
                     "Ragnar. Ragnar does not say \"this does not exist\": it returns the closest snippets, and the agent has to "
                     "conclude that they do not answer."),
        "headline_win": "Ragnar ranks the right file much higher than grep, with a fraction of the tokens",
        "headline_loss": "Ragnar did not beat grep on the rank of the right file",
        "tile_context": "real agent context", "tile_context_sub": "against {value} without Ragnar",
        "tile_tokens": "tokens per search (median)", "tile_tokens_sub": "against {value} for grep and reads",
        "tile_mrr": "MRR with Ragnar", "tile_mrr_sub": "against {value} for grep",
        "tile_solved": "questions solved", "tile_solved_sub": "against {value} for grep",
        "tile_holdout": "holdout questions", "tile_holdout_sub": "never read during tuning",
        "verdict": ("In search, Ragnar wins clearly: MRR {ragnar} against {grep} for grep, with a gain in all four languages, largest in "
                    "{best}. One search put a median of {rtok} tokens in the context, against {gtok} for grep and the file reads."),
        "verdict_agent": (" With a real agent, answers were just as correct ({ragnar} with Ragnar and {grep} without it), in {turns} fewer "
                          "turns. There were no savings: context {context} and cost was {cost} {direction}. The agent ran only on the "
                          "small to medium projects, where an agent with grep already solves almost everything."),
        "context_unproven": "showed no proven change", "context_changed": "changed", "higher": "higher", "lower": "lower",
        "experiments_title": "Experiments behind the defaults", "experiments_intro": "Measured on the dev questions, unless the result names other questions.",
        "experiments_head": ["Experiment", "Result", "Decision"],
        "secrets": ("<p>gitleaks flagged files in {n} of the {total} repositories scanned ({names}). With the default <code>fail</code>, those "
                    "repositories would not index. The benchmark runs without the scan, and "
                    "<code>index.secret_action = \"skip\"</code> now covers this case in production.</p>"),
        "repo_line": '<li><b>{name}</b> ({language}), commit <code>{snapshot}</code></li>',
        "legend_grep": "grep + reads (without Ragnar)", "chart_language": "MRR by language", "chart_type": "MRR by question type",
        "split_head": ["Set", "Questions", "grep MRR", "Ragnar MRR", "grep solved", "Ragnar solved"],
        "legend_v0": "Ragnar v0 (start)", "chart_evolution": "MRR of v0 and of the final version",
        "evolution_head": ["Repository", "Questions", "v0 MRR", "final MRR", "v0 solved", "final solved", "v0 Recall@10", "final Recall@10"],
        "index_head": ["Repository", "Files", "Chunks", "Symbols", "Time", "Chunks/s", "v0 chunks", "v0 symbols"],
        "mono_title": "Large monorepo",
        "mono_intro": ("{description}: about {total} million lines of source code and Delphi forms ({source} million in source files, "
                       "{forms} million in forms), in about {files} thousand files. Third-party folders stay out of the index, which "
                       "holds about {ifiles} thousand files in {chunks} thousand chunks and {symbols} thousand symbols, "
                       "embedded in {hours} hours on a CPU. The repository is private: this report names none of its files and shows "
                       "aggregates only. {questions} questions, {history} of them from the commit history after the snapshot."),
        "mono_head": ["Arm", "Holdout questions", "MRR", "Recall@10", "Solved", "Tokens (median)"],
        "mono_cat_head": ["Question type", "Questions", "grep MRR", "Ragnar MRR", "grep solved", "Ragnar solved"],
        "mono_cat_note": "Curated questions, dev and holdout together, with the final version.",
        "mono_agent_head": ["Mode", "Runs", "Correct answers", "Turns (mean)", "Context read (median)", "Total cost"],
        "mono_agent_note": "Claude Code on {n} holdout questions of this repository, in both modes.",
        "mono_grep": "grep + reads (without Ragnar)",
    },
    "pt-BR": {
        "categories": ("Conceito", "Símbolo", "Quem chama", "Fluxo entre arquivos", "Configuração", "Pergunta em português",
                       "Pergunta em inglês, código em português", "Português com termos em inglês", "Formulário Delphi"),
        "compare_head": ["Grupo", "Perguntas", "MRR grep", "MRR Ragnar", "Resolvidas grep", "Resolvidas Ragnar",
                         "Tokens grep (mediana)", "Tokens Ragnar (mediana)"],
        "problem": "Problema", "fix": "Correção", "evidence": "Evidência",
        "local_only": "Só ferramentas locais", "local_ragnar": "Locais + Ragnar",
        "agent_note": ("Mediana de contexto com Ragnar: {relative} da mediana sem ele. O Ragnar consumiu menos contexto em {wins} de "
                       "{pairs} pares. Diferença média de {delta} tokens, com intervalo de 95% entre {lo} e {hi}. "
                       "O agente chamou o Ragnar em {used} de {pairs} execuções."),
        "agent_failed": " {failed} execuções falharam e ficaram de fora.",
        "agent_title": "Agente real, antes e depois", "agent_nav": "Agente real",
        "agent_intro": ("O Claude Code respondeu as mesmas perguntas do holdout nos dois modos, em {pairs} pares. Uma resposta conta como "
                        "certa quando cita um arquivo esperado. O modo com Ragnar ainda tem Grep, Read e Glob: o agente escolhe o que usar."),
        "agent_checks": ("Uma pergunta sem resposta no repositório conta como certa quando o agente diz NOT FOUND: "
                         "{grep_abstain} de {negatives} sem Ragnar e {ragnar_abstain} com ele. Uma citação é inventada quando o "
                         "arquivo ou a linha não existe no snapshot: {grep_invented} de {grep_cited} sem Ragnar, "
                         "{ragnar_invented} de {ragnar_cited} com ele."),
        "agent_head": ["Modo", "Execuções", "Respostas certas", "Turnos (média)", "Contexto lido (mediana)", "Tokens gerados (mediana)",
                       "Tempo (mediana)", "Custo total"],
        "agent_context": "O contexto soma tokens novos e lidos de cache em todos os turnos.",
        "agent_lang_head": ["Linguagem", "Pares", "Certas sem Ragnar", "Certas com Ragnar", "Contexto sem Ragnar", "Contexto com Ragnar",
                            "Custo sem Ragnar", "Custo com Ragnar"],
        "sources": {"curated": "Curadas", "history": "Histórico de commits"},
        "split_dev": "dev (guiou os ajustes)", "split_holdout": "holdout (nunca lido no ajuste)",
        "negative": ("Nas {n} perguntas sem resposta no repositório, a mediana foi de {grep} tokens com grep e {ragnar} com Ragnar. "
                     "O Ragnar não diz \"não existe\": devolve os trechos mais próximos, e cabe ao agente concluir que eles não respondem."),
        "headline_win": "Ragnar acha o arquivo certo bem mais alto que o grep, com uma fração dos tokens",
        "headline_loss": "Ragnar não superou o grep em posição do arquivo certo",
        "tile_context": "contexto do agente real", "tile_context_sub": "contra {value} sem Ragnar",
        "tile_tokens": "tokens por busca (mediana)", "tile_tokens_sub": "contra {value} do grep com leituras",
        "tile_mrr": "MRR com Ragnar", "tile_mrr_sub": "contra {value} do grep",
        "tile_solved": "perguntas resolvidas", "tile_solved_sub": "contra {value} do grep",
        "tile_holdout": "perguntas no holdout", "tile_holdout_sub": "nunca lidas durante os ajustes",
        "verdict": ("Na busca, o Ragnar ganha com folga: MRR {ragnar} contra {grep} do grep, com ganho nas quatro linguagens, maior em "
                    "{best}. Uma busca colocou no contexto uma mediana de {rtok} tokens, contra {gtok} do grep com a leitura dos arquivos."),
        "verdict_agent": (" Com um agente real, as respostas acertaram igual ({ragnar} com Ragnar e {grep} sem ele), em {turns} menos turnos. "
                          "Não houve economia: o contexto {context} e o custo ficou {cost} {direction}. O agente rodou só nos projetos "
                          "de pequeno a médio porte, onde um agente com grep já resolve quase tudo."),
        "context_unproven": "não mudou de forma comprovada", "context_changed": "mudou", "higher": "maior", "lower": "menor",
        "experiments_title": "Experimentos que decidiram os padrões", "experiments_intro": "Medidos nas perguntas dev, a menos que o resultado cite outras perguntas.",
        "experiments_head": ["Experimento", "Resultado", "Decisão"],
        "secrets": ("<p>O gitleaks marcou arquivos em {n} dos {total} repositórios verificados ({names}). Com o padrão <code>fail</code>, esses "
                    "repositórios não indexariam. O benchmark roda sem a varredura, e <code>index.secret_action = \"skip\"</code> agora "
                    "cobre esse caso em produção.</p>"),
        "repo_line": '<li><b>{name}</b> ({language}), commit <code>{snapshot}</code></li>',
        "legend_grep": "grep + leitura (sem Ragnar)", "chart_language": "MRR por linguagem", "chart_type": "MRR por tipo de pergunta",
        "split_head": ["Conjunto", "Perguntas", "MRR grep", "MRR Ragnar", "Resolvidas grep", "Resolvidas Ragnar"],
        "legend_v0": "Ragnar v0 (início)", "chart_evolution": "MRR da v0 e da versão final",
        "evolution_head": ["Repositório", "Perguntas", "MRR v0", "MRR final", "Resolvidas v0", "Resolvidas final", "Recall@10 v0",
                           "Recall@10 final"],
        "index_head": ["Repositório", "Arquivos", "Chunks", "Símbolos", "Tempo", "Chunks/s", "Chunks v0", "Símbolos v0"],
        "mono_title": "Monorepo grande",
        "mono_intro": ("{description}: cerca de {total} milhões de linhas de código-fonte e formulários Delphi ({source} milhões em "
                       "fontes, {forms} milhões em formulários), em cerca de {files} mil arquivos. As pastas de terceiros ficam fora do "
                       "índice, que tem cerca de {ifiles} mil arquivos em {chunks} mil chunks e {symbols} mil símbolos, com embeddings calculados em {hours} horas de CPU. O repositório é privado: este relatório "
                       "não cita nenhum arquivo dele e mostra só agregados. São {questions} perguntas, {history} delas do histórico "
                       "de commits posterior ao snapshot."),
        "mono_head": ["Braço", "Perguntas no holdout", "MRR", "Recall@10", "Resolvidas", "Tokens (mediana)"],
        "mono_cat_head": ["Tipo de pergunta", "Perguntas", "MRR grep", "MRR Ragnar", "Resolvidas grep", "Resolvidas Ragnar"],
        "mono_cat_note": "Perguntas curadas, dev e holdout juntos, na versão final.",
        "mono_agent_head": ["Modo", "Execuções", "Respostas certas", "Turnos (média)", "Contexto lido (mediana)", "Custo total"],
        "mono_agent_note": "Claude Code em {n} perguntas do holdout deste repositório, nos dois modos.",
        "mono_grep": "grep + leitura (sem Ragnar)",
    },
}
language = "en"  # build() sets this before formatting anything


def t(key: str):
    return TEXT[language][key]


def load(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def ci(a: list[float], b: list[float], n: int = 4000, seed: int = 7) -> tuple[float, float, float]:
    """Mean of b - a and its paired 95% bootstrap interval."""
    rnd, d = random.Random(seed), [y - x for x, y in zip(a, b)]
    means = sorted(mean(rnd.choices(d, k=len(d))) for _ in range(n))
    return mean(d), means[int(0.025 * n)], means[int(0.975 * n)]


def answerable(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r["relevant"]]


def stats(rows: list[dict], arm: str) -> dict:
    scored = [r[arm] for r in answerable(rows)]
    if not scored:
        return {"n": 0, "mrr": 0, "recall5": 0, "recall10": 0, "solved": 0, "tokens": 0, "ms": 0}
    return {"n": len(scored), "mrr": mean(a["rr"] for a in scored), "recall5": mean(a["recall5"] for a in scored),
            "recall10": mean(a["recall10"] for a in scored), "solved": mean(a["solved"] for a in scored),
            "tokens": median(a["tokens"] for a in scored), "ms": median(a["ms"] for a in scored)}


def esc(text: object) -> str:
    return html.escape(str(text), quote=True)


def localized(text: str) -> str:
    return text if language == "en" else text.translate({ord("."): ",", ord(","): "."})


def num(value: float, digits: int = 2) -> str:
    return localized(f"{value:.{digits}f}")


def thousands(value: float) -> str:
    return localized(f"{round(value):,}")


def scaled(value: float, unit: float) -> str:
    """A rounded size in millions or thousands: the private suite describes its repository without exact counts."""
    value /= unit
    return num(value, 1 if value < 10 else 0)


def pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def signed(value: float) -> str:
    return localized(f"{value:+.3f}")


def usd(value: float, digits: int = 2) -> str:
    return f"US$ {num(value, digits)}"


def bars(groups: list[tuple[str, float, float]], first: str, second: str, title: str, fmt=num) -> str:
    """Grouped horizontal bars on a 0 to 1 scale, with one label per group pair."""
    width, left, right, row, top = 720, 190, 56, 46, 8
    plot = width - left - right
    height = top + row * len(groups) + 26
    parts = [f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{esc(title)}">']
    for tick in (0, 0.25, 0.5, 0.75, 1):
        x = left + plot * tick
        parts.append(f'<line class="grid" x1="{x:.1f}" x2="{x:.1f}" y1="{top}" y2="{height - 22}"/>'
                     f'<text class="axis" x="{x:.1f}" y="{height - 6}" text-anchor="middle">{num(tick)}</text>')
    for i, (name, a, b) in enumerate(groups):
        y = top + i * row + 7
        parts.append(f'<text class="label" x="{left - 12}" y="{y + 15}" text-anchor="end">{esc(name)}</text>')
        for j, (series, value, cls) in enumerate(((first, a, "s1"), (second, b, "s2"))):
            w = max(2, plot * value)
            by = y + j * 16
            parts.append(f'<rect class="{cls}" x="{left}" y="{by}" width="{w:.1f}" height="13" rx="3" '
                         f'data-tip="{esc(name)}: {esc(series)} {esc(fmt(value))}"/>'
                         f'<text class="value" x="{left + w + 6:.1f}" y="{by + 11}">{esc(fmt(value))}</text>')
    parts.append("</svg>")
    return "".join(parts)


def legend(first: str, second: str) -> str:
    return (f'<div class="legend"><span><i class="s1"></i>{esc(first)}</span>'
            f'<span><i class="s2"></i>{esc(second)}</span></div>')


def table(head: list[str], rows: list[list[str]], numeric_from: int = 1) -> str:
    th = "".join(f'<th class="{"n" if i >= numeric_from else ""}">{esc(h)}</th>' for i, h in enumerate(head))
    body = "".join("<tr>" + "".join(f'<td class="{"n" if i >= numeric_from else ""}">{c}</td>' for i, c in enumerate(r)) + "</tr>"
                   for r in rows)
    return f'<div class="scroll"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def comparison(rows: list[dict], key, names: dict | None, order: list[str]) -> tuple[list, list]:
    groups, lines = [], []
    for value in order:
        group = [r for r in rows if key(r) == value]
        grep, ragnar = stats(group, "grep"), stats(group, "ragnar")
        if not grep["n"]:
            continue
        name = (names or {}).get(value, value)
        groups.append((f'{name} ({grep["n"]})', grep["mrr"], ragnar["mrr"]))
        lines.append([esc(name), str(grep["n"]), num(grep["mrr"]), num(ragnar["mrr"]), pct(grep["solved"]), pct(ragnar["solved"]),
                      thousands(grep["tokens"]), thousands(ragnar["tokens"])])
    return groups, lines


def improvements_rows(data: list[dict]) -> str:
    out = []
    for item in data:
        out.append(f'<article class="fix"><h3>{esc(item["title"])}</h3><p><b>{t("problem")}:</b> {esc(item["problem"])}</p>'
                   f'<p><b>{t("fix")}:</b> {esc(item["fix"])}</p>'
                   f'<p class="evidence"><b>{t("evidence")}:</b> {esc(item["evidence"])}</p></article>')
    return "".join(out)


def agent_section(rows: list[dict]) -> str:
    done = [r for r in rows if "failed" not in r]
    if not done:
        return ""
    by_arm = {arm: [r for r in done if r["arm"] == arm] for arm in ("grep", "ragnar")}
    pairs = {r["id"]: r for r in by_arm["ragnar"]}
    both = [(r, pairs[r["id"]]) for r in by_arm["grep"] if r["id"] in pairs]
    lines = []
    for label, pick in ((t("local_only"), lambda p: p[0]), (t("local_ragnar"), lambda p: p[1])):
        chosen = [pick(p) for p in both]
        lines.append([label, str(len(chosen)), pct(mean(r["correct"] for r in chosen)), num(mean(r["turns"] or 0 for r in chosen), 1),
                      thousands(median(r["input_tokens"] for r in chosen)), thousands(median(r["output_tokens"] for r in chosen)),
                      f'{median(r["seconds"] for r in chosen):.0f} s', usd(sum(r["cost_usd"] or 0 for r in chosen))])
    language_lines = []
    for name in LANGUAGE_NAMES:
        chosen = [(a, b) for a, b in both if a["language"] == name]
        if chosen:
            language_lines.append([LANGUAGE_NAMES[name], str(len(chosen)), pct(mean(a["correct"] for a, _ in chosen)),
                                   pct(mean(b["correct"] for _, b in chosen)), thousands(median(a["input_tokens"] for a, _ in chosen)),
                                   thousands(median(b["input_tokens"] for _, b in chosen)),
                                   usd(sum(a["cost_usd"] or 0 for a, _ in chosen), 3), usd(sum(b["cost_usd"] or 0 for _, b in chosen), 3)])
    used = sum(any(t not in ("Grep", "Read", "Glob") for t in (b.get("tools") or {})) for _, b in both)
    failed = len(rows) - len(done)
    delta = ci([a["input_tokens"] for a, _ in both], [b["input_tokens"] for _, b in both])
    relative = median(b["input_tokens"] for _, b in both) / max(1, median(a["input_tokens"] for a, _ in both))
    wins = sum(b["input_tokens"] < a["input_tokens"] for a, b in both)
    note = t("agent_note").format(relative=pct(relative), wins=wins, pairs=len(both), delta=thousands(delta[0]), lo=thousands(delta[1]),
                                  hi=thousands(delta[2]), used=used)
    if failed:
        note += t("agent_failed").format(failed=failed)
    if all("invented" in r for pair in both for r in pair):  # runs scored before these checks lack them
        negatives = [(a, b) for a, b in both if a["category"] == "negative"]
        note += " " + t("agent_checks").format(
            negatives=len(negatives), grep_abstain=sum(a["abstained"] for a, _ in negatives),
            ragnar_abstain=sum(b["abstained"] for _, b in negatives),
            grep_invented=sum(len(a["invented"]) for a, _ in both), grep_cited=sum(a["citations"] for a, _ in both),
            ragnar_invented=sum(len(b["invented"]) for _, b in both), ragnar_cited=sum(b["citations"] for _, b in both))
    return (f'<section id="agent"><h2>{t("agent_title")}</h2><p>{t("agent_intro").format(pairs=len(both))}</p>'
            + table(t("agent_head"), lines)
            + f'<p class="note">{esc(note)} {t("agent_context")}</p>'
            + table(t("agent_lang_head"), language_lines) + "</section>")


MONO_CATEGORIES = {
    "en": {"symptom": "Error symptom", "change": "Change intent", "concept": "Concept", "symbol": "Symbol", "callers": "Callers",
           "form": "Delphi form", "config": "Configuration", "flow": "Cross-file flow", "english": "Question in English"},
    "pt-BR": {"symptom": "Sintoma de erro", "change": "Intenção de mudança", "concept": "Conceito", "symbol": "Símbolo",
              "callers": "Quem chama", "form": "Formulário Delphi", "config": "Configuração", "flow": "Fluxo entre arquivos",
              "english": "Pergunta em inglês"},
}


def monorepo_section(data: dict | None) -> str:
    """The private suite, from the aggregates of summarize_suite.py: no file of that repository reaches the report."""
    if not data:
        return ""
    lines, index = data["lines"], data["index"]
    text = data.get("text", {}).get(language, {})
    intro = t("mono_intro").format(
        description=esc(text.get("description", data["description"])), total=scaled(lines["source"] + lines["forms"], 1e6),
        source=scaled(lines["source"], 1e6), forms=scaled(lines["forms"], 1e6), files=scaled(lines["files"], 1e3),
        ifiles=scaled(index["files"], 1e3), chunks=scaled(index["chunks"], 1e3), symbols=scaled(index["symbols"], 1e3),
        hours=num(data.get("embedding_hours", index["seconds"] / 3600), 1),
        questions=data["questions"]["curated"] + data["questions"]["history"], history=data["questions"]["history"])
    runs = data["runs"]
    final = runs[list(runs)[-1]]
    grep = final["holdout"]["grep"]
    rows = [[esc(t("mono_grep")), str(grep["n"]), num(grep["mrr"]), num(grep["recall10"]), pct(grep["solved"]), thousands(grep["tokens"])]]
    for name, run in runs.items():
        r = run["holdout"]["ragnar"]
        rows.append([esc(text.get("runs", {}).get(name, name)), str(r["n"]), num(r["mrr"]), num(r["recall10"]), pct(r["solved"]),
                     thousands(r["tokens"])])
    cats = []
    for key, name in MONO_CATEGORIES[language].items():
        group = final.get(f"category:{key}")
        if group and group["grep"]["n"]:
            cats.append([esc(name), str(group["grep"]["n"]), num(group["grep"]["mrr"]), num(group["ragnar"]["mrr"]),
                         pct(group["grep"]["solved"]), pct(group["ragnar"]["solved"])])
    notes = "".join(f"<p>{esc(p)}</p>" for p in text.get("notes", []))
    agent = ""
    if data.get("agent"):
        agent_rows = [[esc(t("local_only") if arm == "grep" else t("local_ragnar")), str(a["runs"]), pct(a["correct"]),
                       num(a["turns"], 1), thousands(a["context"]), usd(a["cost"])] for arm, a in data["agent"].items()]
        agent = (f'<p class="note">{t("mono_agent_note").format(n=data["agent"]["grep"]["runs"])}</p>'
                 + table(t("mono_agent_head"), agent_rows))
    return (f'<section id="monorepo"><h2>{t("mono_title")}</h2><p>{intro}</p>' + table(t("mono_head"), rows) + notes
            + f'<p class="note">{t("mono_cat_note")}</p>' + table(t("mono_cat_head"), cats) + agent + "</section>")


def build(args: argparse.Namespace, lang: str) -> str:
    global language
    language = lang
    notes = ROOT / ("report_notes.json" if lang == "en" else f"report_notes.{lang}.json")
    category_names = dict(zip(CATEGORIES, t("categories")))
    final = load(WORK / args.final / "eval.json", [])
    baseline = load(WORK / args.baseline / "eval.json", [])
    index = load(WORK / args.final / "index.json", {"repos": []})
    base_index = load(WORK / args.baseline / "index.json", {"repos": []})
    extras = load(notes, {})
    agents = load(WORK / args.final / "agent.json", [])
    secrets = load(WORK / "secrets.json", {})
    entries = manifest()
    languages = list(dict.fromkeys(e["language"] for e in entries))

    holdout = [r for r in final if r["split"] == "holdout"]
    dev = [r for r in final if r["split"] == "dev"]
    grep, ragnar = stats(holdout, "grep"), stats(holdout, "ragnar")
    pairs = answerable(holdout)
    gain = ci([r["grep"]["rr"] for r in pairs], [r["ragnar"]["rr"] for r in pairs]) if pairs else (0, 0, 0)
    solved_gain = ci([float(r["grep"]["solved"]) for r in pairs], [float(r["ragnar"]["solved"]) for r in pairs]) if pairs else (0, 0, 0)

    lang_groups, lang_lines = comparison(holdout, lambda r: r["language"], LANGUAGE_NAMES, languages)
    repo_groups, repo_lines = comparison(holdout, lambda r: r["repo"], None, [e["name"] for e in entries])
    curated = [r for r in final if r["source"] == "curated"]
    cat_groups, cat_lines = comparison(curated, lambda r: r["category"], category_names, list(CATEGORIES))
    source_groups, source_lines = comparison(holdout, lambda r: r["source"], t("sources"), ["curated", "history"])
    split_lines = [[label, str(stats(rows, "ragnar")["n"]), num(stats(rows, "grep")["mrr"]), num(stats(rows, "ragnar")["mrr"]),
                    pct(stats(rows, "grep")["solved"]), pct(stats(rows, "ragnar")["solved"])]
                   for label, rows in ((t("split_dev"), dev), (t("split_holdout"), holdout))]

    common = {r["repo"] for r in baseline}
    v0 = [r for r in baseline if r["split"] == "holdout"]
    now = [r for r in holdout if r["repo"] in common]
    now_ids = {r["id"]: r for r in now}
    paired = [(r, now_ids[r["id"]]) for r in answerable(v0) if r["id"] in now_ids]
    evolution_lines, evolution_groups = [], []
    for value in sorted(common):
        a, b = [r for r in v0 if r["repo"] == value], [r for r in now if r["repo"] == value]
        sa, sb = stats(a, "ragnar"), stats(b, "ragnar")
        if sa["n"]:
            evolution_groups.append((f'{value} ({sa["n"]})', sa["mrr"], sb["mrr"]))
            evolution_lines.append([esc(value), str(sa["n"]), num(sa["mrr"]), num(sb["mrr"]), pct(sa["solved"]), pct(sb["solved"]),
                                    num(sa["recall10"]), num(sb["recall10"])])
    evolution_gain = ci([a["ragnar"]["rr"] for a, _ in paired], [b["ragnar"]["rr"] for _, b in paired]) if paired else (0, 0, 0)
    v0_stats, now_stats = stats(v0, "ragnar"), stats(now, "ragnar")

    negatives = [r for r in final if r["category"] == "negative"]
    negative_note = ""
    if negatives:
        negative_note = t("negative").format(n=len(negatives), grep=thousands(median(r["grep"]["tokens"] for r in negatives)),
                                             ragnar=thousands(median(r["ragnar"]["tokens"] for r in negatives)))

    base_by_repo = {r["repo"]: r for r in base_index["repos"]}
    index_lines = [[esc(r["repo"]), thousands(r["files"]), thousands(r["chunks"]), thousands(r["symbols"]), f'{thousands(r["seconds"])} s',
                    num(r["chunks"] / max(r["seconds"], 0.1), 1),
                    thousands(base_by_repo[r["repo"]]["chunks"]) if r["repo"] in base_by_repo else "-",
                    thousands(base_by_repo[r["repo"]]["symbols"]) if r["repo"] in base_by_repo else "-"]
                   for r in index["repos"]]
    chunks_total = sum(r["chunks"] for r in index["repos"])
    seconds_total = sum(r["seconds"] for r in index["repos"])
    size = index.get("database_bytes", 0) / 1024 / 1024

    secret_repos = [name for name, s in secrets.items() if s["with_findings"]]
    headline = t("headline_win") if gain[1] > 0 else t("headline_loss")
    finished = [r for r in agents if "failed" not in r]
    agent_grep = [r["input_tokens"] for r in finished if r["arm"] == "grep"]
    agent_ragnar = [r["input_tokens"] for r in finished if r["arm"] == "ragnar"]
    context_tile = (
        (thousands(median(agent_ragnar)), t("tile_context"), t("tile_context_sub").format(value=thousands(median(agent_grep))))
        if agent_ragnar and agent_grep else
        (thousands(ragnar["tokens"]), t("tile_tokens"), t("tile_tokens_sub").format(value=thousands(grep["tokens"]))))
    hero = "".join(
        f'<div class="tile"><div class="big">{value}</div><div class="what">{esc(what)}</div><div class="sub">{esc(sub)}</div></div>'
        for value, what, sub in (
            (num(ragnar["mrr"]), t("tile_mrr"), t("tile_mrr_sub").format(value=num(grep["mrr"]))),
            (pct(ragnar["solved"]), t("tile_solved"), t("tile_solved_sub").format(value=pct(grep["solved"]))),
            context_tile,
            (str(ragnar["n"]), t("tile_holdout"), t("tile_holdout_sub")),
        ))
    by_language = {name: [r for r in holdout if r["language"] == name] for name in languages}
    best_language = max(by_language, key=lambda name: stats(by_language[name], "ragnar")["mrr"] - stats(by_language[name], "grep")["mrr"])
    verdict = t("verdict").format(ragnar=num(ragnar["mrr"]), grep=num(grep["mrr"]), best=LANGUAGE_NAMES[best_language],
                                  rtok=thousands(ragnar["tokens"]), gtok=thousands(grep["tokens"]))
    if agent_ragnar and agent_grep:
        by_grep = {r["id"]: r for r in finished if r["arm"] == "grep"}
        pairs_agent = [(by_grep[r["id"]], r) for r in finished if r["arm"] == "ragnar" and r["id"] in by_grep]
        turns = 1 - mean(b["turns"] for _, b in pairs_agent) / mean(a["turns"] for a, _ in pairs_agent)
        cost = sum(b["cost_usd"] for _, b in pairs_agent) / sum(a["cost_usd"] for a, _ in pairs_agent) - 1
        context = ci([a["input_tokens"] for a, _ in pairs_agent], [b["input_tokens"] for _, b in pairs_agent])
        verdict += t("verdict_agent").format(
            ragnar=pct(mean(b["correct"] for _, b in pairs_agent)), grep=pct(mean(a["correct"] for a, _ in pairs_agent)), turns=pct(turns),
            context=t("context_unproven") if context[1] < 0 < context[2] else t("context_changed"), cost=pct(abs(cost)),
            direction=t("higher") if cost > 0 else t("lower"))
    limits = "".join(f"<li>{esc(t)}</li>" for t in extras.get("limits", []))
    next_steps = "".join(f"<li>{esc(t)}</li>" for t in extras.get("next", []))
    experiments = extras.get("experiments", [])
    experiments_html = ""
    if experiments:
        experiments_html = (f'<section id="experiments"><h2>{t("experiments_title")}</h2><p>{t("experiments_intro")}</p>'
                            + table(t("experiments_head"), [[esc(e["name"]), esc(e["result"]), esc(e["decision"])] for e in experiments],
                                    numeric_from=9)
                            + "</section>")
    secret_note = ""
    if secret_repos:
        secret_note = t("secrets").format(n=len(secret_repos), total=len(secrets), names=esc(", ".join(secret_repos)))

    repos_list = "".join(t("repo_line").format(name=esc(e["name"]), language=esc(LANGUAGE_NAMES[e["language"]]), snapshot=esc(e["snapshot"]))
                         for e in entries)
    finished_at = datetime.fromtimestamp((WORK / args.final / "eval.json").stat().st_mtime)
    return (HEAD + BODY[lang] + FOOT).format(
        lang=lang, title="Ragnar benchmark", projects=len(entries), headline=esc(headline), hero=hero, verdict=esc(verdict),
        date=finished_at.strftime("%Y-%m-%d" if lang == "en" else "%d/%m/%Y"),
        gain=signed(gain[0]), lo=signed(gain[1]), hi=signed(gain[2]),
        solved_gain=signed(solved_gain[0]), solved_lo=signed(solved_gain[1]), solved_hi=signed(solved_gain[2]),
        recall_g=num(grep["recall10"]), recall_r=num(ragnar["recall10"]),
        legend=legend(t("legend_grep"), "Ragnar"),
        lang_chart=bars(lang_groups, "grep", "Ragnar", t("chart_language")), lang_table=table(t("compare_head"), lang_lines),
        cat_chart=bars(cat_groups, "grep", "Ragnar", t("chart_type")), cat_table=table(t("compare_head"), cat_lines),
        repo_table=table(t("compare_head"), repo_lines), source_table=table(t("compare_head"), source_lines),
        split_table=table(t("split_head"), split_lines),
        negative_note=esc(negative_note),
        evo_legend=legend(t("legend_v0"), "Ragnar final"),
        evo_chart=bars(evolution_groups, "v0", "final", t("chart_evolution")),
        evo_table=table(t("evolution_head"), evolution_lines),
        evo_mrr_a=num(v0_stats["mrr"]), evo_mrr_b=num(now_stats["mrr"]), evo_gain=signed(evolution_gain[0]),
        evo_lo=signed(evolution_gain[1]), evo_hi=signed(evolution_gain[2]), evo_n=len(paired),
        agent=agent_section(agents), agent_nav=f'<a href="#agent">{t("agent_nav")}</a>' if agent_ragnar and agent_grep else "",
        experiments=experiments_html, monorepo=monorepo_section(load(ROOT / "monorepo.json")),
        improvements=improvements_rows(extras.get("improvements", [])),
        limits=limits, next_steps=next_steps,
        index_table=table(t("index_head"), index_lines),
        chunks_total=thousands(chunks_total), hours=num(seconds_total / 3600, 1), size=thousands(size),
        latency=thousands(ragnar["ms"]), grep_latency=thousands(grep["ms"]), secret_note=secret_note, repos_list=repos_list,
    )


HEAD = """<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{title}</title>
<style>
:root {{
  color-scheme: light;
  --page: #f9f9f7; --surface: #fcfcfb; --ink: #0b0b0b; --ink2: #52514e; --muted: #6b6a65;
  --grid: #e1e0d9; --base: #c3c2b7; --ring: rgba(11,11,11,.10); --s1: #2a78d6; --s2: #eb6834; --code: #f0efec;
}}
@media (prefers-color-scheme: dark) {{
  :root:not([data-theme="light"]) {{
    color-scheme: dark;
    --page: #0d0d0d; --surface: #1a1a19; --ink: #f0efec; --ink2: #c3c2b7; --muted: #a3a29b;
    --grid: #2c2c2a; --base: #383835; --ring: rgba(255,255,255,.10); --s1: #3987e5; --s2: #d95926; --code: #2c2c2a;
  }}
}}
:root[data-theme="dark"] {{
  color-scheme: dark;
  --page: #0d0d0d; --surface: #1a1a19; --ink: #f0efec; --ink2: #c3c2b7; --muted: #a3a29b;
  --grid: #2c2c2a; --base: #383835; --ring: rgba(255,255,255,.10); --s1: #3987e5; --s2: #d95926; --code: #2c2c2a;
}}
* {{ box-sizing: border-box; }}
body {{ margin: 0; background: var(--page); color: var(--ink); font: 16px/1.55 system-ui, -apple-system, "Segoe UI", sans-serif; }}
main {{ max-width: 980px; margin: 0 auto; padding: 40px 20px 72px; }}
h1 {{ font-size: clamp(1.7rem, 4vw, 2.5rem); line-height: 1.15; margin: 8px 0 12px; letter-spacing: -.01em; }}
h2 {{ font-size: 1.4rem; margin: 0 0 8px; }}
h3 {{ font-size: 1rem; margin: 0 0 6px; }}
p {{ margin: 0 0 12px; color: var(--ink2); max-width: 74ch; }}
.kicker {{ color: var(--muted); font-size: .85rem; margin: 0; max-width: none; }}
section {{ margin-top: 44px; }}
.card {{ background: var(--surface); border: 1px solid var(--ring); border-radius: 10px; padding: 18px; margin: 14px 0; }}
.tiles {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin: 22px 0; }}
.tile {{ background: var(--surface); border: 1px solid var(--ring); border-radius: 10px; padding: 16px; }}
.big {{ font-size: 2rem; font-weight: 650; line-height: 1.1; }}
.what {{ font-size: .92rem; margin-top: 6px; }}
.sub {{ color: var(--muted); font-size: .85rem; }}
.legend {{ display: flex; gap: 18px; flex-wrap: wrap; font-size: .85rem; color: var(--ink2); margin-bottom: 8px; }}
.legend i {{ display: inline-block; width: 12px; height: 12px; border-radius: 3px; margin-right: 6px; vertical-align: -1px; }}
.legend i.s1, rect.s1 {{ background: var(--s1); fill: var(--s1); }}
.legend i.s2, rect.s2 {{ background: var(--s2); fill: var(--s2); }}
svg {{ width: 100%; height: auto; display: block; }}
svg .grid {{ stroke: var(--grid); stroke-width: 1; }}
svg text {{ font: 13px system-ui, -apple-system, "Segoe UI", sans-serif; fill: var(--ink2); }}
svg .axis {{ font-size: 12px; fill: var(--muted); font-variant-numeric: tabular-nums; }}
svg .label {{ fill: var(--ink); }}
svg .value {{ font-size: 12px; font-variant-numeric: tabular-nums; }}
.chart {{ overflow-x: auto; }}
.chart svg {{ min-width: 560px; }}
.scroll {{ overflow-x: auto; margin: 10px 0; }}
table {{ border-collapse: collapse; width: 100%; font-size: .88rem; }}
th, td {{ padding: 7px 10px; border-bottom: 1px solid var(--grid); text-align: left; vertical-align: top; }}
th {{ color: var(--muted); font-weight: 600; }}
td:first-child {{ white-space: nowrap; }}
.n {{ text-align: right; font-variant-numeric: tabular-nums; white-space: nowrap; }}
.note {{ color: var(--muted); font-size: .88rem; }}
.fixes {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; }}
.fix {{ background: var(--surface); border: 1px solid var(--ring); border-radius: 10px; padding: 16px; }}
.fix p {{ font-size: .9rem; margin-bottom: 6px; }}
.evidence {{ color: var(--ink); }}
code {{ background: var(--code); padding: 1px 5px; border-radius: 4px; font-size: .88em; }}
details {{ margin: 10px 0; }}
summary {{ cursor: pointer; color: var(--ink2); }}
ul {{ color: var(--ink2); padding-left: 20px; max-width: 74ch; }}
li {{ margin-bottom: 6px; }}
nav {{ display: flex; gap: 14px; flex-wrap: wrap; font-size: .88rem; }}
nav a {{ color: var(--ink2); }}
.switch {{ float: right; color: var(--ink2); font-size: .85rem; }}
#tip {{ position: fixed; pointer-events: none; background: var(--ink); color: var(--page); padding: 4px 8px; border-radius: 6px; font-size: .8rem; }}
</style>
</head>
<body>
<main>
"""
BODY = {"en": """<p class="kicker"><a class="switch" href="report.pt-BR.html">Português</a>Ragnar benchmark · {date}</p>
<h1>{headline}</h1>
<p>{verdict}</p>
<p>Comparison on {projects} open source projects, in Delphi, Java, C# and Go. The main numbers come from questions kept out of all tuning.</p>
<div class="tiles">{hero}</div>
<p>The MRR gain is <b>{gain}</b>, with a 95% interval from {lo} to {hi}. The gain in solved questions is {solved_gain}, from
{solved_lo} to {solved_hi}. Recall@10 went from {recall_g} with grep to {recall_r} with Ragnar. MRR measures how high the first right file ranks:
1 means first place. A question counts as solved only when the evidence for the answer reaches the context.</p>
<nav>
<a href="#language">By language</a><a href="#type">By question type</a>{agent_nav}<a href="#evolution">Before and after the improvements</a>
<a href="#improvements">Improvements</a><a href="#limits">Limits</a><a href="#method">Method</a>
</nav>

<section id="language">
<h2>By language</h2>
<p>Holdout MRR, with the number of questions in parentheses.</p>
<div class="card">{legend}<div class="chart">{lang_chart}</div></div>
{lang_table}
<details><summary>By repository and by question source</summary>{repo_table}{source_table}</details>
</section>

<section id="type">
<h2>By question type</h2>
<p>Curated questions only, dev and holdout together: each type has few of them. Read this part for direction, not for effect size.</p>
<div class="card">{legend}<div class="chart">{cat_chart}</div></div>
{cat_table}
<p class="note">{negative_note}</p>
</section>

{agent}

{monorepo}

<section id="evolution">
<h2>Before and after the improvements</h2>
<p>The same holdout questions, in the {evo_n} cases from the 5 repositories indexed in both versions. MRR went from {evo_mrr_a} in v0 to
{evo_mrr_b} in the final version: a difference of {evo_gain}, with a 95% interval from {evo_lo} to {evo_hi}.</p>
<div class="card">{evo_legend}<div class="chart">{evo_chart}</div></div>
{evo_table}
</section>

{experiments}

<section id="improvements">
<h2>What changed in the project</h2>
<div class="fixes">{improvements}</div>
</section>

<section id="limits">
<h2>Limits of this result</h2>
<ul>{limits}</ul>
</section>

<section>
<h2>Next steps</h2>
<ul>{next_steps}</ul>
</section>

<section id="method">
<h2>Method</h2>
<p>Each question ran in both arms on the same snapshot, pinned by commit. <b>Without Ragnar:</b> one <code>git grep</code> per term, files
ranked by distinct terms, then the top five read in turn until the answer showed up. This is the best case for grep, because a real agent
cannot always tell it has found the answer. <b>With Ragnar:</b> one <code>search_code</code> call, or the specific tool for symbol and
caller questions.</p>
<p>Curated questions have their file and evidence checked against the snapshot. History questions come from the subjects of commits after the snapshot.
The split between dev and holdout is a hash of the question id. The final round reindexed every repository with the current code, reusing vectors from earlier runs with the same model and chunker.</p>
{split_table}
<p>Final run: {chunks_total} chunks in {hours} CPU hours, database of {size} MB. Median latency of {latency} ms per search, against {grep_latency} ms
for grep with reads, on a single database with the machine shared with other work: this is not a production figure.</p>
{secret_note}
<details><summary>Indexing by repository</summary>{index_table}</details>
<details><summary>Projects and commits</summary><ul>{repos_list}</ul></details>
</section>
""", "pt-BR": """<p class="kicker"><a class="switch" href="report.html">English</a>Benchmark do Ragnar · {date}</p>
<h1>{headline}</h1>
<p>{verdict}</p>
<p>Comparação em {projects} projetos open source, em Delphi, Java, C# e Go. Os números principais vêm de perguntas que ficaram fora de todos os ajustes.</p>
<div class="tiles">{hero}</div>
<p>O ganho de MRR é de <b>{gain}</b>, com intervalo de 95% entre {lo} e {hi}. O ganho em perguntas resolvidas é de {solved_gain}, entre
{solved_lo} e {solved_hi}. Recall@10 foi de {recall_g} no grep para {recall_r} no Ragnar. MRR mede quão alto vem o primeiro arquivo certo:
1 é primeiro lugar. Uma pergunta só conta como resolvida quando a evidência da resposta chega ao contexto.</p>
<nav>
<a href="#language">Por linguagem</a><a href="#type">Por tipo de pergunta</a>{agent_nav}<a href="#evolution">Antes e depois das melhorias</a>
<a href="#improvements">Melhorias</a><a href="#limits">Limites</a><a href="#method">Método</a>
</nav>

<section id="language">
<h2>Por linguagem</h2>
<p>MRR no holdout, com o número de perguntas entre parênteses.</p>
<div class="card">{legend}<div class="chart">{lang_chart}</div></div>
{lang_table}
<details><summary>Por repositório e por origem da pergunta</summary>{repo_table}{source_table}</details>
</section>

<section id="type">
<h2>Por tipo de pergunta</h2>
<p>Só perguntas curadas, somando dev e holdout: são poucas por tipo. Use esta parte para ver a direção, não o tamanho do efeito.</p>
<div class="card">{legend}<div class="chart">{cat_chart}</div></div>
{cat_table}
<p class="note">{negative_note}</p>
</section>

{agent}

{monorepo}

<section id="evolution">
<h2>Antes e depois das melhorias</h2>
<p>Mesmas perguntas de holdout, nos {evo_n} casos dos 5 repositórios indexados nas duas versões. O MRR foi de {evo_mrr_a} na v0 para
{evo_mrr_b} na versão final: diferença de {evo_gain}, com intervalo de 95% entre {evo_lo} e {evo_hi}.</p>
<div class="card">{evo_legend}<div class="chart">{evo_chart}</div></div>
{evo_table}
</section>

{experiments}

<section id="improvements">
<h2>O que mudou no projeto</h2>
<div class="fixes">{improvements}</div>
</section>

<section id="limits">
<h2>Limites deste resultado</h2>
<ul>{limits}</ul>
</section>

<section>
<h2>Próximos passos</h2>
<ul>{next_steps}</ul>
</section>

<section id="method">
<h2>Método</h2>
<p>Cada pergunta rodou nos dois braços sobre o mesmo snapshot, fixado por commit. <b>Sem Ragnar:</b> um <code>git grep</code> por termo, arquivos
ordenados por termos distintos, depois os cinco primeiros lidos em sequência até a resposta aparecer. É o melhor caso do grep, porque um agente real
nem sempre percebe que já achou. <b>Com Ragnar:</b> uma chamada de <code>search_code</code>, ou a ferramenta específica em perguntas de símbolo e de
quem chama.</p>
<p>As perguntas curadas têm arquivo e evidência conferidos contra o snapshot. As do histórico vêm do assunto dos commits posteriores ao snapshot.
A divisão entre dev e holdout é um hash do id da pergunta. A rodada final reindexou todos os repositórios com o código atual, reaproveitando vetores de rodadas anteriores com o mesmo modelo e o mesmo chunker.</p>
{split_table}
<p>Rodada final: {chunks_total} chunks em {hours} horas de CPU, banco com {size} MB. Latência mediana de {latency} ms por busca, contra {grep_latency} ms
do grep com leituras, em um banco único e com a máquina dividida com outras tarefas: não é número de produção.</p>
{secret_note}
<details><summary>Indexação por repositório</summary>{index_table}</details>
<details><summary>Projetos e commits</summary><ul>{repos_list}</ul></details>
</section>
"""}
FOOT = """</main>
<div id="tip" hidden></div>
<script>
const tip = document.getElementById('tip');
document.querySelectorAll('[data-tip]').forEach(el => {{
  el.addEventListener('mousemove', e => {{
    tip.textContent = el.dataset.tip; tip.hidden = false;
    tip.style.left = Math.min(e.clientX + 12, innerWidth - 240) + 'px'; tip.style.top = (e.clientY + 12) + 'px';
  }});
  el.addEventListener('mouseleave', () => {{ tip.hidden = true; }});
}});
</script>
</body>
</html>
"""


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--final", default="final")
    p.add_argument("--baseline", default="v0")
    args = p.parse_args()
    for lang, name in OUTPUTS.items():
        (ROOT / name).write_text(build(args, lang), encoding="utf-8")
        print(f"wrote {ROOT / name}")


if __name__ == "__main__":
    main()
