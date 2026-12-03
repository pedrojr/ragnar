# Benchmark

Mede o Ragnar contra o que um agente faz sem ele, em projetos open source fixados em Delphi, Java, C# e Go.

[English](README.md)

Clones e saídas de execução ficam fora do git, em `repos/` e `work/`. As perguntas, os commits fixados e o relatório são versionados. O relatório tem duas versões: [inglês](report.html) e [português](report.pt-BR.html).

## O que mede

Cada pergunta roda duas vezes no mesmo snapshot.

| Braço | O que faz |
| --- | --- |
| Antes do Ragnar | Um `git grep` por termo, arquivos ordenados por termos distintos, depois os cinco primeiros lidos em sequência até a resposta aparecer. É o melhor caso do grep: um agente real nem sempre percebe que já tem a resposta |
| Depois do Ragnar | Uma chamada de `search_code`, ou `find_symbol` em perguntas de símbolo |

O `agent.py` acrescenta uma terceira medida: o Claude Code responde uma amostra das perguntas, só com ferramentas locais e também com as ferramentas do Ragnar. Os braços roteirizados mostram a qualidade da recuperação. As execuções com agente mostram se essa qualidade chega a uma sessão real.

## Perguntas

| Origem | Onde | Como a resposta é conhecida |
| --- | --- | --- |
| Curadas | `questions/curated/` | Escritas lendo o código. Cada uma tem um arquivo esperado e uma evidência, expressão regular conferida contra o snapshot |
| Histórico | `questions/history/` | O assunto de um commit posterior ao snapshot e os arquivos que ele alterou |

As curadas cobrem conceitos, símbolos, quem chama, fluxos entre arquivos, configuração, perguntas em português sobre código em inglês, perguntas em inglês sobre código em português (`crosslang`), português com termos em inglês (`mixed`), formulários Delphi e perguntas sem resposta no repositório.

**As perguntas se dividem em `dev` e `holdout` por um hash do id.** As falhas de `dev` guiaram as correções. O `holdout` fica sem leitura até o relatório final, então o ajuste não consegue inflá-lo.

## Métricas

| Métrica | Significado |
| --- | --- |
| MRR | Quão alto aparece o primeiro arquivo esperado. 1 é primeiro lugar |
| Recall@5, Recall@10 | Fração dos arquivos esperados entre os 5 ou 10 primeiros |
| Resolvida | A resposta chegou ao agente: o arquivo esperado apareceu, e sua evidência estava no que o braço devolveu |
| Tokens | O que o braço colocou no contexto, a quatro caracteres por token |

As execuções com agente somam duas verificações que não usam modelo. Numa pergunta sem resposta no repositório, a resposta só está certa quando começa com NOT FOUND. Um `path:line` citado é inventado quando o arquivo ou a linha não existe no snapshot.

## Resultados

Rodada de 02/12/2026, com o código atual. Os números abaixo vêm das 605 perguntas do holdout. MRR mede quão alto aparece o primeiro arquivo certo, e resolvida quer dizer que a evidência chegou ao contexto. Os tokens são medianas por pergunta: no grep, a saída dele mais os arquivos lidos até a resposta aparecer; no Ragnar, uma busca.

| Repositório | Perguntas | MRR grep | MRR Ragnar | Resolvidas grep | Resolvidas Ragnar | Tokens grep | Tokens Ragnar |
| --- | --- | --- | --- | --- | --- | --- | --- |
| gin (Go) | 44 | 0,26 | 0,67 | 50% | 77% | 46.209 | 2.032 |
| serilog (C#) | 33 | 0,30 | 0,52 | 52% | 73% | 17.172 | 2.274 |
| jsoup (Java) | 43 | 0,23 | 0,72 | 53% | 79% | 74.711 | 2.275 |
| polly (C#) | 14 | 0,12 | 0,49 | 14% | 57% | 61.142 | 2.141 |
| caddy (Go) | 67 | 0,43 | 0,69 | 67% | 81% | 42.793 | 2.330 |
| heidisql (Delphi) | 71 | 0,54 | 0,68 | 77% | 92% | 63.780 | 2.237 |
| commons-lang (Java) | 40 | 0,34 | 0,97 | 72% | 98% | 135.605 | 2.336 |
| dmvc (Delphi) | 38 | 0,35 | 0,68 | 47% | 84% | 54.716 | 2.258 |
| **8 projetos menores** | **350** | **0,36** | **0,70** | **60%** | **83%** | **56.221** | **2.254** |
| acbr (Delphi) | 255 | 0,05 | 0,30 | 9% | 36% | 116.181 | 2.328 |
| **Os 9** | **605** | **0,23** | **0,53** | **39%** | **63%** | **85.569** | **2.279** |

- O Ragnar coloca de 2.000 a 2.400 tokens no contexto por busca, qualquer que seja o repositório. O grep com leituras vai de 17.000 no serilog a 136.000 no commons-lang, cujos arquivos centrais são grandes.
- O ACBr é o caso difícil: assuntos de commit em português, cerca de 1.900 units e muitos arquivos que poderiam responder à mesma pergunta. Perguntas em inglês sobre o código em português dele são o grupo mais fraco: MRR 0,03 em 4 perguntas.
- Nas perguntas curadas, o Ragnar muitas vezes traz o arquivo certo em primeiro, mas o trecho errado dele. Em perguntas de conceito, o MRR é 0,68, mas a evidência chegou ao contexto em 40%.
- Todos os números acima são da busca sem resumos de arquivo, o padrão. Os resumos entraram como experimento em quatro dos repositórios menores, com ganho pequeno, dentro do ruído. Não foram medidos num projeto grande como o ACBr, onde podem pesar mais. Veja os experimentos do relatório e [resumos de arquivo](../docs/pt-BR/summaries.md).
- Esta rodada mede só a busca. Uma rodada antiga com agente real, de 14/11/2026 e com código anterior a esta rodada, ficou fora dos resultados. O agente ainda precisa ser medido de novo com o código atual.

O [relatório](report.pt-BR.html) traz a divisão por linguagem e tipo de pergunta, os experimentos e os limites.

## Como rodar

Você precisa de Docker, `uv`, cerca de 3 GB de disco e algumas horas em CPU: o embedding é a etapa lenta. Cada comando pode rodar de novo com segurança.

```bash
uv sync --extra embed
docker compose -f benchmark/compose.yaml up -d --wait
RAGNAR_EMBED_THREADS=10 uv run ragnar embedder --host 127.0.0.1 --port 8001 &

uv run python benchmark/bench.py prepare                  # clones, snapshots, perguntas do histórico
uv run python benchmark/validate_questions.py             # respostas curadas contra os snapshots
uv run python benchmark/bench.py index --label final      # banco vazio, depois todos os repositórios
uv run python benchmark/bench.py evaluate --label final
uv run python benchmark/report.py
```

Os resumos de arquivo precisam de um modelo de chat. O arquivo do compose tem um serviço Ollama no perfil `summaries`. Indexe de novo com `--keep`: os vetores são reaproveitados, então só os resumos custam tempo. `--repo` roda um repositório, e o `evaluate` mantém as linhas dos outros:

```bash
docker compose -f benchmark/compose.yaml --profile summaries up -d --wait
docker exec ragnar-benchmark-ollama-1 ollama pull qwen2.5:3b
SUM='--set summaries.enabled=true --set summaries.provider=ollama --set summaries.model="qwen2.5:3b" --set summaries.concurrency=1 --set summaries.timeout=1800'
uv run python benchmark/bench.py index --label final --repo gin --keep $SUM
uv run python benchmark/bench.py evaluate --label final --repo gin --out eval-summaries $SUM
```

Na CPU, um resumo leva de um a dois minutos por arquivo, e o Ollama disputa os mesmos núcleos com o embedder: rode um de cada vez.

O `PYTHONPATH` escolhe o Ragnar em teste, então uma árvore antiga passa pelos mesmos scripts:

```bash
git worktree add benchmark/work/v0-src <commit>
PYTHONPATH=benchmark/work/v0-src/src uv run python benchmark/bench.py index --label v0
```

O `RAGNAR_BENCH_SUITE` aponta os mesmos scripts para outra pasta, com seus próprios `repos.toml`, `questions/`, `repos/` e `work/`. Use para um repositório privado: o código, as perguntas e os resultados ficam fora deste repositório. O `RAGNAR_BENCH_DSN` aponta para outro servidor Postgres. É uma DSN de administrador com `{db}` no lugar do nome do banco, que os scripts preenchem, como `postgresql://postgres:<POSTGRES_PASSWORD>@127.0.0.1:15432/{db}` para o primário da infraestrutura de exemplo. O `RAGNAR_BENCH_EMBEDDER` aponta para outro endpoint de embeddings, no lugar de `http://127.0.0.1:8001/v1`.

```bash
RAGNAR_BENCH_SUITE=/caminho/da/suite-privada uv run python benchmark/bench.py prepare
```

Para as execuções com agente, suba um servidor MCP no banco do benchmark com o `benchmark/serve.py`, que escuta na porta 18080. Defina o mesmo `RAGNAR_BENCH_TOKEN` nos dois terminais. As execuções consomem uso de modelo, por isso o número de perguntas é explícito e cada execução tem um teto de gasto:

```bash
RAGNAR_BENCH_TOKEN=<qualquer texto> uv run python benchmark/serve.py --db final
uv run python benchmark/agent.py --label final --questions 3 --model haiku
uv run python benchmark/agent.py --label negative --category negative --split all --questions 1
uv run python benchmark/agent.py --rescore final      # respostas salvas, pontuadas de novo sem chamar o modelo
```

## Limites

- Assuntos de commit são perguntas imperfeitas e favorecem arquivos que mudam com frequência.
- Uma pergunta respondida por um arquivo grande favorece o grep: esse arquivo tem todas as palavras.
- O braço de grep roteirizado descarta stopwords em inglês e em português: um agente não faz grep de "the" nem de "com".
- O braço de grep roteirizado lê perguntas em português por meio de um `grep_query` em inglês, escrito à mão. As execuções com agente mostram quanto custa uma tradução real.
- A latência aqui vem de um banco sem réplicas, com a CPU também gerando embeddings. Não é um número de produção.
