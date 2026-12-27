<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: f0197988d4a335bf241c06219f27a822a63c9e181df1af3d3fb3dabb922885ae -->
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

[Início Rápido](QUICKSTART.pt-BR.md) · [Instalação e Plugins](../../docs/INSTALLATION.md) · [Referência CLI](../../docs/CLI_REFERENCE.md) · [Tour do Dashboard](../../docs/DASHBOARD_TOUR.md) · [Mapa da Plataforma](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [Matriz Comparativa](../../docs/COMPARISON_MATRIX.md) · [Manuais (52 Guias)](../../docs/handbooks/README.md) · [FAQ (116 P&R)](../../docs/FAQ.md) · [Segurança](../../SECURITY.md) · [Verificação](../../docs/VERIFICATION.md)

**Siga no X:** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Star, cadastro e avisos:** **[Star no GitHub](https://github.com/swarmcns/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)** ([Atom Anúncios](https://updates.swarmcns.ai/feed.atom) · [Atom Releases](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions))

*Idiomas: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](README.zh-CN.md) · 🇯🇵 [日本語](README.ja.md) · 🇰🇷 [한국어](README.ko.md) · 🇪🇸 [Español](README.es.md) · 🇧🇷 **Português** · 🇩🇪 [Deutsch](README.de.md) · 🇫🇷 [Français](README.fr.md)* *(O Dashboard suporta **15 idiomas**, incl. árabe e hebraico RTL)*

*Agentes de código IA: leiam [`llms.txt`](../../llms.txt) para um mapa completo da plataforma em uma única leitura.*

---

## Dashboard ao Vivo e Tour Visual

Inicie o Dashboard local sem CDN (`cns ui` ou `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766` para o **Demo Project** incluído):

![Visão Geral do Dashboard SwarmCNS](../../docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-kanban.png" alt="Kanban e Ações de Cartões">
      <br><b>Kanban e Ações de Cartões</b> — Filas priorizáveis por arrastar e soltar, travas de escopo de arquivos e ações ao vivo.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-board.png" alt="Quadro Metaswarm Multi-IDE e Presença">
      <br><b>Quadro Metaswarm Multi-IDE e Presença</b> — Sessões multi-IDE ao vivo, reservas e passagens de bastão em threads.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-autopilot.png" alt="Autopilot Opcional e Kill Switch">
      <br><b>Autopilot Opcional e Kill Switch</b> — Ondas autônomas limitadas, faixas de orçamento e parada global em <code>&lt;= 5s</code>.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="Grafo de Conhecimento e Recall GraphRAG">
      <br><b>Grafo de Conhecimento e Recall GraphRAG</b> — Grafo interativo ligando decisões, documentos e código.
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

- **Thin Repos (Repo-as-Carrier), Sync `refs/cns/*` Automático e `cns join` Zero-Diff:** Conecte qualquer repositório Git com `<80` linhas declarativas Apache-2.0 e zero Python embutido (`--vendor` segue opcional para repositórios isolados). A sincronização automática `refs/cns/*` coordena travas de arquivos e quadros ao vivo entre máquinas com fallback somente leitura em forks; o `cns join` com consentimento integra um segundo laptop sem nenhum diff em arquivos rastreados ([Manual Thin-Repo e Swarm Join](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)).
- **Metaswarms Multi-IDE entre Dispositivos e Equipes (em Git Simples):** Execute Claude Code, Codex, Antigravity, Cursor, Gemini CLI e OpenClaw juntos — em um único laptop, em várias máquinas ou em uma equipe distribuída — sem servidor na nuvem nem banco de dados. Descoberta ambiente de pares, checagens de coerência preflight em `<200ms`, travas de propriedade de arquivos, worktrees Git vinculadas e refs Git assinadas mantêm agentes paralelos coordenados sem colisões de merge ([Manual de Metaswarm Local](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Manual de Administração Multi-Usuário](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)).
- **Verificação Criptográfica de PR (`Verified by SwarmCNS`) e Revisão entre Modelos:** Acabe com entregas falsamente concluídas e PRs de IA aprovados sem critério. Cada tarefa finalizada carrega um recibo de teste SHA-256 inviolável vinculado exatamente aos arquivos editados, revisão opcional entre modelos `Writer != Auditor` para que nenhum modelo avalie o próprio código, verificações cegas de holdout e uma GitHub Action de 5 linhas que bloqueia PRs não verificados ou fora de escopo antes do merge ([Manual de Provas de PR e Confiança](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Manual de Verificação Cruzada e Skeptic](../../docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)).
- **Viagem no Tempo (Rewind), Memória Negativa e Rollback Causal de Decisões:** Recupere-se com segurança quando um agente emperra ou uma escolha arquitetural se mostra errada. O `cns rewind` reverte tentativas falhas preservando "Memória Negativa" estruturada para que o próximo agente não repita o mesmo erro, e o Rollback Causal de Decisões desfaz trabalho dependente sem sobrescrever commits humanos ([Manual de Worktrees e `cns rewind`](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [Manual do Ciclo de Vida Autônomo](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).
- **Memória Git Custo Zero, Recall Hebbiano GraphRAG e Checagem de Atualidade:** Nunca perca o contexto arquitetural quando um chat é reiniciado. O SwarmCNS versiona decisões, specs e conhecimento da equipe diretamente no Git, indexa tudo localmente com recall GraphRAG Hebbiano auto-reforçado (`cns recall`) que aprende quais correções e caminhos de design realmente funcionam ao longo do tempo, e verifica se documentos exportados ainda são sustentados por decisões atuais via `cns resolve` — sem taxas de banco vetorial (visualizável ao vivo com mapa de calor de força das arestas no Painel **Graphs → Memória Hebbiana**) ([Manual da Fábrica de Conhecimento](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Tour do Painel](../../docs/DASHBOARD_TOUR.md)).
- **Registro de Follow-Ons sem Perdas e Cadeias Multi-Stream em Segundo Plano:** Pare de perder tarefas pendentes e decisões abertas na rolagem do chat. O SwarmCNS coleta e acompanha automaticamente follow-ons duráveis entre chats, Dashboard, MCP e Autopilot (`cns followon`), e permite que um único orquestrador execute cadeias sequenciais multi-stream em segundo plano (`cns chain`) sem supervisão manual de prompts ([Manual do Ciclo de Vida Autônomo](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Manual do Program Orchestrator](../../docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)).
- **Autopilot Constitucional, Fluxos Componíveis, Equipes e Painéis Dialéticos (Opcional):** Use cartões Git leves e sem cerimônia ao programar sozinho e ative a orquestração autônoma apenas quando quiser. Evolua para Autopilot multi-onda limitado (loops de autocura, limites de gasto, auto-manutenção de `$0` e Constituição de IA sob controle humano) junto com fluxos reutilizáveis em YAML puro, equipes de especialistas com assentos humanos e painéis de revisão dialética em múltiplas rodadas que destravam decisões difíceis de design ou depuração ([Manual de Fluxos, Equipes e Painéis](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Manual de Descoberta Disruptiva](../../docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)).
- **Backends de Armazenamento Plugáveis e Isolamento Multi-Silo:** Comece com Markdown simples no Git sem configuração, ou conecte repositórios companheiros externos, bancos SQLite locais ou plugins de armazenamento personalizados quando equipes precisarem de fronteiras rígidas de dados. Roadmaps públicos, notas privadas de fundadores e silos de departamentos coexistem com segurança no mesmo workspace — com isolamento automático de visibilidade entre CLI, Dashboard, busca e MCP para que dados restritos nunca vazem ([Guia de Substrato de Armazenamento](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)).
- **Guardrails Matematicamente Verificados e Sim-Lab de Estresse a `$0`:** A maioria das ferramentas de agentes depende de prompts para permanecer segura; o SwarmCNS impõe segurança mecanicamente. Travas críticas, fronteiras de privacidade e pausas de orçamento são respaldadas por provas Lean 4 verificadas por máquina, modelos de concorrência TLA+ e um Sim-Lab de Gêmeo Digital de `$0` integrado — testado sob estresse com 20–50 agentes simultâneos com zero reivindicações perdidas, zero corrupção de estado e kill switch global de `<= 5s` ([Verificação e Provas](../../docs/VERIFICATION.md) · [Manual de Verificação Formal](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)).
- **FinOps Empírico, Bake-Offs de Stack de Papéis e Radar de Deriva Upstream sem Ruído:** Saiba quais modelos realmente entregam valor em vez de adivinhar. Compare modelos pelo custo real por cartão verificado (com taxas de acerto de cache de prompt e rastreamento de retrabalho), execute bake-offs comparativos de stacks de papéis (`cns bakeoff`), roteie tarefas entre 12 provedores de LLM com limites rígidos em USD e ative opcionalmente o monitoramento silencioso para mudanças disruptivas em CLIs, protocolos ou SDKs (`cns upstream`) ([Manual da Sala de Controle e FinOps](../../docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Manual do Radar de Deriva Upstream](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **Além de Código — Operações da Empresa, Bases de Conhecimento, Frotas de Bots e Enxames Científicos:** O SwarmCNS também funciona em repositórios sem código. Opere pipelines de CRM, triagem de e-mail e suporte, monitores sociais/comunitários, bases de conhecimento pessoais ou corporativas e ferramentas OpenAPI em dry-run por padrão dentro de streams em quarentena — ou ative módulos opcionais para enxames de prova de teoremas Lean 4, catracas de experimentos AutoResearch e acompanhamento estruturado de teorias ([Manual de Bots Externos](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [Manual de CRM e Operações](../../docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Manual de Experimentos e AutoResearch](../../docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)).
- **Dashboard Offline em 14 Idiomas, Sala de Controle no Terminal e MCP/ACP Nativos:** Supervisione toda a sua frota em um Dashboard local rápido e sem CDN (14 idiomas incluindo árabe e hebraico RTL, Kanban, Mapa do Metrô, Grafo de Conhecimento e resolvedor de conflitos de pares ao vivo) ou na sala de controle no terminal (`cns top`), e conecte qualquer IDE ou framework de agentes por meio de MCP e ACP com menor privilégio ([Tour do Dashboard](../../docs/DASHBOARD_TOUR.md) · [Manual MCP Chief of Staff](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)).
- **Privacidade Local-First, Sandboxing Zero-Trust e Liberdade Fair Source:** Projetado desde o primeiro dia para repositórios reais de produção e uso comercial. Quatro posturas de privacidade mantêm estratégias privadas, PII e segredos fora do Git público; contribuidores não confiáveis executam dentro de sandboxes OCI reforçados; e o licenciamento Fair Source (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge) mantém o SwarmCNS **100% gratuito para uso interno**, de criadores solo a grandes empresas ([SECURITY.md](../../SECURITY.md) · [Guia de Licenciamento em Linguagem Simples](../../docs/LICENSING.md)).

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
| **Formalmente Verificado e Testado sob Estresse** | **95 módulos de prova Lean 4** (`795` teoremas públicos / `975` no total, `0 sorry`, `0 axiom`), **15 modelos de concorrência TLA+** (`30` configurações), catracas estáticas de segurança em `<1s`, Sim-Lab de Gêmeo Digital de `$0` integrado (`cns sim-lab`) e testes de escala com 20–50 agentes com zero reivindicações perdidas ou corrupção de estado. | [docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [Manual de Verificação Formal](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **Servidor MCP e ACP Nativo** | Servidor MCP `stdio` e HTTP local sem dependências expondo **`90` ferramentas em `7` perfis de menor privilégio** (padrão compacto de `20` ferramentas mais perfil `cloud_worker` de `14`), `16` presets de IDE/cliente, receitas para frameworks de agentes e `cns acp serve` nativo. | [Manual MCP Chief of Staff](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [Perfis MCP](../../docs/CLI_REFERENCE.md#least-privilege-mcp-profiles--tool-tiers) |
| **Plugins Oficiais de IDE e Upgrades Seguros** | Instalação sem conflitos em **10 ecossistemas de IDE** com comandos slash nativos `/cns*`, skills sob demanda (`0` inflação de contexto sempre ativo) e `--upgrade` não destrutivo em `<5s`. | [docs/INSTALLATION.md](../../docs/INSTALLATION.md) · [Manual de Plugins de IDE](../../docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **Recall Local GraphRAG e Busca Rápida** | SQLite FTS5 local `0o600` + recall em grafo de 2 saltos (`cns recall`) e busca instantânea de cartões (`cns find`) com particionamento estrito de privacidade entre workspaces públicos e privados. | [Manual da Fábrica de Conhecimento](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Manual de Recall](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **Módulos Componíveis, Blueprints e Backends** | Núcleo sem dependências (`PyYAML` + stdlib Python), backends plugáveis de armazenamento Git/SQLite/plugin, `8` módulos de domínio opcionais (Autopilot, Theory, Lean 4, Experiments, Releases, CRM/Ops, GitHub, Trackers), blueprints YAML reutilizáveis e **52 Manuais Operacionais**. | [Mapa da Plataforma](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [52 Manuais](../../docs/handbooks/README.md) |

---

## Novidades na `v2.10.1`

- **Rotação prioritária do quadro sem perdas, roteamento por canal de épico e reforço de escala (`v2.10.1`):** Protege mensagens críticas, diretivas, escalonamentos, do proprietário e `needs_human` não confirmadas contra rotação de ruído e descartes na sincronização remota, direciona postagens multiagente/offline com `--to-epic` para `epic:<EPIC_ID>` em vez de `@all`, adiciona varreduras de cursor de diretivas `O(M+S)` e observadores do quadro controlados por `stat`, remove conflitos ambientais resolvidos com TTL de arquivamento configurável de 24 h, migra `/api/board/archive` com filtro privado para paginação por streaming reverso, remove o teto de `6,143` portas de worktree com `--allocate-ports` opcional (preservando portas de corrida) e substitui regexes gigantes de IDs privados por correspondência `frozenset` em `O(tokens)` — com zero sobrecarga em repositórios Git simples e pequenos ([`CHANGELOG.md#2101--2026-12-26`](../../CHANGELOG.md#2101--2026-12-26)).

- **Protocolo SwarmCNS™ Hub, CLI `cns hub`, Atestações OIDC e 6 Novas Provas Formais (`v2.10.0`):** Conecte qualquer repositório público ao **[hub.swarmcns.ai](https://hub.swarmcns.ai)** via `cns/hub.yaml` opt-in, a CLI `cns hub` com proteção SSRF, o relator Apache-2.0 OIDC + Sigstore (`actions/cns-hub-report/`), 6 novas provas Lean 4 (`#90`–`#95` → `95` módulos / `795` públicos / `975` teoremas), `CnsHubCredLedger.tla` (`#15`), auditoria Lean 4 contra metaprogramação (`modules/lean/lean_audit.py`), instalação por tag exata (`scripts/install.py --ref` / `--released`), links **Hub ↗**, **About ↗** e **♥ Support ↗** em 14 idiomas no Painel e o Manual `#51` ([Manual do SwarmCNS Hub](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md) · [`CHANGELOG.md#2100--2026-12-26`](../../CHANGELOG.md#2100--2026-12-26)).

- **Reconciliação `DOC-12` sem falsos positivos e dicas `--moved-to` válidas (`v2.9.1`):** Elimina falsos positivos do `DOC-12` causados por tags genéricas do repositório, termos comuns de QA/migração e citações explicitamente adiadas, garantindo `--moved-to <EPIC_ID>/<CARD_ID>` válido em cada sugestão ([`CHANGELOG.md#291--2026-12-26`](../../CHANGELOG.md#291--2026-12-26)).

- **Modo Corrida de Worktrees, Auditoria de Merge e Pacote Herdr (`v2.9.0`):** Coloque múltiplos worktrees candidatos isolados para correr a partir de um commit de bifurcação imutável com faixas de portas localhost disjuntas, modo verificador somente leitura, snapshots automáticos `refs/cns-backups/*`, ranking por recibos SHA-256 e merge atômico CAS — além de `cns merge-audit` offline, plugin leve `Apache-2.0` para Herdr e exportação `herdr-dagr` filtrada por privacidade ([Manual de Corridas de Worktree e Herdr](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)).
- **Painel Progressivo Sub-500ms, UI de Corridas e Canvas Hebbiano Refinado:** O `cns ui` ao vivo entrega um App Shell leve com cache imutável de ativos, carregamento inicial compacto da Visão Geral, hidratação em segundo plano com esqueletos por aba, atribuição FinOps acelerada, seção **Corridas de worktree e portas** em 14 idiomas, cores `light-dark()` resolvidas em Sistema/Escuro/Claro, controles macro e **Legenda** recolhível ([Tour do Painel](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)).

- **Grafo de Memória Hebbiana em Canvas HiDPI e `DOC-05` silencioso (`v2.8.1`):** **Grafos → Memória Hebbiana** agora usa um Canvas 2D HiDPI fluido com lentes distintas, limite de arestas, 5 filtros de relação, Visão Macro de Épicos, 3 painéis de análise e avisos `INFO` discretos para épicos históricos concluídos ([Tour do Painel](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#281--2026-12-25`](../../CHANGELOG.md#281--2026-12-25)).

- **Thin-Repo padrão, sincronização `refs/cns/*` e `cns join` zero-diff (`v2.8.0`):** `cns init` grava apenas quatro arquivos declarativos Apache-2.0 / do usuário (`<80` linhas, zero Python embutido; `--vendor` segue opcional), ativa sincronização entre máquinas com fallback somente leitura em forks e traz `cns join` e `cns board tail` ([Manual Thin-Repo e Swarm Join](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](../../CHANGELOG.md#280--2026-12-25)).

### Releases Recentes

- **Preenchimento histórico hebbiano automático único e `cns recall --backfill-hebbian` (`v2.7.6`):** Repositórios existentes semeiam automaticamente as trilhas de citações estruturais de épicos concluídos com data real de conclusão e isolamento estrito `PRIV-06`/multi-scope, além da criação de épico no Início Rápido e inferência de `--stage` no `cns new` ([Manual de Recall](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#276--2026-12-25`](../../CHANGELOG.md#276--2026-12-25)).

- **Reforço direto de citações hebbianas em `cns release --status done` e `cns claim --recall` opcional (`v2.7.5`):** Concluir um cartão reforça diretamente suas citações estruturais verificadas sem exigir uma consulta `cns recall` nos últimos 15 minutos (excluindo ruído de `owns_paths` com isolamento `PRIV-06` e limites anti-câmara de eco), além de memória relacionada opcional via `cns claim --recall` (`recall.on_claim: true` ou MCP `cns_claim(recall=True)`) ([Manual de Recall](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#275--2026-12-25`](../../CHANGELOG.md#275--2026-12-25)).

- **Grafo Interativo de Memória Hebbiana no Painel (`v2.7.4`):** Explore sua rede de memória GraphRAG local em **Graphs → Memória Hebbiana** com calor de reforço hebbiano ao vivo (`1.0× Frio` → `2.0× Mielinizado`, meia-vida de 90 dias), espessura pelo peso efetivo, lentes **Semântico + Quentes**, **Trilhas quentes** e **Completo + Código compartilhado**, destaque de consultas sem mutação, anéis de proveniência e suporte RTL em 14 idiomas ([Tour do Painel](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#274--2026-12-25`](../../CHANGELOG.md#274--2026-12-25)).

- **Auditoria `DOC-24` escopada, aviso de cadeia de suprimentos e estabilidade de CI (`v2.7.3`):** O `cns doctor` restringiu verificações MCP globais (`DOC-24`) a entradas SwarmCNS e tokens `cns_mcp_*`, a documentação alerta contra rankings de skills de terceiros e oscilações de CI foram corrigidas ([`CHANGELOG.md#273--2026-12-22`](../../CHANGELOG.md#273--2026-12-22)).

- **Limpeza automática de sentinelas, Memória com `Abrir cartão`, proteções Kanban e Next Batch (`v2.7.2`):** Limpeza automática de sentinelas concluídos, ações em `<10ms`, busca de **Memória** com botões **Abrir cartão / spec / decisão**, fila expansível **Next Batch** de 5 grupos, proteções Kanban e ajuda de preços FinOps nos 14 idiomas ([`CHANGELOG.md#272--2026-12-21`](../../CHANGELOG.md#272--2026-12-21)).

- **Migração legada segura, plugins em leitura dupla e equivalência funcional (`v2.7.1`):** Resolução compartilhada `_cns/`/`_eos/`, proteção de pastas históricas no `cns migrate`, pré-verificação `DOC-20` e checagem obrigatória de equivalência ([`CHANGELOG.md#271--2026-12-21`](../../CHANGELOG.md#271--2026-12-21)).

- **Agentes em Nuvem e Remotos em 7 Plataformas (`v2.7.0`):** Adaptadores prontos (`cns cloud init`) para Antigravity Remote, Claude Code Cloud, Codex Cloud, Cursor Cloud, GitHub Copilot Coding Agent, Devin e OpenHands, com perfil MCP `cloud_worker` (`14` ferramentas, `88` no total), auditoria `DOC-24`, PRs sem conflitos e simulação `$0` ([Manual de Workers na Nuvem e Sandboxes](../../docs/handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [`CHANGELOG.md#270--2026-12-21`](../../CHANGELOG.md#270--2026-12-21)).

- **Modo de Cobrança por Assinatura no FinOps e Polimento de Verificação (`v2.6.3`):** Alterne entre `api` e `subscription` (`API-equiv est.`), exclua caminhos autorreferenciais em recibos e atualize instantaneamente as configurações do repositório pai ([`CHANGELOG.md#263--2026-12-20`](../../CHANGELOG.md#263--2026-12-20)).

- **Cache de Inicialização a Quente, FinOps Preciso e Guia MCP (`v2.6.2`):** Adicionou indexação de snapshot em passagem única, cache privado em disco `0o600`, cache `ETag`/`304` em visualizações secundárias, autocorreção de denominadores de cache de prompt, isolamento de transcrições de repositórios irmãos, filtro `--since-days`, detalhamento de gastos não atribuídos e contagens atualizadas em [`docs/AGENT_PERMISSIONS.md`](../../docs/AGENT_PERMISSIONS.md) ([`CHANGELOG.md#262--2026-12-20`](../../CHANGELOG.md#262--2026-12-20)).
- **Verificações de Segurança no Doctor e Cache de Configurações (`v2.6.1`):** Adicionou verificações somente leitura no `cns doctor` para branches Git locais não mescladas (`DOC-22`) e caminhos `~/` não expandidos em configurações MCP de IDEs (`DOC-23`), cache isolado por visualizador nas Configurações do Dashboard, templates do Sim-Lab atualizados e verificação estática de higiene nas páginas de entrada ([`CHANGELOG.md#261--2026-12-20`](../../CHANGELOG.md#261--2026-12-20)).

- **Backends de Armazenamento Plugáveis, Isolamento Multi-Silo e Atualidade de Fontes (`v2.6.0`):** Mantenha Git simples sem configuração por padrão ou monte repositórios Git companheiros, bancos SQLite locais e plugins personalizados em todos os fluxos — com visibilidade isolada, fragmentos de busca separados, verificação de atualidade `cns resolve`, Sim-Lab de 4 silos de `$0` integrado, descoberta automática de workspaces MCP e ganhos de velocidade de 3,5×–8× em caminhos críticos ([Guia de Substrato de Armazenamento](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md) · [`CHANGELOG.md#260--2026-12-19`](../../CHANGELOG.md#260--2026-12-19)).
- **Endurecimento de Privacidade, Confiança e Auditoria (`v2.5.2`):** Verificações fail-closed de privacidade em todos os links de cartões, hooks Git reais em nível de blob, remoção segura de chaves secretas `age` e resolução confiável de `ssh-keygen` ([`CHANGELOG.md#252--2026-12-18`](../../CHANGELOG.md#252--2026-12-18)).
- **Hooks do OpenCode, Analytics de Cache de Prompt e Serviço de Dashboard em Segundo Plano (`v2.5.1`):** Plugin nativo de ciclo de vida para OpenCode, taxas de acerto de cache de prompt em FinOps, auto-importação opcional de custos de IDE e serviço local sempre ativo opcional para o Dashboard ([`CHANGELOG.md#251--2026-12-17`](../../CHANGELOG.md#251--2026-12-17)).
- **Radar Opcional de Deriva Upstream (`v2.5.0`):** Monitoramento com baixo ruído para mudanças disruptivas em CLIs, protocolos e SDKs com manutenção gradual via Draft PRs e verificações semanais de canário com SDK ao vivo ([`CHANGELOG.md#250--2026-12-16`](../../CHANGELOG.md#250--2026-12-16) · [Manual do Radar de Deriva Upstream](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **Portão de Coerência Preflight, Onboarding Leve e Receitas de Frameworks (`v2.4.0`–`v2.4.1`):** Checagens rápidas de preflight entre projetos (`cns preflight`), configuração padrão leve, avisos de sobreposição, carimbos de atualidade de fontes, QA local em Devcontainer e receitas para LangGraph, CrewAI, Google ADK e OpenAI Agents SDK ([`CHANGELOG.md#240--2026-12-16`](../../CHANGELOG.md#240--2026-12-16)).
- **Cadeias de Enxame, Follow-Ons Duráveis e GraphRAG Auto-Reforçado (`v2.3.0`–`v2.3.3`):** Cadeias multi-stream em segundo plano (`cns chain`), rastreamento de follow-ons sem perdas (`cns followon`), lotes unificados de triagem (`cns next`), notas de trabalho rascunho vs. revisadas e recall GraphRAG confirmado por utilidade ([`CHANGELOG.md#230--2026-12-14`](../../CHANGELOG.md#230--2026-12-14)).
- **Descoberta Ambiente Multi-Chat, Ponte OpenAPI e Auto-Manutenção de `$0` (`v2.2.0`–`v2.2.4`):** Negociação automática de sobreposições entre chats (`cns ambient`), roteamento de ferramentas OpenAPI em dry-run por padrão (`cns openapi`), limpeza automatizada segura (`cns housekeep`) e leases remotos no Git ([`CHANGELOG.md#223--2026-12-14`](../../CHANGELOG.md#223--2026-12-14)).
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
- **Componentes Edge em `Apache-2.0`:** Actions de CI que tocam o repositório (`actions/cns-proof-check/`), plugins de IDE (`plugins/`), skills e templates de CI (`examples/ci/`) são licenciados sob **`Apache-2.0`**. *(Releases históricas `<= v1.10.x` permanecem `AGPL-3.0-only`; licenças comerciais OEM/hospedadas estão disponíveis em **[support@swarmcns.ai](mailto:support@swarmcns.ai)**.)*
- **Limites Operacionais:** O SwarmCNS é um plano de controle local nativo em Git — escritas individuais de arquivo são atômicas contra falhas, checkpoints multiarquivo são atualizações coordenadas de escritor único, e o Dashboard local vincula-se estritamente ao loopback (`127.0.0.1` / `localhost` / `::1`) e roda somente leitura a menos que `--writable` seja passado ([Arquitetura](../../docs/ARCHITECTURE.md) · [Modelo de Segurança](../../SECURITY.md)).

### Como o SwarmCNS Foi Construído e Proveniência Multiagente

O SwarmCNS nasceu ao escrever cerca de **15 milhões de linhas de código agêntico** entre Cursor, Claude Code, Codex e Antigravity — e então usar o próprio SwarmCNS para coordenar Metaswarms multi-IDE na sua própria base de código. Criado e mantido por **Nova Spivack**, o SwarmCNS foi desenvolvido colaborativamente entre:

1. **Antigravity** — Construtor principal e orquestrador de Metaswarms multiagente da `v0.1` até a `v2.10.1`, conduzindo a CLI central nativa em Git, o servidor MCP, o Dashboard local, módulos opcionais e a suíte de verificação formal.
2. **Claude Code** — Codesenvolvimento multi-IDE, contribuições para o módulo opcional de Teoria e Raciocínio e testes entre múltiplas sessões.
3. **Codex** — Testes de coordenação multi-IDE, refinamento da CLI e revisões de código.
4. **Grok Build (antigo Cursor)** — Testes de coordenação multi-IDE, integração de workspace e iteração de UI.

### Contribuição, Segurança e Comunidade

- **Contribua e Reporte Problemas de Segurança:** Pull requests são bem-vindos sob **[CONTRIBUTING.md](../../CONTRIBUTING.md)** e **[CLA.md](../../CLA.md)**; reporte vulnerabilidades de segurança ou pedidos de suporte privado para **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](../../SECURITY.md)).
- **Apoie o SwarmCNS™:** O SwarmCNS e o SwarmCNS Hub são infraestrutura aberta e gratuita. Apoie o desenvolvimento e a hospedagem via **[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** ou uma gorjeta em **USDT (Ethereum / ERC-20)** para `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([QR e detalhes](https://hub.swarmcns.ai/about#support)).
- **Dê Star, Cadastre-se e Discuta:** **[Star neste repositório](https://github.com/swarmcns/swarmcns)** · **[Cadastre-se em updates.swarmcns.ai](https://updates.swarmcns.ai)** · **[Participe das GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions)**.
