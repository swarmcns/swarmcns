<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: 372a0792e2cd8ba75daa47a36fb9a7ff40a816caf4099cb46acd82b850b5714f -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — O sistema nervoso central para agentes de código com IA](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): Plano de controle nativo em Git para agentes de código com IA

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)

**O SwarmCNS™ impede que agentes de código com IA percam o contexto ao reiniciar o chat ou sobrescrevam o trabalho uns dos outros — de um desenvolvedor no notebook a milhares de agentes ativos 24/7 em uma empresa.** Suas ferramentas de IA escrevem o código; o SwarmCNS as coordena em arquivos Git simples com memória compartilhada, bloqueios de arquivo, provas verificadas de teste e controles sob responsabilidade humana — sem servidor na nuvem, sem banco de dados e gratuito para uso pessoal e comercial.

```sh
pip install swarmcns
cns init --repo .
cns ui
```

[Início rápido](../../QUICKSTART.md) · [**Diretório de recursos**](../../docs/CAPABILITIES.md) · [Tour pelo painel](../../docs/DASHBOARD_TOUR.md) · [Comparação](../../docs/COMPARISON_MATRIX.md) · [Segurança](../../SECURITY.md) · [Todos os 62 guias](../../docs/handbooks/README.md)

*Idiomas: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](./README.zh-CN.md) · 🇯🇵 [日本語](./README.ja.md) · 🇰🇷 [한국어](./README.ko.md) · 🇪🇸 [Español](./README.es.md) · 🇧🇷 **Português** · 🇩🇪 [Deutsch](./README.de.md) · 🇫🇷 [Français](./README.fr.md)* *(A interface do painel suporta **14 idiomas**, incluindo árabe e hebraico RTL · Agentes de IA: leia [`llms.txt`](../../llms.txt))*

---

![Visão geral do painel local ao vivo do SwarmCNS](../../docs/images/dashboard-overview.png)
*Painel local sem CDN (`cns ui`) para acompanhar o trabalho ativo, resumos instantâneos de contexto, mapas de dependências e aprovações do responsável — veja o [Tour pelo painel](../../docs/DASHBOARD_TOUR.md).*

---

## Por que times e empresas adotam o SwarmCNS

Adote o SwarmCNS sem trocar de fornecedor de IA, subir um banco de dados SaaS ou prender sua engenharia a uma única plataforma. Comece com um desenvolvedor em 60 segundos e escale para um plano de controle corporativo usando os mesmos arquivos Git simples.

| Modo de operação | Configuração | Para quem é | Como funciona |
| :--- | :--- | :--- | :--- |
| **1. Local individual** | 1 IDE em 1 notebook | Desenvolvedores individuais | Salva decisões, tarefas ativas e resumos instantâneos no Git para que reinícios de chat nunca apaguem o contexto ([Início rápido](../../QUICKSTART.md)). |
| **2. Vários IDEs em um dispositivo** | IDEs e chats paralelos em 1 repo | Desenvolvedores avançados e líderes técnicos | Compartilha memória e bloqueios atômicos de arquivo entre Claude Code, Codex, Cursor e Antigravity para que sessões paralelas não colidam ([Metaswarm local](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md)). |
| **3. Vários dispositivos e times distribuídos** | Colegas e notebooks via Git | Squads de engenharia e times OSS | Sincroniza o estado compartilhado por refs ocultas do Git sem servidor central, com fallback seguro somente leitura para forks e checagens verificadas de PR ([Administração multiusuário](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)). |
| **4. Remoto 24/7 e nuvem corporativa** | CI, Kubernetes e alvos personalizados | Organizações reguladas e times de plataforma | Executa agentes sempre ativos em Kubernetes de namespace único ou em qualquer nuvem interna via DeployTarget SPI plugável ([DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [Guia Kubernetes](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)). |

- **Escala de 1 a mais de 10.000 agentes sem custo de complexidade:** Markdown simples no Git por padrão; pools indexados, merge trains e espelhos federados multipod apenas quando sua frota crescer.
- **Sem aprisionamento a fornecedor:** Conecte-se por 97 ferramentas MCP em 8 perfis de privilégio mínimo, ACP nativo e A2A em loopback com 19 skills sob demanda para IDE e Plugin SPI 1.5.
- **Segurança verificada formalmente, não apenas em prompts:** Regras centrais de bloqueio, privacidade e failover são respaldadas por **132 módulos de prova em Lean 4** (`1,131` teoremas públicos / `1,335` no total, `0 sorry`), **30 modelos TLA+** (`65` configurações) e um **botão de parada global em `<= 5s`** ([Verificação](../../docs/VERIFICATION.md)).
- **Controle humano total e gratuito para uso corporativo interno:** Fair Source (`FSL-1.1-Apache-2.0`, converte-se automaticamente para `Apache-2.0` após 2 anos; plugins de borda e CI Actions são `Apache-2.0`), zero chamadas externas para nuvem por padrão e aprovações controladas por humanos ([Licenciamento](../../docs/LICENSING.md)).

*Funciona com: Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Goose · Amp · VS Code / Copilot · Hermes · LangGraph · CrewAI · Google ADK · PydanticAI · e qualquer cliente MCP, ACP ou A2A.*

---

## Início rápido (60 segundos)

Requer **Git** e **Python 3.10+** (`PyYAML`). Instale uma vez, inicialize um Thin Repo leve (quatro arquivos declarativos, zero Python embutido) e abra o painel local em loopback:

```sh
pip install swarmcns
cns init --repo .
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "Core App"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Implement auth"
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/auth.py
cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q
cns release S1-01 --agent agent-1 --status done --note "Tests green" --epic specs/EPIC_001_APP
cns ui
```

Depois de conectar, diga a qualquer agente de IA *"card this in your CNS"* ou execute `/recap` para recarregar o contexto em menos de 15 segundos — ou cole o [prompt de início](../../instructions/GET_STARTED_PROMPT.md) (ou teste em uma cópia com o [prompt de simulação](../../instructions/DRY_RUN_PROMPT.md)). Para instalações offline com arquivos locais, plugins de IDE e atualizações seguras, consulte o [Guia de instalação](../../docs/INSTALLATION.md).

<details>
<summary><b>Teste descartável de 60 segundos (zero risco — apague sem deixar rastro)</b></summary>

Experimente captura, `/recap` instantâneo e resumos de decisão com sinalização de risco em uma pasta temporária ([prompt completo para agentes](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)), ou explore o **Demo Project** sintético incluído com `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766`.

```sh
mkdir -p /tmp/cns-60s-trial && cd /tmp/cns-60s-trial && git init -b main
echo "# Disposable Trial" > README.md && git add README.md && git commit -m "init"
cns init --repo .
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "API Auth Refresh"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Switch tokens to RS256"
cns followon add --kind decision --title "Rotate prod .env signing keys" --severity P0
cns recap --epic specs/EPIC_001_APP
cns attention
cns find-session "RS256"
cd ~ && rm -rf /tmp/cns-60s-trial
```

</details>

---

## Painel ao vivo e tour visual

O painel local sem CDN e em 14 idiomas faz bind estritamente em loopback (`127.0.0.1`) e roda em modo somente leitura a menos que `--writable` seja informado. Explore Kanban, Board & Swarms, Atenção do responsável, FinOps, Orquestração e Modo claro no [Tour pelo painel](../../docs/DASHBOARD_TOUR.md).

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-recap-drawer.png" alt="Painel retrátil de resumo humano instantâneo">
      <br><b>Resumo humano instantâneo</b> — Recarregue todo o contexto em menos de 15 segundos com metas, decisões-chave, dúvidas abertas e próximos passos.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-dag.png" alt="Mapa de dependências e caminho crítico">
      <br><b>Mapa de dependências e caminho crítico</b> — Grafo de trabalho com zoom, foco no épico ativo, destaque do caminho crítico e minimapa ao vivo.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge-graph.png" alt="Grafo de conhecimento multiescala">
      <br><b>Grafo de conhecimento (Macro / Meso / Micro)</b> — Zoom multiescala conectando especificações, decisões, cartões e evidências de verificação.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="Grafo de memória e recuperação local">
      <br><b>Grafo de memória e recuperação local</b> — Visão ao vivo do conhecimento conectado do projeto, filtros de relação e insights operacionais.
    </td>
  </tr>
</table>

<details>
<summary><b>Mais visualizações: lentes de missão, assistente de configuração, planejador de escala e ponte A2A</b></summary>

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="Lentes de missão e fronteira de provas">
      <br><b>Lentes de missão e fronteira de provas</b> — Acompanhe árvores de prova em Lean 4, evolução de experimentos e marcas de verificação.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="Assistente de propósito do repositório">
      <br><b>Assistente de propósito do repositório</b> — Ajuste módulos de código, Lean 4, pesquisa e operações em um clique.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="Planejador de escala e pods em hiperescala">
      <br><b>Planejador de escala e pods</b> — Dimensione topologias Tier 0/1/2 e particione épicos com controles limpos de drenagem e colapso.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="Ponte A2A e modelos multilaboratório">
      <br><b>Ponte A2A e modelos multilaboratório</b> — Ponte local entre agentes e predefinições de modelos entre laboratórios com guardrails de escopo.
    </td>
  </tr>
</table>

</details>

---

## O que deixa de quebrar

- **Reinícios de contexto param de apagar o progresso:** Decisões, tarefas ativas e recuperação de grafo local ficam no Git, então cada nova sessão recarrega o contexto completo em segundos em vez de recomeçar do zero.
- **Edições paralelas param de colidir:** Bloqueios atômicos de cartão, posse declarada de arquivos e worktrees Git vinculados evitam que IDEs e agentes simultâneos sobrescrevam uns aos outros.
- **Falsos "pronto" não passam na revisão:** Trabalhos concluídos trazem recibos SHA-256 de testes ligados aos arquivos sob posse, com opção de revisões cegas e entre modelos ([Manual de provas de PR](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md)).
- **Loops descontrolados param de queimar orçamento:** Watchdogs de travamento, disjuntores de retry, limites rígidos em USD e um botão de parada global em `<= 5s` interrompem gastos desperdiçados antes que se espalhem.
- **O aprisionamento a fornecedores desaparece:** Arquivos Git simples, SPIs abertos e [fluxos de trabalho, times, personas e painéis de revisão](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) opcionais continuam portáveis entre qualquer provedor de IA e IDE.

---

## Escala, segurança formal e SwarmCNS Hub

O SwarmCNS mantém Markdown simples no Git por padrão para que repositórios pequenos não paguem sobrecarga, liberando armazenamento indexado e federação multipod apenas conforme sua frota cresce ([Manual de enxames em hiperescala](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)).

| Camada | Modo | Tamanho da frota | Arquitetura |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *(padrão)* | `1–20` agentes | Markdown simples, zero imports de SQLite, zero daemons, bloqueios atômicos e quadros que preservam prioridades. |
| **Tier 1** | `git_indexed` *(opcional)* | `20–1,000` agentes | Cartões fragmentados, bancos WAL em pool, leases rápidos com trie, memória em quadro compartilhado e merge trains especulativos. |
| **Tier 2** | `federated_refs` *(multipod)* | `1,000–10,000+` agentes | Espelhos Git bare multipod, SPIs plugáveis de lease/quadro/sync, merge trains em camadas e mapas de calor da frota. |

As invariantes centrais de segurança e roteamento são verificadas por **132 módulos de prova em Lean 4** (`1,131` teoremas públicos / `1,335` no total, `0 sorry`, exportados ao vivo do Python), **30 modelos de concorrência TLA+** (`65` configurações), **35 cenários Sim-Lab de `$0`**, **3,947 chaves de interface × 14 idiomas**, **62 manuais operacionais** e **129 FAQs** ([Verificação e provas](../../docs/VERIFICATION.md)). *Nota: o CI automatizado garante a paridade Python-Lean, ratchets estáticos de segurança e simulações a cada mudança; a compilação completa do Lean via `lake` exige um toolchain Lean 4.*

Participe de enxames colaborativos públicos e Swarm Duels verificados via OIDC/Sigstore no **[SwarmCNS Hub](https://hub.swarmcns.ai)** ([Manual do Hub](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)). Navegue por todos os módulos, alvos de deploy e os 62 guias no **[Diretório de recursos](../../docs/CAPABILITIES.md)**.

---

## CLI essencial (6 comandos do dia a dia)

| Comando | Finalidade |
| :--- | :--- |
| `cns join` | Entrada com consentimento e zero diff em um repositório clonado, com sync automático de refs ocultas do Git |
| `cns ready --epic specs/EPIC_001_APP` | Listar cartões de trabalho cujas dependências foram atendidas |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | Bloquear atomicamente um cartão e declarar os arquivos sob posse |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | Registrar um recibo de verificação SHA-256 a partir de testes reais |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | Liberar o bloqueio e marcar o trabalho como concluído |
| `cns recap` | Exibir um resumo humano conciso em 5 seções em menos de 15 segundos |

Veja todos os subcomandos, operações do quadro Metaswarm, checagens de sandbox e flags do servidor MCP na [Referência da CLI](../../docs/CLI_REFERENCE.md).

---

## Novidades na `v2.20.0`

- **Kubernetes portável e `DeployTarget` SPI plugável (`v2.20.0`):** Implante `cns-mcp` e serviços complementares em um único namespace via Helm/OCI com portões de segurança fail-closed, ou conecte qualquer nuvem ou ambiente local pela `DeployTarget` SPI sem dependências ([DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).
- **`/recap` humano, resumos de decisão anti-YOLO e painel UX v2:** Recupere o contexto completo em menos de 15 segundos com `/recap` de 5 seções, 8 sinalizadores de risco de raio de impacto, busca entre sessões em `<50ms` (`cns find-session`), barra de foco persistente, visão geral SWR em `<200ms`, autodescoberta de portfólio e 12 novas capturas do painel ([Tour pelo painel](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).
- **Decisions SPI v1.5 calibrado, segurança multi-IDE e desempenho em hiperescala (5,5M arquivos):** `DecisionsEngine` fechado e neutro ao domínio, autoconfiança e autodiagnóstico multi-IDE reforçados, índice de árvore SQLite/FTS5 podado (`tools/list` `<300ms`) e o novo [Diretório de recursos](../../docs/CAPABILITIES.md) ([`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).

Leia o histórico completo de versões em [CHANGELOG.md](../../CHANGELOG.md) ou assine em [updates.swarmcns.ai](https://updates.swarmcns.ai).

---

## Licença Fair Source, como foi construído e comunidade

### Licenciamento corporativo e Fair Source

- **Gratuito para uso pessoal, acadêmico, de pesquisa e corporativo interno:** O núcleo é licenciado sob **`FSL-1.1-Apache-2.0`** (`Copyright (c) 2026 Nova Spivack`) e converte-se automaticamente para **`Apache-2.0`** após 2 anos ([LICENSE](../../LICENSE) · [Guia de licenciamento](../../docs/LICENSING.md)).
- **Componentes de borda sob `Apache-2.0`:** CI Actions, plugins de IDE, skills e templates de workflow são licenciados de forma permissiva sob **`Apache-2.0`**. Versões históricas `<= v1.10.x` permanecem em `AGPL-3.0-only`.
- **Suporte de plataformas e contato comercial:** Nativo no macOS e Linux (Windows suportado para CLI e serviços do Agendador de Tarefas). Para licenciamento comercial OEM/hospedado ou relatos privados de segurança, escreva para **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](../../SECURITY.md)).

### Como o SwarmCNS foi construído e procedência multiagente

Criado e mantido por **Nova Spivack**, o SwarmCNS nasceu ao coordenar cerca de 15 milhões de linhas de código gerado por agentes — e hoje coordena Metaswarms multi-IDE no próprio repositório:

1. **Antigravity** — Construtor principal e orquestrador Metaswarm multiagente da `v0.1` até a `v2.20.0`.
2. **Claude Code** — Codesenvolvimento multi-IDE, contribuições ao módulo opcional Theory e testes em múltiplas sessões.
3. **Codex** — Testes de coordenação multi-IDE, refinamento da CLI e revisões de código.
4. **Grok Build (formerly Cursor)** — Testes de coordenação multi-IDE, integração de workspace e iteração de interface.

### Comunidade e patrocinadores

[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)

- **Participe e siga:** [Estrela no GitHub](https://github.com/swarmcns/swarmcns) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions) · [Atom de anúncios](https://updates.swarmcns.ai/feed.atom) · [Atom de releases](https://github.com/swarmcns/swarmcns/releases.atom) · [Contribuir](../../CONTRIBUTING.md) · [CLA](../../CLA.md)
- **Apoio opcional ao projeto:** [GitHub Sponsors](https://github.com/sponsors/swarmcns) · Gorjeta opcional em USDT (ERC-20): `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([detalhes](https://hub.swarmcns.ai/about#support))

*Agentes de código com IA: leia [`llms.txt`](../../llms.txt) para um mapa completo da plataforma em uma única leitura.*
