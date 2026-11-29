# Arquitetura

[English](../architecture.md)

## Componentes

| Componente | Código | Papel |
| --- | --- | --- |
| Plugin | `.claude-plugin/`, `.mcp.json`, `skills/`, `hooks/`, `bin/` | Conecta o agente e guia o fluxo |
| CLI | `src/ragnar/cli.py` | Todas as operações, para pessoas e skills |
| Indexador | `chunker.py`, `languages.py`, `delphi.py`, `indexer.py` | Transforma um commit em chunks, símbolos e vetores |
| Grafo de código | `graph.py`, `xref.py` | Liga rotinas aos nomes que usam, no repositório e entre repositórios, eventos de formulário aos handlers e SQL às tabelas |
| Worker | `sync.py`, `events.py` | Acompanha branches, chama o indexador e publica eventos de índice no NATS |
| Recuperação | `search.py`, `llm.py` | O pipeline de busca, e o modelo de chat e o reranker opcionais |
| Servidor MCP | `mcp_server.py`, `acl.py`, `events.py` | Acesso somente leitura para agentes, e eventos de acesso ao grafo no NATS |
| Embedder | `embed_server.py`, `embedder.py` | Embedder de CPU incluído, e cliente para qualquer endpoint |
| Avaliação | `evaluation.py`, `stats.py` | Mede a recuperação contra o grep, e relata o uso real pelas linhas de auditoria |
| Operação | `ops.py`, `migrate.py`, `migrations/`, `cleanup.py` | Teste de fumaça, teste de carga, migrações do esquema e `ragnar gc` |
| Preparação do projeto | `project.py` | `ragnar init` e `ragnar doctor` |
| Configuração | `config.py` | Camadas, validação e fingerprint |

## Fluxo de dados

Indexação:

1. O worker espelha o repositório e resolve o branch acompanhado para um commit.
2. Compara o commit com `index_state`. Modelo novo, configuração de chunking nova ou histórico reescrito levam a uma execução completa. Do contrário, lê os arquivos alterados pelo `git diff`.
3. Lê o conteúdo dos arquivos no commit com `git cat-file`.
4. Normaliza encodings e procura segredos. Um achado interrompe a execução, a menos que o servidor defina `index.secret_action = "skip"`.
5. Monta chunks, símbolos e arestas do grafo de código, além de resumos e notas de contexto quando estão ligados. Depois calcula embeddings fora de qualquer transação. Chunks inalterados reaproveitam seus vetores, e os vetores novos vão para um checkpoint, então uma execução interrompida continua de onde parou.
6. Numa transação curta, trava o repositório, confirma que ninguém gravou, troca os chunks e registra o commit.
7. Numa transação própria, liga o repositório aos nomes que outros repositórios declaram. Depois atualiza as arestas entre repositórios dos outros repositórios, uma transação para cada, lendo só os arquivos que contêm nomes que surgiram ou saíram. O `ragnar sync` faz esta última parte uma vez por passagem. Uma falha aqui deixa o índice gravado; o próximo link começa de novo.

Busca:

1. O agente chama uma ferramenta MCP com um token.
2. O servidor confere o token e resolve quais repositórios ele pode ler.
3. Numa réplica, o `search_code` roda o pipeline de [Técnicas de recuperação](retrieval.md). As outras ferramentas leem símbolos, o grafo de código ou linhas dos chunks.
4. O resultado volta entre delimitadores, e uma linha de auditoria é gravada. Com os eventos ligados, os lugares que a chamada leu vão para o NATS por uma thread separada.

## Decisões de projeto

**Ler commits, nunca o diretório de trabalho.** O índice reflete um estado conhecido, e segredos ou rascunhos não commitados nunca entram. Mudanças locais ficam com a skill `search`.

**Um serviço MCP, muitas réplicas.** Todos os agentes usam o mesmo servidor MCP, sem estado. Ele escala na horizontal atrás de um balanceador, e cada token define quais repositórios o cliente lê. Não existe um MCP separado por perfil de acesso.

**Um escritor, muitos leitores.** Só o indexador grava, e só no primário. O servidor MCP conecta com um papel que só lê, nas réplicas. Um bug ou uma injeção de prompt no caminho da busca não altera o índice.

**Credenciais separadas por serviço.** O processo MCP nunca vê a senha de escrita.

**O índice é dado derivado.** O git é a fonte da verdade, então recuperar é reindexar. Por isso o exemplo não trata de backup.

**Um repositório não configura o servidor.** Ele ajusta o próprio chunking, mas não alcança endpoints, chaves nem a varredura de segredos. Veja [Configuração](configuration.md).

**Polling antes de webhooks.** Polling não precisa de rede de entrada, então funciona atrás de firewall. Quem quer indexar a cada push pode usar os modelos de CI.

**Chamadas de modelo são opcionais.** O pipeline padrão só precisa de um embedder, então o custo fica previsível. O resto é opcional e medido com `ragnar eval`.

**Observadores ficam de fora.** O servidor MCP e o indexador publicam eventos e nunca esperam quem escuta. O [kg](../../kg/README.pt-BR.md), que desenha o índice e as consultas ao vivo, é um serviço Rust separado, com bancos próprios: lê uma réplica e o NATS, então escala e falha separado da busca.

**Só interfaces padrão.** MCP para os agentes. `/v1/embeddings`, `/rerank` e `/chat/completions` para os modelos, além da API Messages da Anthropic para o Claude. Nenhuma parte depende de um fornecedor.

## Modelo de dados

| Tabela | Conteúdo |
| --- | --- |
| `code_chunk` | Uma linha por chunk: localização, tipo, texto, tsvector, embedding |
| `code_symbol` | Uma linha por definição: nome, nome qualificado, assinatura |
| `code_edge` | Grafo de código: rotina para nome (`ref`), rotina para nome de outro repositório (`xref`), controle para handler (`event`), rotina para tabela (`sql_read`, `sql_write`) |
| `code_xref_name` | Por repositório: os nomes de outros repositórios contra os quais as arestas `xref` foram procuradas |
| `index_state` | Por repositório: commit indexado, modelo, fingerprint das configurações, arquivos deixados de fora |
| `embedding_checkpoint` | Vetores de uma execução que ainda não fez commit |
| `summary_cache` | Resumos de arquivo por modelo e conteúdo do arquivo |
| `replication_probe` | Mede o atraso de replicação no teste de fumaça |
| `schema_migrations` | Migrações já aplicadas |

## Organização do repositório

```text
.claude-plugin/   manifestos do plugin e do marketplace
.mcp.json         conexão MCP, preenchida pelas opções do plugin
bin/              o comando ragnar, para os agentes
hooks/            hooks de SessionStart e PreToolUse
skills/           fluxos para agentes
src/ragnar/       pacote Python
tests/            testes
docs/             documentação (docs/pt-BR/ tem a tradução)
example/          infraestrutura de referência
kg/               kg, o índice desenhado como um universo (Rust)
benchmark/        benchmark público e seu relatório
```
