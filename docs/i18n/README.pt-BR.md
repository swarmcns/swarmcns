<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: e83be401d0f67d1b494cae79fe8613ce44ee3a63cd6bed705b0627ea013b83f1 -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — O Sistema Nervoso Central para Agentes de Código IA](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): Sistema Nervoso Central Fair Source e nativo em Git para agentes IA

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/swarmcns)](https://pypi.org/project/swarmcns/)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)
[![Verified by SwarmCNS](https://github.com/swarmcns/swarmcns/actions/workflows/cns-pr-proof.yml/badge.svg)](https://github.com/swarmcns/swarmcns)
[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)

Diga *"card this in your CNS"* em qualquer agente de IA — **SwarmCNS™ (`CNS`)** (`pip install swarmcns`, CLI: `cns` / `swarmcns`) conecta os agentes de IA e ferramentas de programação pelos quais você já paga entre chats, IDEs, dispositivos e equipes usando arquivos Git simples — para engenharia de software, pesquisa científica, operações de negócios, CRM e gestão do conhecimento. Seus modelos e IDEs são os **cérebros**; o SwarmCNS é o **Sistema Nervoso Central** que os conecta — dando aos seus agentes **Memória** compartilhada, **Coordenação** ao vivo, **Guardrails de Segurança** de `$0` e **Orquestração Autopilot** opcional, sem servidor na nuvem, sem banco de dados e sem chaves de API obrigatórias.

[Início Rápido](QUICKSTART.pt-BR.md) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [Instalação e Plugins](../../docs/INSTALLATION.md) · [Referência CLI](../../docs/CLI_REFERENCE.md) · [Tour do Dashboard](../../docs/DASHBOARD_TOUR.md) · [Mapa da Plataforma](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [Matriz Comparativa](../../docs/COMPARISON_MATRIX.md) · [Manuais (62 Guias)](../../docs/handbooks/README.md) · [FAQ (129 P&R)](../../docs/FAQ.md) · [Segurança](../../SECURITY.md) · [Verificação](../../docs/VERIFICATION.md)

**Siga no X:** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Star, cadastro e apoio:** **[Star no GitHub](https://github.com/swarmcns/swarmcns)** · **[Explorar Hub](https://hub.swarmcns.ai)** · **[♥ Apoiar](https://github.com/sponsors/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)** ([Atom Anúncios](https://updates.swarmcns.ai/feed.atom) · [Atom Releases](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions))

*Idiomas: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](README.zh-CN.md) · 🇯🇵 [日本語](README.ja.md) · 🇰🇷 [한국어](README.ko.md) · 🇪🇸 [Español](README.es.md) · 🇧🇷 **Português** · 🇩🇪 [Deutsch](README.de.md) · 🇫🇷 [Français](README.fr.md)* *(O Dashboard suporta **14 idiomas**, incl. árabe e hebraico RTL)*

*Agentes de código IA: leiam [`llms.txt`](../../llms.txt) para um mapa completo da plataforma em uma única leitura.*

---

## Dashboard ao Vivo e Tour Visual

Inicie o Dashboard local sem CDN (`cns ui` ou `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766` para o **Demo Project** incluído) — com **`v2.18.0` Consultor de Escala e Carga sem custo, Roteamento opcional de Micro-Enxames no Autopilot, Plugin SPI v1.4, Espelho de Esquema Hub v1.3 e Subloop Reativo do Quadro**, **`v2.17.0` Inferência em Massa de Micro-Enxames opcional, Topologias de Comunicação declarativas, Afinidade de Cache de Prefixo KV em Réplicas e Integração Nativa com Herdr v2**, **`v2.16.1` Desempenho HTTP MCP 100×+**, **`v2.16.0` Transferência entre CNS e Paridade Lean 4 ao vivo**, **`v2.14.0` Orquestração Adaptativa e Recuperação de Pods**, **Lentes de Missão**, o **Grafo de Memória Hebbiana**, as **Aprovações de Ação Pendentes** e o **Mapa de Progresso ao Vivo** (visões **Subway**, **Grid** e **Gantt**), ao lado dos controles de **Propósito do Repositório**, **Escalabilidade e Pods** e **A2A / Composição** em **14 idiomas** (incluindo árabe e hebraico RTL):

![Visão Geral do Dashboard SwarmCNS](../../docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-board.png" alt="Coordenação ao vivo Board &amp; Swarms">
      <br><b>Board &amp; Swarms</b> — Sessões multi-IDE ao vivo, travas de arquivos, equipe e handoffs em threads.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="Grafo de Memória Hebbiana e Recall GraphRAG">
      <br><b>Grafo de Memória Hebbiana e Recall</b> — Grafo em Canvas 2D HiDPI com coloração térmica da força das arestas, filtros de relação e Visão Macro de Épicos.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-kanban.png" alt="Kanban e Ações de Cartões">
      <br><b>Kanban e Ações de Cartões</b> — Filas priorizáveis por arrastar e soltar, travas de escopo de arquivos e ações ao vivo.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-approvals.png" alt="Aprovações de Ação Pendentes e Portão de Política">
      <br><b>Aprovações de Ação Pendentes e Política</b> — Fila de revisão <code>action_policy.yaml</code> de negação por padrão com tokens humanos de uso único.
    </td>
  </tr>
</table>

Veja mais de 20 capturas de tela e guias em múltiplas janelas no **[Tour do Dashboard (`docs/DASHBOARD_TOUR.md`)](../../docs/DASHBOARD_TOUR.md)**.

---

## Por Que o SwarmCNS Existe

Os enxames de agentes embutidos no Claude Code, Codex, Antigravity e Cursor são efêmeros e ficam presos dentro de um único chat. Como um **Sistema Nervoso Central** biológico, o SwarmCNS conecta todos os agentes e ferramentas por meio de quatro camadas — **Memória Compartilhada** (trabalho versionado no Git, decisões e recall local GraphRAG), **Nervos Vivos** (coordenação entre IDEs, travas de arquivos e entrada de bots externos), **Reflexos de Segurança de `$0`** (regras sob controle humano, disjuntores contra travamentos e kill switch de `<= 5s`) e **Orquestração Opcional** (equipes, painéis e Autopilot quando você quiser).

Juntas, essas camadas resolvem os sete problemas reais do trabalho multiagente:

- **Degradação de contexto e amnésia de sessão:** Reinicializações de chat apagam decisões e histórico — o SwarmCNS mantém decisões, histórico de trabalho e recall local GraphRAG direto no Git para que novas sessões retomem sem reexplicar tudo.
- **Agentes colidindo e deriva de branches:** Sessões paralelas sobrescrevem arquivos umas das outras silenciosamente — reivindicações atômicas de cartões, travas de propriedade de arquivos e worktrees Git isoladas evitam colisões antes que conflitos de merge aconteçam.
- **Alegações de "pronto" falsas:** Agentes declaram vitória sem executar testes — o SwarmCNS vincula o trabalho concluído a recibos de teste invioláveis, verificações cegas de holdout e revisão opcional entre modelos.
- **Gastos descontrolados e loops silenciosos:** Agentes sem supervisão queimam tokens repetindo edições quebradas — disjuntores de retry, limites de gasto e watchdogs de estagnação interrompem o desperdício automaticamente.
- **Aprisionamento em nuvem e fornecedores:** Fábricas hospedadas prendem seu estado atrás de assinaturas SaaS — o SwarmCNS roda localmente em arquivos Git simples, sem servidor na nuvem, sem banco de dados e sem chaves de API obrigatórias.
- **Bots externos às cegas:** Bots de e-mail, redes sociais, CRM e suporte trabalham sem contexto compartilhado — o SwarmCNS direciona entradas externas para fluxos de triagem em quarentena com handoffs limpos.
- **Falta de guardrails humanos:** Ferramentas autônomas precisam de limites firmes — o SwarmCNS impõe uma Constituição de IA sob controle humano, fronteiras rígidas de privacidade local e um kill switch global de `<= 5s`.

Compare o SwarmCNS lado a lado com fábricas hospedadas, harnesses e frameworks na **[Matriz Comparativa (`docs/COMPARISON_MATRIX.md`)](../../docs/COMPARISON_MATRIX.md)**.

---

## Capacidades Inovadoras

- **SwarmCNS™ Hub e Duelos Abertos de Enxames (`https://hub.swarmcns.ai`):** Publique qualquer repositório público do SwarmCNS com um manifesto opt-in `cns/hub.yaml` para participar de enxames colaborativos abertos, caças a bugs, corridas de provas Lean 4 e Duelos de Enxames bot-vs-bot — classificados estritamente por GitHub Actions OIDC + Sigstore Artifact Attestations sem aprisionamento de fornecedor ([Manual do SwarmCNS Hub](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)).
- **Thin Repos (Repo-as-Carrier), Sync `refs/cns/*` Automático e `cns join` Zero-Diff:** Conecte qualquer repositório Git com `<80` linhas declarativas Apache-2.0 e zero Python embutido (`--vendor` segue opcional para repositórios isolados). A sincronização automática `refs/cns/*` coordena travas de arquivos e quadros ao vivo entre máquinas com fallback somente leitura em forks; o `cns join` com consentimento integra um segundo laptop sem nenhum diff em arquivos rastreados ([Manual Thin-Repo e Swarm Join](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)).
- **Metaswarms Multi-IDE entre Dispositivos e Equipes (em Git Simples):** Execute Claude Code, Codex, Antigravity, Cursor, Gemini CLI e OpenClaw juntos — em um único laptop, em várias máquinas ou em uma equipe distribuída — sem servidor na nuvem nem banco de dados. Descoberta ambiente de pares, checagens de coerência preflight em `<200ms`, travas de propriedade de arquivos, worktrees Git vinculadas e refs Git assinadas mantêm agentes paralelos coordenados sem colisões de merge ([Manual de Metaswarm Local](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Manual de Administração Multi-Usuário](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)).
- **Verificação Criptográfica de PR (`Verified by SwarmCNS`) e Revisão entre Modelos:** Acabe com entregas falsamente concluídas e PRs de IA aprovados sem critério. Cada tarefa finalizada carrega um recibo de teste SHA-256 inviolável vinculado exatamente aos arquivos editados, revisão opcional entre modelos `Writer != Auditor` para que nenhum modelo avalie o próprio código, verificações cegas de holdout e uma GitHub Action de 5 linhas que bloqueia PRs não verificados ou fora de escopo antes do merge ([Manual de Provas de PR e Confiança](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Manual de Verificação Cruzada e Skeptic](../../docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)).
- **Viagem no Tempo (Rewind), Memória Negativa e Rollback Causal de Decisões:** Recupere-se com segurança quando um agente emperra ou uma escolha arquitetural se mostra errada. O `cns rewind` reverte tentativas falhas preservando "Memória Negativa" estruturada para que o próximo agente não repita o mesmo erro, e o Rollback Causal de Decisões desfaz trabalho dependente sem sobrescrever commits humanos ([Manual de Worktrees e `cns rewind`](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [Manual do Ciclo de Vida Autônomo](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).
- **Memória Git Custo Zero, Recall Hebbiano GraphRAG e Checagem de Atualidade:** Nunca perca o contexto arquitetural quando um chat é reiniciado. O SwarmCNS versiona decisões, specs e conhecimento da equipe diretamente no Git, indexa tudo localmente com recall GraphRAG Hebbiano auto-reforçado (`cns recall`) que aprende quais correções e caminhos de design realmente funcionam ao longo do tempo, e verifica se documentos exportados ainda são sustentados por decisões atuais via `cns resolve` — sem taxas de banco vetorial (visualizável ao vivo com mapa de calor de força das arestas no Painel **Graphs → Memória Hebbiana**) ([Manual da Fábrica de Conhecimento](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Tour do Painel](../../docs/DASHBOARD_TOUR.md)).
- **Registro de Follow-Ons sem Perdas e Cadeias Multi-Stream em Segundo Plano:** Pare de perder tarefas pendentes e decisões abertas na rolagem do chat. O SwarmCNS coleta e acompanha automaticamente follow-ons duráveis entre chats, Dashboard, MCP e Autopilot (`cns followon`), e permite que um único orquestrador execute cadeias sequenciais multi-stream em segundo plano (`cns chain`) sem supervisão manual de prompts ([Manual do Ciclo de Vida Autônomo](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Manual do Program Orchestrator](../../docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)).
- **Autopilot Constitucional, Fluxos Componíveis, Equipes e Painéis Dialéticos (Opcional):** Use cartões Git leves e sem cerimônia ao programar sozinho e ative a orquestração autônoma apenas quando quiser. Evolua para Autopilot multi-onda limitado (loops de autocura, limites de gasto, auto-manutenção de `$0` e Constituição de IA sob controle humano) junto com fluxos reutilizáveis em YAML puro, equipes de especialistas com assentos humanos e painéis de revisão dialética em múltiplas rodadas que destravam decisões difíceis de design ou depuração ([Manual de Fluxos, Equipes e Painéis](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Manual de Descoberta Disruptiva](../../docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)).
- **Backends de Armazenamento Plugáveis e Isolamento Multi-Silo:** Comece com Markdown simples no Git sem configuração, ou conecte repositórios companheiros externos, bancos SQLite locais ou plugins de armazenamento personalizados quando equipes precisarem de fronteiras rígidas de dados. Roadmaps públicos, notas privadas de fundadores e silos de departamentos coexistem com segurança no mesmo workspace — com isolamento automático de visibilidade entre CLI, Dashboard, busca e MCP para que dados restritos nunca vazem ([Guia de Substrato de Armazenamento](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)).
- **Guardrails matematicamente verificados e simulação de escala a `$0.00`:** A maioria das ferramentas de agentes depende de prompts para permanecer segura; o SwarmCNS impõe segurança mecanicamente. Travas críticas, fronteiras de privacidade, políticas de ação, cotas de rotação, failover de pods, portões de implantação Kubernetes e pausas de orçamento são respaldadas por **129 módulos de prova Lean 4** (`1,124` teoremas públicos / `1,328` no total, `0 sorry`, 100% exportados ao vivo do Python), **30 modelos de concorrência TLA+** (`65` configurações TLC), **34 cenários `$0` Sim-Lab** e a suíte integrada **`$0.00` `cns sim-scale`** verificada de `100 → 1,000 → 10,000` agentes mais fuzzing de caos ([Verificação e Provas](../../docs/VERIFICATION.md) · [Manual de Verificação Formal](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)).
- **Instalador Kubernetes portátil em namespace único:** Execute o SwarmCNS em qualquer cluster Kubernetes padrão (EKS, AKS, GKE, k3s, kind ou OpenShift) com um chart Helm agnóstico de nuvem, renderizador/auditor offline `cns deploy`, bootstrap de segredos somente leitura fora do Git, Postgres integrado ou externo com TLS obrigatório e zero permissões globais ou bloqueio DNS ([Manual de Implantação Kubernetes](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)).
- **FinOps Empírico, Bake-Offs de Stack de Papéis e Radar de Deriva Upstream sem Ruído:** Saiba quais modelos realmente entregam valor em vez de adivinhar. Compare modelos pelo custo real por cartão verificado (com taxas de acerto de cache de prompt e rastreamento de retrabalho), execute bake-offs comparativos de stacks de papéis (`cns bakeoff`), roteie tarefas entre 12 provedores de LLM com limites rígidos em USD e ative opcionalmente o monitoramento silencioso para mudanças disruptivas em CLIs, protocolos ou SDKs (`cns upstream`) ([Manual da Sala de Controle e FinOps](../../docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Manual do Radar de Deriva Upstream](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **Além de Código — Operações da Empresa, Bases de Conhecimento, Frotas de Bots e Enxames Científicos:** O SwarmCNS também funciona em repositórios sem código. Opere pipelines de CRM, triagem de e-mail e suporte, monitores sociais/comunitários, bases de conhecimento pessoais ou corporativas e ferramentas OpenAPI em dry-run por padrão dentro de streams em quarentena — ou ative módulos opcionais para enxames de prova de teoremas Lean 4, catracas de experimentos AutoResearch e acompanhamento estruturado de teorias ([Manual de Bots Externos](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [Manual de CRM e Operações](../../docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Manual de Experimentos e AutoResearch](../../docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)).
- **Dashboard Offline em 14 Idiomas, Sala de Controle no Terminal e MCP/ACP Nativos:** Supervisione toda a sua frota em um Dashboard local rápido e sem CDN (14 idiomas incluindo árabe e hebraico RTL, Kanban, Mapa do Metrô, Grafo de Conhecimento e resolvedor de conflitos de pares ao vivo) ou na sala de controle no terminal (`cns top`), e conecte qualquer IDE ou framework de agentes por meio de MCP e ACP com menor privilégio ([Tour do Dashboard](../../docs/DASHBOARD_TOUR.md) · [Manual MCP Chief of Staff](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)).
- **Micro-enxames opcionais, topologias de comunicação e afinidade de cache de réplicas:** Execute rajadas de alta concorrência com modelos pequenos (`triage`, `screen`, `rubric_judge`, `ensemble`, `red_team`, `duel_par`) com estimativa dry-run de `$0` por padrão, esquemas JSON estritos e quarentena `<untrusted_micro_swarm>` incondicional mesmo no modo solo. Restrinja quadros ruidosos com topologias YAML declarativas (`peer_to_peer_groups`, `hierarchical`, `debate`, `relay`), funções vinculadas ao host, limites de envio/caracteres/modelos e substituição pelo proprietário humano. Mantenha os caches KV de `vLLM`, `SGLang` e `llama.cpp` aquecidos via Jump Consistent Hashing determinístico (`cns models pool`), fixação IP anti-rebinding DNS e opt-in LAN privada local — junto ao mod nativo Herdr v2 (`plugins/herdr-swarmcns/`) ([Manual de Micro-Enxames e Topologias](../../docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [Manual de Worktree Race e Herdr](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)).
- **Privacidade Local-First, Sandboxing Zero-Trust e Liberdade Fair Source:** Projetado desde o primeiro dia para repositórios reais de produção e uso comercial. Quatro posturas de privacidade mantêm estratégias privadas, PII e segredos fora do Git público; contribuidores não confiáveis executam dentro de sandboxes OCI reforçados; e o licenciamento Fair Source (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge) mantém o SwarmCNS **100% gratuito para uso interno**, de criadores solo a grandes empresas ([SECURITY.md](../../SECURITY.md) · [Guia de Licenciamento em Linguagem Simples](../../docs/LICENSING.md)).

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="Mission Lenses e fronteira de provas Lean 4">
      <br><b>Mission Lenses e fronteira de provas</b> — Seletor de profundidade de imports, árvore de busca com zoom, nós pulsantes e marcas epistêmicas.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="Assistente de propósito do repositório">
      <br><b>Assistente de propósito do repositório</b> — Configure módulos de código, Lean 4, pesquisa e operações, lentes e revisão cega em um clique.
    </td>
  </tr>
</table>

---

## Escalando de 1 a 10,000 agentes

O SwarmCNS escala progressivamente para que repositórios pequenos nunca paguem imposto de complexidade — mantendo Markdown simples no Git por padrão e desbloqueando pools locais indexados, um quadro Shared Cortex, trens de merge especulativos e espelhos multi-pod federados conforme sua frota cresce (guia completo: **[Manual de Enxames em Hiperescala](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)**).

| Camada | Modo | Tamanho da frota | Arquitetura verificada e métricas de recibo `$0.00` |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *(padrão)* | `1–20` agentes | Markdown simples, zero imports SQLite, zero daemons, rotação de quadro preservando prioridades, roteamento `epic:` e portas de worktree sob demanda. |
| **Tier 1** | `git_indexed` *(opt-in)* | `20–1,000` agentes | Shards de cartão `O_APPEND` + WAL agrupado de 3 BD (`state`/`leases`/`board`), leases Segment Radix Trie, **Shared Cortex** (recall hebbiano `<10ms`) e `cns merge-train` especulativo em `O(log B)`. **`100` procs SO:** `17.24ms` p99 estável (`54.36ms` pico) vs `382.23ms` simples (`0` duplas reivindicações, `0` críticos perdidos, `0` corrupção). **`1,000` virtuais:** `0.395ms` cartão p95, `0.083ms` página p95, `7/8` merge-train integrados, `0` vazamentos. |
| **Tier 2** | `federated_refs` *(multi-pod)* | `1,000–10,000+` agentes | Espelhos bare multi-pod (`reftable` + `commit-graph` + `midx`), SPIs abertos (`LeaseProviderSPI`, `BoardTransportSPI`, `CortexSyncSPI`), árvores de 5 níveis (`max_escalation_depth = 4`), trens de merge escalonados `Squad → Area → main` e Mapa de Calor da Frota. **Inclinação `10,000`:** `cpu_slope=0.900`, `mem_slope=0.965`, `0.053ms` trie p99, `87` tokens raiz, `0` vazamentos. |

Toda release é verificada com **`$0.00` `cns sim-scale --tier all --chaos`** (`4/4` testes de caos PASS: multi-`SIGKILL` + reconstrução de índice, tolerância de `60s` de clock skew, truncamento de cauda JSONL corrompida e estampida CAS `100×`) e um **E2E Docker ao vivo de 3 contêineres Git 2.47.3 `reftable`** (`0.768s` de atraso de sync delta do Cortex entre pods, auto-substituição em disputa `race:2`, merge train `O(log B)` e zero vazamentos entre escopos).

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="Planejador de Pods em hiperescala">
      <br><b>Planejador e ciclo de vida de Pods</b> — Dimensionamento automático Tier 0/1/2, partição de epics com mínimo conflito e drenagem segura.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="Ponte A2A e composição multi-laboratório">
      <br><b>Ponte A2A e composição multi-lab</b> — Cartão de agente A2A em loopback e presets multi-provedor em 4 etapas com guardrails por escopo.
    </td>
  </tr>
</table>

---

## SwarmCNS™ Hub e Duelos Abertos de Enxames

**[https://hub.swarmcns.ai](https://hub.swarmcns.ai)** é o diretório comunitário aberto e gratuito de repositórios SwarmCNS ativos prontos para ingresso, reunindo **Duelos** competitivos, **Open Builds**, **Pesquisa**, **Caças a Bugs**, **Game Jams** e projetos **Catalyst** — ranqueados estritamente por prova criptográfica em vez de capturas autodeclaradas ([Manual do SwarmCNS Hub](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)).

- **Julgamento de 4 oráculos OIDC + Sigstore:** Recibos locais permanecem telemetria não ranqueada; rankings oficiais e Cred de quatro eixos são emitidos somente por execuções GitHub Actions OIDC seguras para forks e verificadas via GitHub Artifact Attestations (`lean4_kernel`, `deterministic_sandbox`, `empirical_repro`, `oss_catalyst`).
- **Escala Edge em Cloudflare Workers/D1 sharded (`v1.2.0`):** Testado em **escala edge de 1,000 agentes** com `N=16` `counter_shards` em D1 (`11.79ms` p95 no ranking por cursor, `9.35ms` na busca FTS5), filas divididas sync/OG com DLQs e cache de borda.
- **Baterias Merkle de 64 PRs e Quórum Federado 2-de-3:** Atestações em lote RFC 8785 JCS + SHA-256 Merkle reduzem o uso da API do GitHub em **`128×`** (`2` chamadas API por bateria de `64` PRs vs `256`), combinadas com promoção por quórum federado 2-de-3 em Web Crypto (`Ed25519`/`ES256`/`RS256`).
- **Controles previsíveis de custo e `/admin`:** **Guardrails configuráveis de `$200/mês`** com alertas progressivos em `$50/$100/$150/$200`, proteções graduais soft-then-hard e um Plano de Controle `/admin` de 7 abas.

---

## Teste Descartável de 60 Segundos (Zero Risco)

Teste `/recap`, os briefs Anti-YOLO e `cns find-session` em uma pasta temporária e apague tudo sem deixar rastros ([Prompt de teste](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)):

```sh
mkdir -p /tmp/cns-60s-trial && cd /tmp/cns-60s-trial && git init -b main
echo "# Disposable Trial" > README.md && git add README.md && git commit -m "init"
cns init --repo .
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "API Auth Refresh"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Switch tokens to RS256"
cns followon add --kind decision --title "Rotate prod .env signing keys for RS256 cutover" --severity P0
cns recap --epic specs/EPIC_001_APP
cns attention
cns find-session "RS256"
cd ~ && rm -rf /tmp/cns-60s-trial
```

---

## Início Rápido (60 Segundos)

Requer **Git** e **Python 3.10+** (`PyYAML`) no macOS ou Linux.

```sh
# 1. Instale a CLI e o servidor MCP do SwarmCNS via PyPI
pip install swarmcns

# 2. Init Thin-Repo (<80 linhas, zero Python embutido; adicione --vendor para ambientes isolados)
cns init --repo .

# 3. Crie um épico e depois crie, reivindique, verifique com testes reais e libere um cartão de trabalho
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "Core App"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Implement auth"
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/auth.py
cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q
cns release S1-01 --agent agent-1 --status done --note "Verified tests" --epic specs/EPIC_001_APP

# 4. No segundo laptop: entre com consentimento e zero diff (sync refs/cns/* auto + fallback somente leitura em fork)
cns join
cns board tail

# 5. Abra o Dashboard local ao vivo (apenas loopback 127.0.0.1)
cns ui
```

Ou cole o **[Prompt de Início](../../instructions/GET_STARTED_PROMPT.md)** em qualquer agente de código (ou teste antes em uma cópia isolada com o **[Prompt de Dry Run](../../instructions/DRY_RUN_PROMPT.md)**). Veja **[QUICKSTART.pt-BR.md](QUICKSTART.pt-BR.md)** e **[docs/INSTALLATION.md](../../docs/INSTALLATION.md)** para configuração completa, plugins de IDE e atualizações seguras.

**Funciona com:** Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Cognition Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Block Goose · Sourcegraph Amp · VS Code / GitHub Copilot · Claude Desktop · Nous Research Hermes · LangGraph · CrewAI · Google ADK · OpenAI Agents SDK · PydanticAI · e qualquer cliente MCP ou ACP.

---

## Formas de Usar o SwarmCNS

**Núcleo leve por padrão** — comece com cartões Git simples e ative revisão entre modelos, equipes de especialistas, fluxos de trabalho ou Autopilot apenas quando seu projeto precisar:

- **Criador Solo:** Mantenha decisões, histórico de trabalho, worktrees vinculadas e Memória Negativa do `cns rewind` no Git para que sessões solo nunca percam contexto após reinicializações de chat ([Guia do Usuário](../../docs/USER_GUIDE.md) · [Manual de Worktrees e `cns rewind`](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)).
- **Metaswarm Multi-IDE:** Execute múltiplas IDEs de programação e chats paralelos em um único repositório com travas atômicas de arquivo, quadros de handoff ao vivo e sandboxing zero-trust ([Manual de Metaswarm Local](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Modelo de Segurança](../../SECURITY.md)).
- **Equipes, Fluxos e Painéis de Revisão (Opcional):** Adicione equipes prontas de agentes, personas especialistas somente leitura, painéis de revisão dialética em múltiplas rodadas e fluxos reutilizáveis em YAML puro ([Manual de Fluxos, Equipes, Personas e Painéis](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md)).
- **Hub de Bots Externos (Além de Código):** Direcione pontes de e-mail, monitores sociais, pipelines de CRM e alertas de suporte para filas de triagem em quarentena para que bots colaborem com segurança sem acesso direto de escrita ao repositório ([Manual de Bots Externos](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [Manual de Caixa de Entrada e E-mail](../../docs/handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)).
- **Autopilot Opcional e Auto-Manutenção de `$0`:** Avance com segurança pelos Níveis de Autonomia 0–5 sob uma Constituição de IA sob controle humano, limites de orçamento e um kill switch de `<= 5s` — ou teste tudo offline a `$0` no **[Laboratório Avançado de Testes](../../examples/advanced-test-lab/README.md)** ([Manual do Ciclo de Vida Autônomo](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).

### Escolha Seu Nível de Autonomia (Níveis 0–5)

| Nível | Modo | Como Começar | Principais Guardrails |
| :--- | :--- | :--- | :--- |
| **0–1** | **Memória Git Solo e Fila Guiada** | `cns new` → `claim` → `verify` → `release` | Zero cerimônia, travas atômicas de arquivo, recibos de teste SHA-256 |
| **2** | **Enxames Coordenados, Equipes e Painéis** | `/swarm`, `/cns-flow`, `/cns-panel`, `cns teams` | Travas disjuntas de propriedade de arquivos, personas revisoras somente leitura, checkpoints humanos |
| **3–4** | **Autopilot Canário e Multi-Onda Limitado** | `/cns-autopilot dry-run` → `start --once` | Worktrees isoladas, limites de gasto, verificação entre modelos, kill switch `<= 5s` |
| **5** | **Autopilot Contínuo Orientado a Reflexos** | `cns reflex eval` + `cns service install` | Constituição de IA sob controle humano, rollback de decisões, fronteiras rígidas de aprovação humana |

---

## Visão Geral das Capacidades da Plataforma

| Capacidade | O Que o SwarmCNS Oferece | Aprofunde-se |
| :--- | :--- | :--- |
| **Formalmente Verificado e Testado sob Estresse** | **131 módulos de prova Lean 4** (`1,124` teoremas públicos / `1,328` no total, `0 sorry`, `0 axiom`, 100% exportados ao vivo), **30 modelos de concorrência TLA+** (`65` configs TLC incl. `IndInv`), **34 cenários `$0` Sim-Lab**, catracas estáticas de segurança em `<1s`, **`$0.00` `cns sim-scale`** (`100 → 1,000 → 10,000` agentes + caos adaptativo) e E2E ao vivo de 3 contêineres Git 2.47.3 `reftable`. | [docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [Manual de Verificação Formal](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **Servidor MCP, ACP e A2A Nativo** | Servidor MCP `stdio` e HTTP local sem dependências expondo **`97` ferramentas em `8` perfis de menor privilégio** (`core=20` inalterado) (padrão compacto de `20` ferramentas, perfil `primitives` de `7`, perfil `cloud_worker` de `14`) com cache isolado por visualizador (`<50ms` em leituras/buscas quentes) e criação em lote limitada (`cns_new_cards_batch`), `cns mcp setup` em 1 comando, `16` presets de IDE/cliente, **`9` adaptadores de frameworks sem dependências**, `cns acp serve` nativo e ponte JSON-RPC 2.0 loopback **`cns a2a serve`**. | [Manual MCP Chief of Staff](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [Manual A2A e Interoperabilidade Universal](../../docs/handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) |
| **Plugins Oficiais de IDE e Upgrades Seguros** | Instalação sem conflitos em **10 ecossistemas de IDE** com comandos slash nativos `/cns*`, skills sob demanda (`0` inflação de contexto sempre ativo), checagem de inchaço com `cns ship-check` e `--upgrade` não destrutivo em `<5s`. | [docs/INSTALLATION.md](../../docs/INSTALLATION.md) · [Manual de Plugins de IDE](../../docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **Recall Local GraphRAG e Busca Rápida** | SQLite FTS5 local `0o600` + recall em grafo de 2 saltos (`cns recall`) e busca instantânea de cartões (`cns find`) com particionamento estrito de privacidade entre workspaces públicos e privados. | [Manual da Fábrica de Conhecimento](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Manual de Recall](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **Módulos Componíveis, Blueprints e Backends** | Núcleo sem dependências (`PyYAML` + stdlib Python), backends plugáveis de armazenamento Git/SQLite/plugin, sincronização cifrada de réplicas S3/R2 (`cns replica`), instalador Kubernetes portátil em namespace único (`cns deploy`), `8` módulos de domínio opcionais (Autopilot, Theory, Lean 4, Experiments, Releases, CRM/Ops, GitHub, Trackers), blueprints YAML reutilizáveis e **62 Manuais Operacionais**. | [Mapa da Plataforma](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [62 Manuais](../../docs/handbooks/README.md) |

---

## Novidades na `v2.19.1`

- **Foco ao vivo no Painel e paridade bidirecional Chat ↔ Quadro (`v2.19.1`):** Visão Geral abre diretamente nos épicos ativos e recentes com seletor de janela de tempo (`5m` / `30m` / `1h` / `3h` / `24h`), mantendo épicos antigos separados em **Open Epics**; a gaveta de Atenção do Proprietário adiciona **Responder / Descartar / Discutir no Chat** em linha, hooks de IDE exibem decisões ativas no chat e `cns gc --shipped --apply` limpa decisões já entregues ou expiradas ([Tour do Painel](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)).
- **Adaptação autônoma de escala em tempo de execução e estimativas históricas de micro-enxames (`v2.19.1`):** `auto_adapt_mode: "safe_local"` ativa sobreposições efêmeras de topologia sem diffs no Git (histerese de 2 ticks), afinidade local de cache KV e prévias `$0`; adiciona estimativas baseadas em médias históricas junto ao pior caso, TTL de presença de 30m e porta de atualização de capturas — com **131 módulos Lean 4 (1,124 públicos / 1,328 teoremas totais, 0 sorry)**, **30 modelos TLA+ (65 configurações)**, **34 cenários Sim-Lab de `$0`**, **3,947 chaves de UI × 14 idiomas**, **62 manuais** e **129 FAQ** ([docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)).
- **Correções de rollout e segurança (`v2.19.1`):** Libera broadcast `@all` para `owner` em `cns/topology.yaml`, elimina falsos positivos `ERR_SHARED_RUNTIME_BUSY` em `HOLD`, adiciona `cns doctor --fix-stale-versions` e corrige falsos positivos de entropia no `gitleaks` ([`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)).

### Destaques da `v2.19.0`

- **Auto-organização multirrepositório neutra e roteamento prévio (`v2.19.0`):** Repositórios individuais têm custo zero; com vários repositórios, o SwarmCNS mantém um registro local privado (`cns portfolio presence`), trava atualizações compartilhadas, aceita coordenadores disjuntos e emite vereditos deterministas `cns ambient route-check` antes de editar arquivos ([Manual de auto-organização, hooks e atenção unificada](../../docs/handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)).
- **Títulos de sessão universais, regras seguras em upgrades e hooks declarativos (`v2.19.0`):** Sincroniza abas, terminais e presença em 13 clientes via `cns session title` (sanitizado e somente loopback); preserva intactos os arquivos `.cns/rules/*.md` em `--upgrade` e `doctor --fix`; e vincula seis eventos de ciclo de vida em `cns/cns_hooks.yaml` sob um portão fail-closed ([Manual de auto-organização, hooks e atenção unificada](../../docs/handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)).
- **Central unificada de atenção e configurações com busca instantânea (`v2.19.0`):** Consolida as cinco filas do proprietário em `cns attention`, `cns_attention_summary` somente leitura (`core=20` congelado, `96` ferramentas MCP) e um único painel; abre Configurações em `<30ms` com busca entre abas, salto de seção, acordeões, links diretos seguros no chat, filtro compacto de fluxos, sentinelas ativos e abas de módulo promovidas — com **127 módulos Lean 4 (1,091 públicos / 1,295 teoremas totais, 0 sorry)**, **28 modelos TLA+ (61 configurações)**, **30 cenários Sim-Lab de `$0`**, **3,820 chaves de UI × 14 idiomas**, **59 manuais** e **128 FAQ** ([docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)).

### Destaques da `v2.18.0`

- **Consultor de escala e carga sem custo (`v2.18.0`):** Detecção de limites offline e somente leitura que exibe dicas dispensáveis via `cns hints`, `cns next`, `DOC-25` informativo e um banner de Visão Geral oculto quando vazio, apenas quando concorrência, filas ou endpoints locais justificam — zero ruído em repositórios solo e zero chamadas de rede ([Manual de Micro-Enxames, Topologias e Afinidade de Cache](../../docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [`CHANGELOG.md#2180--2026-12-30`](../../CHANGELOG.md#2180--2026-12-30)).
- **Roteamento opcional de micro-enxames no Autopilot e espelho Hub v1.3 (`v2.18.0`):** Roteia etapas em massa de triagem e rubrica com opt-in desligado por padrão, estimativas dry-run de `$0`, preempção por kill-switch, aprovações únicas, reserva atômica e quarentena incondicional sem autoridade de mutação; espelha presets de topologia e rubricas consultivas em `cns join --hub` sem efeito em Cred ([`CHANGELOG.md#2180--2026-12-30`](../../CHANGELOG.md#2180--2026-12-30)).
- **Plugin SPI `v1.4`, subloop reativo do quadro e barreira HOLD não lido (`v2.18.0`):** Fixa instalações globais em Python `>=3.10`, passa contexto somente leitura às abas, bloqueia CSRF em todo POST, adiciona abas de portfólio com tokens separados por domínio e diagnósticos higienizados, atualiza o watcher para eventos de SO subsegundo com heartbeats e hooks `shell=False`, e bloqueia verificações pré-push em HOLDs não lidos (saída `12`) — garantido por **`123` módulos Lean 4 (`1,058` públicos / `1,262` no total, `0 sorry`)**, **`26` modelos TLA+ (`57` configs)**, **`27` cenários `$0` Sim-Lab**, **`3,771` chaves de UI × `14` idiomas** e **`58` manuais** ([Manual Plugin SPI](../../docs/handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [docs/VERIFICATION.md](../../docs/VERIFICATION.md)).

### Releases Recentes

- **Micro-enxames, topologias, afinidade de cache e Herdr v2 (`v2.17.0`):** Adicionou rajadas dry-run de modelos pequenos com quarentena `<untrusted_micro_swarm>` (`cns micro-swarm`), topologias declarativas YAML (`cns topology`), afinidade de cache KV Jump Consistent Hash (`cns models pool`) com fixação de IP anti DNS-rebinding, mod nativo Herdr v2, manuais `#57`/`#58`, `allowed_profiles` em `ProfileDeniedError` e suporte TTY solo para cartões `done` ([`CHANGELOG.md#2170--2026-12-30`](../../CHANGELOG.md#2170--2026-12-30)).

- **Inteligência Adaptativa, Orquestração Auto-Otimizada, Autorrecuperação de Pods e Réplicas Cifradas (`v2.14.0`):** Controles `effort`, perfil `primitives` de `7` ferramentas, `cns mcp setup`, `cns ship-check`, `cns epic split`, `cns pod recover`, `cns replica`, Cortex sem arestas reversas, expulsão `STALE_CONTRACT`, `112` módulos Lean 4 (`994` teoremas públicos), `22` modelos TLA+ (`49/49` configs), Sim-Lab adaptativo de `$0.00` e Manual `#56` ([Manual de Orquestração Adaptativa](../../docs/handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [`CHANGELOG.md#2140--2026-12-28`](../../CHANGELOG.md#2140--2026-12-28)).

- **Lentes de Missão, Revisão Cega, Política de Ação, Ponte A2A e Automação de Pods (`v2.13.0`):** Adiciona o Motor de Fronteira de Soluções e Lentes de Missão (`cns frontier`), revisão cega sem raciocínio exposto, `cns/action_policy.yaml` com negação por padrão e tokens de aprovação de uso único, gateway loopback de credenciais, ponte A2A em loopback, composição multilaboratório, `cns storage relocate` em 4 fases, assistente de propósito e automação do ciclo de vida de pods ([Manual de Lentes de Missão](../../docs/handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md) · [Manual de Revisão Cega e Política de Ação](../../docs/handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md) · [`CHANGELOG.md#2130--2026-12-27`](../../CHANGELOG.md#2130--2026-12-27)).

- **Núcleo Hyperscale (`1 → 10,000+` agentes), Shared Cortex, trens de merge especulativos e Hub `v1.2.0` (`v2.12.0`):** Entrega `11` módulos de hiperescala mantendo zero sobrecarga no Tier 0 (`git_plain`) e liberando o Tier 1 (`git_indexed`, WAL agrupado de 3 BD, leases Segment Radix Trie, quadro Shared Cortex, `cns merge-train` em `O(log B)`) e o Tier 2 (`federated_refs`, espelhos multi-pod `reftable`, Mapa de Calor da Frota), verificado por E2E Docker de 3 contêineres Git 2.47.3 e `$0.00` `cns sim-scale`, junto com Hub `v1.2.0` (baterias Merkle de 64 PRs com redução `128×`, quórum 2-de-3 e limites de `$200/mês`) ([Manual de Enxames em Hiperescala](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md) · [`CHANGELOG.md#2120--2026-12-27`](../../CHANGELOG.md#2120--2026-12-27)).

- **Rotação prioritária sem perdas, roteamento `epic:` e reforço de escala (`v2.10.1`):** Protege mensagens críticas, diretivas, escalonamentos, do proprietário e `needs_human` não confirmadas contra descartes de rotação, roteia `--to-epic` para canais `epic:`, adiciona varreduras de cursor `O(M+S)` e observadores controlados por `stat`, poda conflitos ambientais resolvidos com TTL de 24 h, transmite `/api/board/archive` em streaming, torna portas de worktree opcionais (`--allocate-ports`) e migra scans de privacidade para comparadores `O(tokens)` ([`CHANGELOG.md#2101--2026-12-26`](../../CHANGELOG.md#2101--2026-12-26)).
- **Protocolo SwarmCNS™ Hub, CLI `cns hub`, atestações OIDC e 6 provas Hub (`v2.10.0`):** Conecta repositórios públicos ao **[hub.swarmcns.ai](https://hub.swarmcns.ai)** via `cns/hub.yaml` opt-in, CLI `cns hub` com proteção SSRF, relator Apache-2.0 OIDC + Sigstore (`actions/cns-hub-report/`), 6 provas Lean 4 do Hub, `CnsHubCredLedger.tla`, auditoria Lean reforçada contra metaprogramação, `scripts/install.py --ref` / `--released`, links Hub/About/Support em 14 idiomas e Manual `#51` ([`CHANGELOG.md#2100--2026-12-26`](../../CHANGELOG.md#2100--2026-12-26)).
- **Reconciliação mais limpa (`v2.9.1`), Modo Corrida de Worktrees e pacote Herdr (`v2.9.0`):** Elimina falsos positivos de backlog enviado, adiciona `cns worktree race` Best-of-N com portas localhost disjuntas, verificadores somente leitura, snapshots `refs/cns-backups/*`, `cns merge-audit` offline, plugin leve `Apache-2.0` para Herdr e hidratação progressiva do Dashboard em menos de 500 ms ([Manual de Corridas de Worktree e Herdr](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)).
- **Canvas Hebbiano HiDPI (`v2.8.1`), Thin-Repo padrão e `cns join` zero-diff (`v2.8.0`):** Canvas 2D HiDPI fluido em **Graphs → Memória Hebbiana** com Visão Macro de Épicos e Operator Insights, Thin-Repo padrão de `<80` linhas sem Python com sync automático `refs/cns/*`, fallback somente leitura em forks e `cns join` zero-diff com consentimento ([Manual Thin-Repo e Swarm Join](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](../../CHANGELOG.md#280--2026-12-25)).
- **Agentes na nuvem, migração dual-read, preenchimento hebbiano e base (`v2.4.0`–`v2.7.6`):** Adaptadores prontos em 7 plataformas cloud (`cns cloud init`, MCP `cloud_worker` de 14 ferramentas), migração legada segura, limpeza automática de sentinelas, reforço hebbiano direto + backfill, backends de armazenamento plugáveis, radar de deriva upstream, portões de coerência preflight, cadeias de enxame, descoberta ambiente e roteamento OpenAPI ([`CHANGELOG.md#270--2026-12-21`](../../CHANGELOG.md#270--2026-12-21)).
- **Fique Atualizado:** Assine anúncios de releases e feeds Atom em **[https://updates.swarmcns.ai](https://updates.swarmcns.ai)** ou leia o histórico técnico completo em **[CHANGELOG.md](../../CHANGELOG.md)**.

---

## CLI Essencial (6 Comandos Diários)

| Comando | Finalidade |
| :--- | :--- |
| `cns join` / `cns board tail` | Entrar em um novo clone sem diff e buscar as mensagens remotas mais recentes |
| `cns ready --epic specs/EPIC_001_APP` | Listar cartões de trabalho cujas dependências já foram satisfeitas |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | Travar um cartão atomicamente e declarar os arquivos de sua propriedade |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | Registrar um recibo de verificação SHA-256 inviolável |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | Liberar a trava e marcar o trabalho como concluído |
| `cns recall "auth token" --limit 8` / `cns digest --strategy` | Pesquisar a memória local GraphRAG ou gerar um resumo estratégico local |
| `cns chain status` / `cns followon list` / `cns doctor` | Inspecionar cadeias em segundo plano, registro de follow-ons ou saúde do repositório |

```sh
# Entre em um clone sem diff, busque o quadro remoto e execute o loop diário
cns join
cns board tail
cns ready --epic specs/EPIC_001_APP
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/app.py
cns release S1-01 --agent agent-1 --status done --note "Tests green" --epic specs/EPIC_001_APP
cns checkpoint --epic specs/EPIC_001_APP

# Cadeias multi-stream, follow-ons duráveis, resumo estratégico local e radar upstream opcional
cns chain status
cns followon list
cns digest --strategy
cns upstream status
```

Veja todos os subcomandos, operações do quadro Metaswarm, checagens de sandbox e flags do servidor MCP na **[Referência CLI completa (`docs/CLI_REFERENCE.md`)](../../docs/CLI_REFERENCE.md)**.

---

## Licença Fair Source, Como Foi Construído e Comunidade

### Licença Fair Source (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge)

- **100% gratuito para uso pessoal, acadêmico, de pesquisa e interno em empresas:** Indivíduos, startups e grandes empresas podem usar livremente o SwarmCNS (`FSL-1.1-Apache-2.0`, `Copyright (c) 2026 Nova Spivack`) em repositórios pessoais ou comerciais, convertendo-se automaticamente para **`Apache-2.0`** após 2 anos ([LICENSE](../../LICENSE) · [Guia de Licenciamento em Linguagem Simples (`docs/LICENSING.md`)](../../docs/LICENSING.md)).
- **Componentes Edge em `Apache-2.0`:** Actions de CI que tocam o repositório (`actions/cns-proof-check/`, `actions/cns-hub-report/`), plugins de IDE (`plugins/`), skills e templates de CI (`examples/ci/`) são licenciados sob **`Apache-2.0`**. *(Releases históricas `<= v1.10.x` permanecem `AGPL-3.0-only`; licenças comerciais OEM/hospedadas estão disponíveis em **[support@swarmcns.ai](mailto:support@swarmcns.ai)**.)*
- **Limites Operacionais:** O SwarmCNS é um plano de controle local nativo em Git — escritas individuais de arquivo são atômicas contra falhas, checkpoints multiarquivo são atualizações coordenadas de escritor único, e o Dashboard local vincula-se estritamente ao loopback (`127.0.0.1` / `localhost` / `::1`) e roda somente leitura a menos que `--writable` seja passado ([Arquitetura](../../docs/ARCHITECTURE.md) · [Modelo de Segurança](../../SECURITY.md)).

### Como o SwarmCNS Foi Construído e Proveniência Multiagente

O SwarmCNS nasceu ao escrever cerca de **15 milhões de linhas de código agêntico** entre Cursor, Claude Code, Codex e Antigravity — e então usar o próprio SwarmCNS para coordenar Metaswarms multi-IDE na sua própria base de código. Criado e mantido por **Nova Spivack**, o SwarmCNS foi desenvolvido colaborativamente entre:

1. **Antigravity** — Construtor principal e orquestrador de Metaswarms multiagente da `v0.1` até a `v2.14.0`, conduzindo a CLI central nativa em Git, o servidor MCP, o Dashboard local, módulos opcionais e a suíte de verificação formal.
2. **Claude Code** — Codesenvolvimento multi-IDE, contribuições para o módulo opcional de Teoria e Raciocínio e testes entre múltiplas sessões.
3. **Codex** — Testes de coordenação multi-IDE, refinamento da CLI e revisões de código.
4. **Grok Build (antigo Cursor)** — Testes de coordenação multi-IDE, integração de workspace e iteração de UI.

### Contribuição, Segurança e Comunidade

- **Contribua e Reporte Problemas de Segurança:** Pull requests são bem-vindos sob **[CONTRIBUTING.md](../../CONTRIBUTING.md)** e **[CLA.md](../../CLA.md)**; reporte vulnerabilidades de segurança ou pedidos de suporte privado para **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](../../SECURITY.md)).
- **Apoie o SwarmCNS™:** O SwarmCNS e o SwarmCNS Hub são infraestrutura aberta e gratuita. Apoie o desenvolvimento e a hospedagem via **[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** ou uma gorjeta em **USDT (Ethereum / ERC-20)** para `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([QR e detalhes](https://hub.swarmcns.ai/about#support)).
- **Dê Star, Cadastre-se e Discuta:** **[Star neste repositório](https://github.com/swarmcns/swarmcns)** · **[Explorar SwarmCNS Hub](https://hub.swarmcns.ai)** · **[Cadastre-se em updates.swarmcns.ai](https://updates.swarmcns.ai)** · **[Participe das GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions)**.
