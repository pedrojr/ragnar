# Changelog

Todas as mudanças relevantes ficam registradas aqui. O formato segue o [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/), e as versões seguem o [Versionamento Semântico](https://semver.org/lang/pt-BR/).

[English](CHANGELOG.md)

## [Unreleased]

### Corrigido

- Uma chave `project` que é texto em vez de tabela num arquivo de configuração para com um erro claro, não com um `TypeError` do Python.
- O `ragnar smoke` mostra a linha do próprio repositório no `list_repos`, não a primeira da lista.

## [0.3.0] - 2026-12-03

### Adicionado

- Eventos de índice: `ragnar index`, `sync`, `remove` e `link` publicam `ragnar.index.<repo>` (e `ragnar.index` depois de um link) no NATS quando o índice já está gravado, com o commit e a posição do WAL. Chave nova `events.index_subject_prefix`. Veja [Eventos de índice](docs/pt-BR/mcp.md#eventos-de-índice).
- [kg](kg/README.pt-BR.md), um serviço Rust que desenha o índice como um universo do conhecimento, faz piscar os lugares que cada consulta ao MCP leu, mostra nomes de arquivos e pastas conforme o zoom e grava as consultas num banco próprio com estatísticas das áreas mais lidas. A demonstração indexa o Online Boutique, um repositório por microsserviço.
- ACBr no benchmark: um projeto Delphi legado grande, em português, com duas novas categorias curadas, `crosslang` (pergunta em inglês, código em português) e `mixed` (português com termos em inglês).
- Um serviço Ollama no `benchmark/compose.yaml`, no perfil `summaries`, com contexto de 8192 tokens.

### Alterado

- Um resumo de arquivo nos resultados cede o lugar ao melhor chunk de código do mesmo arquivo, quando a busca encontrou um. Antes, um resumo em primeiro lugar podia tirar dos resultados o código com a resposta. A confiança da busca continua contando as listas que ranquearam o resumo.
- As ferramentas MCP devolvem só texto, sem esquema de saída, e as instruções do servidor ficaram mais curtas: vai menos texto de definição a cada turno do modelo.
- Quando o embedder não responde, o `search_code` no modo `hybrid` busca com as listas de palavras, símbolos e literais e avisa o agente de que a busca está degradada, em vez de falhar. `ragnar_search_degraded_total` conta essas buscas.
- O braço de grep roteirizado do benchmark também descarta stopwords em português, então perguntas em português não fazem mais grep de palavras como `com` e `dos`.
- O relatório e os READMEs do benchmark cobrem só a busca, em 9 projetos com o ACBr. A rodada com agente real de 14/11/2026, em código anterior, saiu dos resultados.
- `benchmark/bench.py evaluate --repo` mantém as linhas dos outros repositórios.
- A documentação não recomenda mais `retrieval.graph_weight` para fluxos entre arquivos: no benchmark, ele foi neutro ou pior.
- O guia de resumos explica o tamanho de contexto e a fila de pedidos do Ollama.
- Versão 0.3.0. As imagens do exemplo têm a tag `0.3.0`.

### Corrigido

- A consulta da lista do grafo (`retrieval.graph_weight`) calcula os vizinhos uma vez por busca. Antes, o planner refazia o cálculo para cada chunk, e uma busca no gin levava de 25 a 45 s.

## [0.2.0] - 2026-11-18

### Adicionado

- Arestas do grafo de código entre repositórios (tipo `xref`, migração 010): uma rotina que cita uma declaração de outro repositório indexado, na mesma família de linguagem, fica ligada a ela. `call_graph`, `find_references`, `trace_flow`, `repo_map` e a lista do grafo do `search_code` seguem essas arestas dentro dos repositórios que o token pode ler. Cada indexação liga o próprio repositório e depois relê, nos outros, só os arquivos que contêm nomes que surgiram ou saíram; o `ragnar sync` faz os outros uma vez por passagem. Uma aresta cuja declaração está num repositório que o token não pode ler não aparece. Depois de atualizar, rode `ragnar link` uma vez: repositórios que não mudam só são ligados a partir daí.
- `ragnar gc` remove resumos sem uso do cache, checkpoints de embedding de execuções que não voltaram e nomes entre repositórios de repositórios que saíram do índice. Linhas mais novas que `--older-than` (7 dias) ficam.
- `ragnar remove <repo>` tira um repositório do índice, junto com as arestas dos outros repositórios para ele. `--dry-run` só conta.
- Globs na ACL: `"repos": ["billing-*"]` libera todo repositório cujo nome casa, inclusive os indexados depois.
- Eventos de acesso ao grafo (`[events]`, extra `events`): o servidor MCP publica no NATS onde cada chamada leu o índice, uma mensagem por repositório em `ragnar.mcp.<repo>.<tool>`, sem o texto da consulta. Os servidores NATS do exemplo não pedem credenciais: mantenha-os privados. A publicação nunca trava uma chamada; com o NATS fora do ar, as mensagens são descartadas e contadas em `ragnar_events_total`. O Compose e o Kubernetes do exemplo sobem um servidor NATS com os eventos ligados.

### Alterado

- Versão 0.2.0. As imagens do exemplo têm a tag `0.2.0`.

## [0.1.0] - 2026-11-17

### Adicionado

- Plugin para Claude Code na raiz do repositório, com as skills `ragnarize`, `search`, `index`, `evaluate`, `tune`, `maintain` e `infra`.
- Configuração por `.ragnar/config.toml`, com presets, validação e sobrescrita por camadas.
- Perfis de linguagem para Python, JavaScript, TypeScript, Java, Kotlin, C#, Go, Rust, C, C++, PHP, Ruby, Swift, Scala, Bash, SQL e Delphi.
- Suporte a Delphi: fontes em UTF-16 e CP-1252, símbolos de units e métodos, e leitura de formulários.
- Recuperação configurável: fusão ponderada, reforço por símbolo, reranking, multi-query, HyDE, recuperação contextual, diversidade, chunks vizinhos e orçamento de tokens.
- `ragnar init` e `ragnar doctor`, incluindo um bloco gerenciado no `.gitignore`.
- `ragnar sync` e um worker de indexação que acompanha branches dos repositórios.
- `ragnar eval`, com comparação de variantes e estimativa de tokens de contexto.
- Infraestrutura de referência em `example/`, com modelos de CI.
- Documentação em inglês e português do Brasil.
- Ferramentas MCP `find_references`, `file_outline` e `read_code`. `find_symbol` aceita nomes qualificados e casa qualquer parte do nome.
- Lista por arquivo inteiro na fusão (`retrieval.file_weight`) e referências para resultados além do orçamento de tokens (`retrieval.reference_hits`).
- `index.secret_action`, para deixar de fora os arquivos com achados em vez de parar a execução. Só no escopo do servidor.
- `benchmark/`: comparação de antes e depois em projetos open source fixados em Delphi, Java, C# e Go.
- Formulários Delphi binários (`TPF0`) são lidos como texto, e dados de imagem em formulários texto ficam fora dos chunks e do limite de tamanho.
- `llm.provider` e `summaries.provider` (`openai`, `ollama`, `anthropic`), com URLs e modelos padrão. O provedor `anthropic` chama a Messages API, para o Claude Haiku.
- `[summaries]` aceita `provider`, `url`, `model` e `api_key_env` próprios, com `[llm]` como alternativa, além de `language` para o idioma dos resumos.
- `summaries.exclude` no servidor e `index.summary_exclude` no repositório deixam pastas fora dos resumos de arquivos.
- `ragnar summarize`, para ver uma prévia dos resumos de arquivos locais com o modelo configurado.
- Guia [Resumos de arquivos](docs/pt-BR/summaries.md).
- `summaries.timeout` (300 segundos): os resumos rodam na indexação e não dividem mais o `llm.timeout` curto que protege as buscas.
- `ragnar search --kind`, o mesmo filtro do `search_code`.
- `exclude` por repositório no `repos.toml`.
- Um primeiro índice interrompido retoma do seu checkpoint de embeddings (migração 006).
- `RAGNAR_BENCH_SUITE` e `RAGNAR_BENCH_DSN` rodam o benchmark numa suíte privada, e `benchmark/summarize_suite.py` publica só os agregados dela.
- `RAGNAR_EMBED_THREADS` e `RAGNAR_EMBED_MEMORY` na infraestrutura de exemplo.
- `retrieval.rank_normalization`, o desconto por tamanho do ranking lexical, que antes era uma constante.
- Strings literais (mensagens, captions de formulário, SQL) ganham um campo lexical próprio e uma lista de literais na fusão (`retrieval.literal_weight`). A lista só roda quando a pergunta cita um texto entre aspas, e todas as palavras citadas precisam estar nas strings. A migração 007 reescreve `code_chunk`, e a nova versão do chunker força uma reindexação completa que reaproveita os vetores.
- Handlers de evento Delphi carregam o componente, a classe, o caption e o formulário dos controles que os disparam, então palavras da tela chegam ao `.pas`. Palavras para partes da tela (botão, grade, duplo clique) também buscam os nomes que o código dá a elas.
- Trechos focados (`retrieval.excerpts`, ligado por padrão): depois do primeiro, cada resultado mantém só as linhas numeradas em volta das palavras da pergunta, então mais resultados cabem no orçamento. O `search_code` orienta o agente a ler intervalos de linhas em vez de arquivos inteiros.
- `retrieval.doc_weight` escala os resultados de documentação na fusão, para que documentos de visão geral parem de tirar o primeiro lugar do código. O padrão é 0,5: +0,02 de MRR no benchmark público, neutro num monorepo Delphi grande.
- Grafo de código (migração 008): o indexador liga rotinas às declarações que elas citam, eventos de formulário aos seus handlers e rotinas às tabelas que o SQL delas lê ou grava. Novas ferramentas MCP `call_graph`, `trace_flow` e `find_table_usage`; o `find_references` responde pelo grafo quando pode. `retrieval.graph_weight` adiciona à fusão os vizinhos no grafo dos melhores resultados (desligado por padrão).
- O `search_code` marca o resultado com `confidence="low"` e uma nota curta quando só um método de busca achou o primeiro resultado. Nada é escondido.
- Ferramenta MCP `repo_map`: os arquivos de uma pasta que o resto do código mais cita, com suas declarações principais.
- Resumos de arquivo (`[summaries]`, desligado por padrão, migração 009): um modelo de chat escreve duas ou três frases por arquivo de código, com as palavras que o time usaria, buscadas como chunks do tipo `summary`. Ficam em cache pelo conteúdo do arquivo.
- `ragnar stats`: relatório de uso a partir das linhas de auditoria do MCP (chamadas, tokens, buscas vazias ou com baixa confiança, perguntas repetidas) e, com `--labels`, perguntas do uso real: uma busca seguida de `read_code` num arquivo que ela devolveu. As linhas de auditoria agora trazem os paths que a busca devolveu.
- `RAGNAR_STATEMENT_TIMEOUT` (padrão `30s`) limita cada consulta do servidor MCP, e as conexões dele são somente leitura na sessão, além de no role.
- `RAGNAR_LOCAL_EMBED_MODEL` indica o modelo embutido no embedder do exemplo, separado do modelo que as buscas usam.
- As execuções com agente em `benchmark/agent.py` incluem as perguntas sem resposta no repositório, em que o agente precisa responder NOT FOUND, e contam citações inventadas: um arquivo ou linha citado que não existe no snapshot. `--rescore` pontua de novo respostas salvas sem chamar o modelo, e `--category` e `--split all` escolhem as perguntas.

### Alterado

- O `ragnar init` grava por padrão as regras de busca num bloco gerenciado do `AGENTS.md` e do `CLAUDE.md`, quando o projeto tem um. `--no-agent-notes` desliga; `--agents-md` continua aceito. Rodar de novo atualiza o bloco e troca a nota antiga, que era só anexada. O `ragnar doctor` avisa quando nenhum dos dois arquivos tem as regras.
- O hook `SessionStart` do plugin também roda depois de `/clear`, de retomar a sessão e de uma compactação, e avisa o agente que o projeto está indexado e que a skill `search` escolhe a ferramenta. Um hook novo de `PreToolUse` acrescenta um lembrete de uma linha com as ferramentas do índice ao primeiro `Grep`, `Glob` ou busca no shell da sessão. Os dois só rodam em projetos com `.ragnar/config.toml` e nunca bloqueiam uma chamada.
- A skill `search` começa com três perguntas que escolhem entre as ferramentas locais e o índice, cobre `grep`, `rg` e `find` no shell e diz como conferir um resultado de baixa confiança ou possivelmente desatualizado.
- **Incompatível:** o projeto guarda os arquivos do Ragnar em duas pastas. `.ragnar/` é versionada e guarda o `config.toml` (antes o `ragnar.toml` na raiz) e as perguntas de referência em `eval/`. `.rag/` fica fora do git e guarda o `config.local.toml` (antes `ragnar.local.toml`), um arquivo `.env` que a CLI carrega e os relatórios gerados. O Ragnar não lê mais os arquivos da raiz, e o `ragnar doctor` aponta quando eles existem. Os comandos `mcp` e `embedder` nunca carregam o `.rag/.env`.
- `ragnar init` escreve no `.ragnar/config.toml` todas as chaves que um repositório pode definir, comentadas e com o valor padrão, e cria os modelos em `.rag/`. `ragnar eval run` salva o relatório em `.rag/eval/report.json` por padrão.
- **Incompatível:** o projeto mudou de `raglib` para Ragnar, incluindo CLI, variáveis de ambiente, banco, papéis e imagens. Índices montados pelo protótipo precisam ser refeitos.
- A varredura de segredos roda no texto normalizado, então cobre fontes em UTF-16.
- `index.max_file_kb` agora vale 2048 por padrão, e as execuções informam o que deixaram de fora e por quê.
- O ranking lexical pesa os termos pela raridade, remove stopwords em inglês e português e casa por stemming leve.
- Sufixos do português e acentos não separam mais uma palavra das suas variantes, nas perguntas e nos identificadores.
- A lista por arquivo ordena os arquivos por BM25 sobre a contagem de chunks, com penalidade de tamanho. `retrieval.file_weight` passa a valer 2.0, e `retrieval.rrf_k`, 30.
- A varredura de segredos lê os formulários como indexados, então dados de imagem não geram mais achados.
- Perguntas do histórico tiram prefixos de ticket e tipos de commit dos assuntos.
- `balanced` agora devolve 5 resultados em 2.000 tokens, e `economy`, 3 em 1.000: em sessões reais de agente, com 4.000 tokens o agente lia mais contexto do que precisava.
- A nota do agente e as instruções do MCP dizem quando começar pelo índice. Com o texto anterior, os agentes continuavam no grep.
- A reindexação reaproveita os vetores de chunks sem mudança, e os textos chegam ao embedder ordenados por tamanho.
- A migração 005 reescreve `code_chunk`, o que reconstrói o índice vetorial. Espere alguma demora em índices grandes e garanta memória compartilhada para builds paralelos.
- `ragnar sync --watch` relê o `repos.toml` antes de cada passada, então repositórios novos não exigem reinício. Um arquivo que deixa de ser válido mantém a lista anterior.
- Arquivos de instrução para agentes (`AGENTS.md`, `CLAUDE.md`, regras do Copilot e do Cursor) ficam fora do índice, a menos que `index.index_agent_notes` esteja ligado: o agente já os lê, e eles casavam com quase qualquer pergunta.
- O total de chunks usado na raridade dos termos fica em cache até um indexador gravar, em vez de ser contado a cada busca.
- `index.include` e `index.exclude` aceitam um diretório escrito com `/` no fim, como o `index.summary_exclude`. Arquivos já indexados nesse diretório saem do índice com `ragnar index --full`.
- No exemplo de Kubernetes, o servidor MCP e o worker leem o `server.toml`, e o `scripts/up.sh` repassa a eles as chaves de modelo do `.env`. O `k8s/base/embed.env` guarda todas as configurações de embedding, inclusive a URL.
- As perguntas do histórico pulam mensagens de commit que não dizem nada e tiram das respostas os arquivos alterados por mais de 5% dos commits. O benchmark também informa se algum arquivo certo está entre os 10 primeiros (`hit10`) e registra a confiança de cada busca.
- **Incompatível:** rodando dentro de um projeto, a CLI ignora `url`, `api_key_env` e `provider` no `.ragnar/config.toml` commitado, além de `index.secret_scan` e `index.secret_action`, e avisa sobre eles. Um repositório clonado podia apontar os embeddings para um servidor dele, com qualquer variável de chave, ou desligar a varredura de segredos. Mova essas chaves para o `.rag/config.local.toml`; um arquivo indicado por `RAGNAR_CONFIG` continua sendo lido por inteiro.
- A versão do chunker mudou, então os índices são refeitos por inteiro na próxima execução. Chunks sem mudança mantêm os vetores.

### Corrigido

- A recuperação contextual envia ao modelo o texto que o indexador lê, com codificações legadas decodificadas e sem os dados de imagem dos forms. Antes, um arquivo cp1252 chegava ao modelo com caracteres de substituição.
- Os modelos de CI em `example/ci/` fixam o Ragnar num commit, em `RAGNAR_REF`, em vez de instalá-lo do `main`.
- A CLI não confia mais num `.rag/config.local.toml` ou `.rag/.env` rastreado pelo git. Um repositório pode commitá-los mesmo com o `.gitignore` citando os dois, e um clone podia então apontar os embeddings para outro servidor. Um `config.local.toml` rastreado segue as regras do `.ragnar/config.toml`, um `.env` rastreado não é carregado, e o `ragnar doctor` falha nos dois casos.
- A baseline de grep do `ragnar eval` mantém caminhos com `:`. Antes, ela os cortava no segundo dois-pontos.
- Cada resumo de arquivo vai para o cache assim que o modelo responde, e uma chamada que falha deixa sem resumo só aquele arquivo. Antes, um único timeout parava a indexação inteira e perdia todos os resumos já escritos. Depois de três chamadas seguidas com falha, a execução para, para que um modelo fora do ar não deixe sem resumo todos os arquivos alterados.
- Um erro num repositório do `ragnar sync`, de banco ou inesperado, não derruba mais o worker: os outros repositórios e a próxima passagem continuam.
- O `.ragnar/config.toml` de um repositório não trava nem derruba mais o worker de indexação. Os tamanhos de `[index]` precisam ser positivos, `legacy_encoding` precisa ser uma codificação conhecida, e `[index]` e `[project]` precisam ser tabelas.
- Fetch e clone desistem de uma conexão parada em vez de congelar o worker.
- Um formulário Delphi malformado não derruba mais o worker de indexação. Um tamanho negativo num formulário binário entrava em loop infinito, e um código de caractere fora do Unicode ou um formulário aninhado demais gerava um erro que falhava o repositório inteiro. Agora o formulário fica como está, o código inválido é descartado, e um arquivo que ainda não puder ser lido fica de fora e é contado como `unreadable`. O CronJob de exemplo tem `activeDeadlineSeconds`, para que uma execução travada não bloqueie as seguintes.
- Arquivos sem gramática, documentos e componentes de formulário são cortados no orçamento do chunk, como o código. Uma linha longa, como um dump SQL com `INSERT` estendido, virava um único chunk que o Postgres recusava (`string is too long for tsvector`), e o repositório falhava em toda execução. A mudança de versão do chunker provoca uma reindexação completa.
- Um arquivo acima de `index.max_file_kb` fica de fora antes de ser lido, então um dump grande não ocupa mais centenas de megabytes de memória. Formulários têm 16 vezes o limite em disco, pelos dados de imagem que descartam. Arquivos deixados fora do índice por qualquer motivo também ficam fora da varredura de segredos, então uma chave de exemplo num arquivo gerado não para mais o repositório.
- Um formulário ignorado por tamanho não empresta mais as palavras dos seus controles e eventos aos handlers do `.pas`. Isso só afeta formulários acima de `index.max_file_kb` depois de descartados os dados de imagem.
- No Windows e no macOS, a varredura de segredos enxerga arquivos cujos nomes diferem só em maiúsculas, e aceita nomes que o Windows não grava, como `what?.txt`. Antes, `cfg.py` sobrescrevia `Cfg.py` na pasta da varredura e uma chave nele passava sem ser vista, e um nome inválido parava o repositório em toda execução.
- Arquivos com nome fora de UTF-8, como um nome gravado em cp1252 por um Git for Windows antigo, aparecem no log com a dica de renomeá-los. Antes, ficavam de fora sem aviso.
- `index_state.skipped` lista cada arquivo deixado de fora com o motivo (`too large`, `generated`, `secret`, `unreadable`, `name not UTF-8`, `unsafe path`...), em vez de uma contagem por motivo. Uma execução incremental mantém os arquivos ignorados nas execuções anteriores e tira os que vê alterados ou apagados, então a lista sempre descreve o commit indexado.
- O chunker por janelas não repete mais os pedaços de uma linha longa que cai na sobreposição de duas janelas.
- `index.legacy_encoding` precisa ser uma codificação de texto: `hex` ou `rot13` passavam na checagem e falhavam depois em toda execução.
- Dividir em chunks um literal de dados grande (um array de bytes, uma tabela de constantes) leva tempo linear. Um array de 1 MB levava quase dois minutos.
- Os números de linha de janelas, documentos, formulários e arestas do grafo contam só `\n`. Um form feed deslocava todas as linhas depois dele.
- O `ragnar init` conta os nomes de arquivo acentuados ao detectar as linguagens, e o `ragnar init-env` só grava o `.env` depois de ler o `acl.json`.
- O `ragnar eval` lê nomes de arquivo acentuados como eles são. O git os colocava entre aspas, e o conjunto de referência e a linha de base do grep os deixavam de fora.
- O `ragnar init-env` mantém os clientes adicionados à mão no `acl.json` e troca só as duas entradas dele. O `ragnar token --repos "a, b"` não grava mais `" b"`.
- Com `retrieval.graph_weight` ligado, os vizinhos do grafo respeitam `path_prefix` e `kind`, como as outras listas.
- Caminhos da árvore com `..`, começando com `/` ou com um caractere de controle, como uma quebra de linha, ficam fora do índice, e a varredura de segredos se recusa a gravar fora da sua pasta. Os hosts git rejeitam essas árvores, mas uma origem local ou um host sem fsck pode trazer uma.
- O `search_code` chama o embedder, o modelo de chat e o reranker sem segurar uma conexão com o banco, e espera no máximo 10 segundos por vetor de consulta. Antes, um embedder travado podia tomar todas as conexões do pool e derrubar a checagem de prontidão de todas as réplicas do MCP.
- `exclude` no `repos.toml` e `repos` na ACL precisam ser listas. Uma string virava os seus caracteres, e `"vendor/*"` excluía todos os arquivos por causa do `*`.
- `project.languages` precisa citar linguagens conhecidas, como `python`, em vez de não indexar nada com um nome desconhecido.
- O `ragnar init` mantém o fim de linha do `AGENTS.md`, do `CLAUDE.md` e do `.gitignore`, e não mexe no arquivo quando os marcadores do Ragnar estão incompletos ou fora de ordem.
- O hook `PreToolUse` reconhece buscas no shell depois de um argumento entre aspas, e mostra o lembrete mesmo quando a entrada do hook não traz o id da sessão.
- Toda ferramenta MCP que devolve texto do repositório o marca como dado, e os resumos de arquivo e as notas contextuais não deixam mais o conteúdo do arquivo fechar as tags que o delimitam no prompt.
- Palavras acentuadas ficam inteiras no índice lexical.
- Comentários ficam com a declaração que vem depois deles.
- Pastas chamadas `build`, `target` ou `Win32` não escondem mais fontes reais.
- Units Delphi que a gramática não consegue ler mantêm as fronteiras de rotina e os símbolos.
- Literais gigantes se dividem em chunks que cabem no orçamento.
- Chunks com um arquivo inteiro agora citam suas declarações, e arquivos C#, o namespace.
- Um 4xx do embedder vira um erro claro, e as novas tentativas esperam entre si.
- O orçamento de tokens pula um resultado que não cabe e mantém os menores que vêm depois dele.
- O baseline de grep mantém palavras acentuadas inteiras e também busca a forma sem acento, para que perguntas em português tenham uma comparação justa.
- `ragnar migrate --resize-embeddings` também limpa o grafo de código. Antes, um token que citava um repositório pelo nome ainda lia as arestas antigas.
- `ragnar sync --repo` vale para todas as passagens do `--watch`, e um nome que não está no `repos.toml` é um erro.
- `ragnar stats` lê linhas de auditoria com prefixo, como a saída do `docker compose logs`.
- `ragnar smoke` e `ragnar load` avisam com uma mensagem de erro quando falta o `RAGNAR_MCP_TOKEN`.
- A nota contextual fica numa linha só, então o `read_code` e os trechos focados mantêm os números de linha certos.
- O Job de migração do Kubernetes lê a dimensão do embedding do `embed.env`.
- `scripts/index.sh --target k8s` roda o indexador num pod temporário, pelos Services. Antes ele passava por `kubectl port-forward`, que encerra quando o Postgres fecha uma conexão encaminhada, e a execução falhava depois das primeiras consultas. Um clone local viaja como git bundle.
- `scripts/index.sh` no Compose usa o `server.toml`, como o worker, então a próxima passagem do worker não reindexa tudo.
- Um banco inacessível vira uma mensagem de erro da CLI, não um traceback.
- Um byte NUL em qualquer ponto do arquivo o marca como binário. Depois dos primeiros 8 KB ele chegava ao `COPY` final, e o Postgres recusava a execução inteira a cada passagem.
- Um chunk de código que termina numa quebra de linha não informa mais uma linha a mais, e um comentário na linha de um comando fica no chunk desse comando.
- Dois arquivos com os mesmos bytes e gramáticas diferentes, como `a.js` e `b.ts`, não dividem mais a mesma árvore de parse.
- Um mirror segue uma URL nova para o seu nome no `repos.toml`, e um clone interrompido no meio não passa mais por mirror na execução seguinte.
- A proteção contra dois indexadores ao mesmo tempo compara o modelo e a impressão das configurações, não só o commit.
- O `search_code` não lista mais uma referência duas vezes quando o orçamento de tokens descarta resultados.
- `read_code` e `file_outline` preferem o caminho exato, e o `file_outline` devolve um arquivo só, em vez de misturar todos os arquivos com esse nome.
- Uma falha do reranker ou da expansão de consulta volta ao ranking simples em vez de derrubar a busca, e o reranker não descarta mais os resultados que deixa de fora.
- Um token com acesso a todos os repositórios não conta mais todos os chunks a cada chamada.
- O `/readyz` confere o banco sem travar o servidor, e erros do banco chegam aos agentes sem host nem nome de role. URLs de modelo perdem as credenciais nas mensagens de erro.
- Texto do repositório não consegue abrir uma tag `chunk` ou `ref` na saída das ferramentas, uma consulta com mais de 4.000 caracteres é recusada, e uma busca vazia avisa isso.
- O cliente de embeddings repete a chamada depois de um 429 e trata uma resposta sem embeddings como erro.
- Arquivos de configuração e `.env` com BOM UTF-8 carregam, e `A="q" # comentário` no `.env` vira `q`.
- Configurações inteiras recusam `true` e frações, e `embedding.batch`, `embedding.dim`, `retrieval.default_k`, `retrieval.candidates` e `query.variants` precisam ser 1 ou mais.
- O worker avisa sobre chaves de `[index]` que ignora no `.ragnar/config.toml` de um repositório, para um erro de digitação não sumir calado.
- `ragnar eval run --variant` mantém valores de lista inteiros e recusa nome repetido ou `configured`. Linhas do golden escritas à mão são conferidas, e o erro diz qual linha.
- `ragnar doctor` acha um branch que só existe como `origin/<branch>`.
- `ragnar init-env` grava o `.env` com leitura só para o dono.
- No exemplo, um modelo de embedding hospedado não derruba mais o embedder incluído e todos os serviços que esperam por ele. O `scripts/index.sh` mantém uma URL hospedada do `.env`, o `RAGNAR_EMBED_BATCH` chega ao embedder do Compose, a imagem instala o gitleaks da própria arquitetura, e o health check do primário usa TCP, para o `migrate` não começar cedo demais.
- `ragnar load` abre uma sessão MCP nova a cada 10 segundos. Uma conexão mantida aberta fica no pod que alcançou primeiro, então antes os pods criados pelo autoscaler não recebiam tráfego. Uma falha de conexão agora conta como erro, em vez de encerrar o teste.
- A documentação do exemplo e o `SECURITY.md` dizem que o Docker Desktop publica o `LoadBalancer` do Kubernetes em todas as interfaces de rede, e que o WSL precisa de cgroup v2 para versões recentes do Kubernetes.
- O `repos.toml` recusa um repositório listado duas vezes, um nome vazio e `name`, `url`, `branch` ou `token_env` que não sejam texto. Duas entradas com o mesmo nome sobrescreviam o índice uma da outra a cada passada.
- `ragnar_tool_errors_total` também conta chamadas que falham com um erro inesperado, como um erro do banco.
- A indexação para quando o embedder devolve menos vetores do que os textos que recebeu. Antes, os vetores podiam cair nos chunks errados.
- O embedder incluído responde 400 a um corpo que não é um objeto JSON. Antes respondia 500.
- Uma resposta do reranker com índice repetido ou fora do intervalo não repete mais um resultado nem pega um do fim da lista.
- O `scripts/up.sh` funciona com o provisionador kind do Docker Desktop. Os nós dele guardam as próprias imagens, então o Kubernetes continuava rodando a primeira imagem que tinha carregado. Agora o `up.sh` copia cada imagem alterada para os nós e reinicia o embedder.
- O template do GitHub Actions instala o gitleaks em vez de rodar o `gitleaks-action`, que exige chave de licença em repositórios de organização. O `ragnar index` já varre os arquivos que indexa.
- O `ragnar stats` ignora linhas de auditoria sem nome de ferramenta. Antes, elas o faziam falhar.
- No Compose, o `ragnar-mcp` alcança um Ollama rodando no host por `host.docker.internal`, o endereço que o `server.toml` agora sugere para `[llm]`.
- O `scripts/index.sh --target k8s` não mostra mais a dica do Git sobre o branch padrão ao clonar o bundle no pod.
