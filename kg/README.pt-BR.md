# kg: o universo do conhecimento

O kg desenha o índice do ragnar como um universo e mostra as consultas ao MCP na hora em que acontecem. Cada repositório é uma galáxia, cada pasta um sistema, cada arquivo uma estrela, cada símbolo um planeta e cada tabela SQL uma nebulosa. Quando um agente pergunta algo ao servidor MCP do ragnar, os lugares de onde veio a resposta piscam por alguns segundos. Passe o mouse numa estrela para ver qual consulta a leu.

[English](README.md) · [ragnar](../README.pt-BR.md)

![O kg mostrando o Online Boutique: agentes consultam o MCP e os arquivos lidos piscam](docs/kg.pt-BR.gif)

O kg também grava cada consulta num banco próprio e ordena os arquivos, pastas e símbolos mais lidos. Esse ranking aponta o que um cache na frente do servidor MCP serviria primeiro.

Ele roda ao lado da infraestrutura do ragnar, como um processo Rust, e nunca fica no caminho de uma busca. Lê o índice de uma réplica de leitura, escuta os eventos que o ragnar já publica no NATS e só chama o servidor MCP quando você faz uma pergunta pela barra lateral. Se algum deles cair, o kg continua servindo o último universo que montou.

## Como funciona

```mermaid
flowchart LR
    indexer[indexador do ragnar] -- "ragnar.index.*" --> nats[NATS]
    mcp[servidor MCP do ragnar] -- "ragnar.mcp.*.*" --> nats
    replica[(Réplica de leitura)] -- "ragnar_reader, só leitura" --> kg[kg serve]
    nats --> kg
    kg -- "list_repos e perguntas da barra, token kg" --> mcp
    kg --> kgdb[(kg.db: universo e busca)]
    kg --> act[(activity.db: consultas e estatísticas)]
    kg -- "HTTP e server-sent events" --> browser[Navegador, WebGL2]
```

1. Quando o indexador grava um repositório, publica `ragnar.index.<repo>` com o commit e a posição do WAL. O kg espera a réplica chegar nessa posição, lê o repositório numa transação somente leitura e troca a galáxia. Uma consulta periódica a cada 60 segundos cobre o evento que se perder.
2. Cada chamada ao MCP publica onde leu, uma mensagem por repositório. O kg descarta os repositórios que o token dele não enxerga, manda o resto para as páginas abertas e põe na fila do `activity.db`.
3. O navegador posiciona o universo por hash: o mesmo índice sempre dá o mesmo desenho, e um arquivo novo não empurra os outros. O desenho usa WebGL2, sem etapa de build e sem biblioteca.

O que o kg lê do ragnar está em [Eventos de índice](../docs/pt-BR/mcp.md#eventos-de-índice) e [Eventos de acesso ao grafo](../docs/pt-BR/mcp.md#eventos-de-acesso-ao-grafo).

## Experimente

A demonstração indexa o [Online Boutique](https://github.com/GoogleCloudPlatform/microservices-demo) (Apache-2.0), onze microsserviços em Go, C#, Node.js, Python e Java, um repositório por serviço. Você precisa de Docker, git e [uv](https://docs.astral.sh/uv/).

```bash
bash kg/example/up.sh                  # ragnar (projeto Compose kg-demo) e kg
uv run python kg/example/traffic.py    # três agentes fazem perguntas por 3 minutos
```

Abra <http://127.0.0.1:8090>. O primeiro índice leva alguns minutos; cada galáxia aparece quando o serviço dela termina. `bash kg/example/down.sh` para tudo, e `-v` apaga também os dados.

A demonstração usa portas próprias no host (MCP 18080, NATS 24222, Postgres 25432, embedder 18001), então não briga com um projeto Compose do ragnar nem com o exemplo de Kubernetes. Senhas, tokens e clones ficam em `kg/example/work/`, que o git ignora.

## Ao lado do seu ragnar

1. Dê ao kg um cliente MCP próprio, com os repositórios que ele pode desenhar:

   ```bash
   uv run ragnar token --name kg --repos "*"
   ```

   Coloque a entrada impressa no `acl.json` do ragnar, reinicie o `ragnar-mcp` (ele lê o ACL na partida) e guarde o token para o `KG_MCP_TOKEN`.

2. Ligue os eventos de índice do indexador, se estiverem desligados: `RAGNAR__EVENTS__PROVIDER=nats` no indexador, como no `example/compose.yaml`. Sem eles o kg se atualiza mesmo assim, pela consulta periódica.

3. Suba o kg na rede do Compose do ragnar:

   ```bash
   KG_MCP_TOKEN=... docker compose -f kg/compose.yaml --env-file example/.env up -d --build
   ```

   `RAGNAR_NETWORK` aponta outra rede (padrão `ragnar_default`).

Sem Docker: `cargo run --release -- serve --config kg.toml` dentro de `kg/`, com `KG_DSN_READ` apontando para uma réplica, ou para o primário com `wait_replica = false`. Copie o [kg.example.toml](kg.example.toml) para começar. O `kg check` testa o banco, o NATS e o token do MCP, e falha quando o servidor MCP lista repositórios que o banco não tem, o que acontece quando dois ambientes respondem na mesma porta.

## Usando

O mouse e o zoom trabalham juntos. De longe, passar o mouse escolhe uma galáxia; mais perto, uma pasta; bem perto, um arquivo. O foco escurece o resto. As ligações que ele usa ficam azuis, e as que o usam ficam rosa.

Os nomes aparecem conforme o zoom aumenta, para achar arquivos e grupos de arquivos com o olho:

| Zoom | Mostra |
| --- | --- |
| Longe | Nome dos repositórios, com arquivos, símbolos e commit |
| Médio | Nome das pastas, com o número de arquivos e as linguagens principais |
| Perto | Nome dos arquivos, os maiores primeiro, sem cobrir um ao outro |
| Mais perto | Embaixo de cada nome, o resumo do arquivo escrito pelo ragnar (com os resumos ligados) ou os símbolos principais |
| Bem perto | Nome dos símbolos |

Arquivos que estão piscando passam na frente, então o lugar que um agente está lendo ganha nome primeiro. A dica do mouse traz o detalhe completo: caminho, última consulta (quando, qual cliente, qual ferramenta, quanto tempo) e o que o arquivo usa e quem o usa.

A barra lateral tem cinco abas:

| Aba | O que faz |
| --- | --- |
| Termos | Busca nomes de arquivos, pastas, símbolos e tabelas no kg.db e leva até o resultado |
| MCP | Pergunta com `search_code`, `find_symbol`, `find_references` ou `trace_flow` usando o token do kg. Os resultados abrem no mapa, e o caminho de um `trace_flow` é desenhado |
| Atividade | As últimas 200 mensagens do MCP, uma por repositório que a consulta tocou. Clique numa para piscar de novo, ou abra o payload |
| Estatísticas | Consultas por hora, tempo por ferramenta (média e p95), os arquivos, pastas, símbolos, repositórios e clientes mais lidos, e os candidatos a cache |
| Ajustes | Duração do piscar, ligações, distância entre itens por nível e por repositório, quais nomes mostrar, idioma |

Os ajustes ficam no navegador. Os padrões vêm do `kg.toml`. A página desenha até 120 galáxias; passando disso ela avisa, e `ragnar.repos` restringe a lista.

## Estatísticas e candidatos a cache

O `activity.db` é um arquivo SQLite separado. O leitor do NATS põe cada consulta numa fila limitada e segue; uma thread grava o que chegou a cada 250 ms numa transação. Com a fila cheia, as consultas novas são descartadas e contadas, então um pico nunca deixa o kg lento, e o servidor MCP nunca espera o kg de qualquer forma. Consultas mais antigas que `activity.retention_days` são apagadas.

| Rota | Devolve |
| --- | --- |
| `GET /api/stats?hours=24&repo=` | Consultas, consultas por hora, tempo por ferramenta, arquivos, pastas, símbolos, repositórios e clientes mais lidos |
| `GET /api/stats/hot?hours=24&min_calls=3` | Arquivos e pastas lidos por pelo menos `min_calls` consultas: candidatos a cache na frente do servidor MCP |

O ragnar publica uma mensagem por repositório que a consulta tocou, e o kg conta mensagens: uma consulta que leu três repositórios conta uma vez em cada. Um arquivo é ordenado pelo número de consultas que o leram e depois pelo número de leituras. O número de clientes distintos separa o ponto quente de um agente só daquele que o time inteiro lê.

## Configuração

`kg.toml`, ou o ambiente com `KG__<SEÇÃO>__<CHAVE>`, como `KG__UI__HIT_TTL_SECONDS=15`. A variável segue o tipo da chave: texto continua texto, e uma lista aceita `["a", "b"]` ou `a, b`. Veja o [kg.example.toml](kg.example.toml).

| Chave | Padrão | Significado |
| --- | --- | --- |
| `server.host`, `server.port` | `127.0.0.1`, `8090` | Onde o kg escuta |
| `server.allowed_hosts` | `["127.0.0.1", "localhost"]` | Cabeçalhos `Host` aceitos, sem a porta |
| `server.ui_token_env` | `KG_UI_TOKEN` | Variável com o token que abre o kg para a rede |
| `server.web_dir` | `""` | Serve a página desta pasta em vez do binário, para desenvolvimento |
| `ragnar.dsn_env` | `KG_DSN_READ` | Variável com o DSN da réplica de leitura (`ragnar_reader`) |
| `ragnar.mcp_url` | `http://127.0.0.1:8080/mcp` | O servidor MCP do ragnar |
| `ragnar.mcp_token_env` | `KG_MCP_TOKEN` | Variável com o token do cliente `kg` |
| `ragnar.mcp_client_name` | `kg` | O nome desse cliente no `acl.json`: as consultas dele piscam em ciano |
| `ragnar.repos` | `["*"]` | Globs que restringem o que o token enxerga |
| `ragnar.wait_replica` | `true` | Esperar a réplica chegar na posição do WAL de um evento. `false` lendo o primário |
| `events.nats_url` | `nats://127.0.0.1:14222` | Servidor NATS |
| `events.user_env`, `password_env`, `token_env` | `KG_NATS_*` | Credenciais do NATS, lidas quando definidas |
| `events.mcp_subject` | `ragnar.mcp.>` | Consultas ao MCP |
| `events.index_subject_prefix` | `ragnar.index` | Eventos de índice: o prefixo e `<prefixo>.>` |
| `events.max_hits_per_second` | `200` | Mensagens mostradas ao vivo por segundo; o resto é contado e fica fora da página, mas é gravado no `activity.db` |
| `build.poll_seconds` | `60` | Intervalo da consulta periódica |
| `build.acl_poll_seconds` | `600` | De quanto em quanto tempo o `list_repos` é relido |
| `build.debounce_seconds` | `5` | Eventos de um repositório dentro dessa janela viram uma reconstrução |
| `build.system_depth` | `2` | Níveis de pasta que formam um sistema: `src/billing/invoice/x.py` fica em `src/billing` |
| `build.db_path` | `data/kg.db` | O universo e a busca por termos |
| `activity.db_path` | `data/activity.db` | Consultas e estatísticas |
| `activity.retention_days` | `30` | Dias de consultas guardados |
| `activity.queue` | `50000` | Consultas esperando a gravação |
| `activity.batch_ms` | `250` | Quanto tempo a gravação junta consultas antes de uma transação |
| `activity.recent` | `200` | Consultas em memória para a aba Atividade |
| `ui.hit_ttl_seconds` | `10` | Quanto tempo um nó pisca, de 1 a 120 |
| `ui.lang` | `auto` | `en`, `pt-BR`, ou o idioma do navegador |

Sem `KG_MCP_TOKEN`, o kg mostra todos os repositórios indexados e a aba MCP fica desligada. Use assim só na sua máquina.

## Segurança

- O kg lê o ragnar com `ragnar_reader` numa sessão somente leitura. Ele só grava os próprios dois arquivos.
- As galáxias são o que o `list_repos` devolve para o token do kg, restrito por `ragnar.repos`. Eventos, resultados de busca, ligações entre repositórios e respostas de outros repositórios nunca chegam à página. O kg guarda a última lista para quando o servidor MCP estiver fora.
- O token do MCP fica no servidor. O navegador nunca o recebe.
- Escutar em `127.0.0.1` não impede que uma página aberta no mesmo navegador chegue ao kg por DNS rebinding. Por isso toda rota, menos `/healthz`, `/readyz` e `/metrics`, confere o cabeçalho `Host` contra `server.allowed_hosts`, o kg não manda cabeçalhos CORS, e `/api/ask` só aceita `application/json`, o que obriga um preflight.
- Para abrir o kg na rede, defina `KG_UI_TOKEN` e ponha o host público em `allowed_hosts`. O navegador manda o token uma vez para `POST /login` e recebe um cookie `HttpOnly`, `SameSite=Strict`, que toda rota `/api` exige.
- Texto vindo do índice, do NATS e do servidor MCP é escrito com `textContent`, nunca como HTML, e a página tem uma Content Security Policy restrita.
- Nenhuma métrica leva nome de repositório ou caminho.

## Operação

| Rota | Para quê |
| --- | --- |
| `GET /healthz` | O processo está de pé |
| `GET /readyz` | O `kg.db` responde |
| `GET /metrics` | Prometheus: builds, eventos mostrados, ocultos, limitados e inválidos, consultas gravadas e descartadas, páginas abertas, dependências no ar |

O kg escala separado do ragnar. Cada instância tem o próprio `kg.db` e `activity.db`, então dê um volume para cada uma. Ele não precisa de mais de um núcleo de CPU: o trabalho pesado acontece uma vez por mudança no índice.

Ao reiniciar, o kg serve na hora o universo do `kg.db` e reconstrói em segundo plano o que mudou. `Ctrl+C` e `docker stop` encerram os streams de eventos abertos, então ele para em um ou dois segundos.

## Desenvolvimento

```bash
cd kg
cargo test                 # testes unitários e os leitores das respostas do MCP contra a saída do próprio ragnar
cargo clippy --all-targets
```

Os leitores das respostas do MCP rodam contra fixtures que os renderizadores do ragnar escrevem. No repositório do ragnar, `tests/test_kg_contract.py` falha quando o formato de uma resposta muda, e `KG_UPDATE_FIXTURES=1 uv run pytest tests/test_kg_contract.py` escreve de novo. O mesmo teste confere que `src/families.json` bate com as famílias de linguagem do ragnar.

`server.web_dir = "web"` serve a página da pasta em vez do binário, então uma mudança em `web/` aparece ao recarregar.
