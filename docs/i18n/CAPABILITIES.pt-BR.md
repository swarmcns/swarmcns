<!-- cns-i18n-source: CAPABILITIES.md -->
<!-- cns-i18n-source-sha256: 6c1062f95e47d616ac972594d8a76a09776e3494af8ac05f5a78bbfe5e44330b -->
# Diretório de Capacidades do SwarmCNS™

> **🌐 Idiomas de entrada (8):** 🇺🇸 [English](../CAPABILITIES.md) · 🇨🇳 [简体中文](./CAPABILITIES.zh-CN.md) · 🇯🇵 [日本語](./CAPABILITIES.ja.md) · 🇰🇷 [한국어](./CAPABILITIES.ko.md) · 🇪🇸 [Español](./CAPABILITIES.es.md) · 🇧🇷 **Português** · 🇩🇪 [Deutsch](./CAPABILITIES.de.md) · 🇫🇷 [Français](./CAPABILITIES.fr.md)
>
> *Estas 8 páginas formam o diretório multilíngue de capacidades; a interface interativa do **Dashboard SwarmCNS** oferece suporte a **14 idiomas** (incluindo árabe e hebraico RTL) em **Configurações → Idioma**.*

O SwarmCNS™ mantém uma base padrão leve: arquivos Git simples, bloqueios atômicos de tarefas e zero servidores em nuvem ou daemons. Todos os fluxos avançados, níveis de escala e módulos de domínio especializados abaixo são estritamente opcionais, permitindo que as equipes ativem apenas a profundidade de que precisam.

Comece pelo [README](../../README.md) ou pelo [Início Rápido](../../QUICKSTART.md), consulte os termos principais no [Vocabulário](../VOCABULARY.md) ou navegue pelas respostas mais comuns no [FAQ (129 P&R)](../FAQ.md).

## Sumário

1. [Roteador Rápido de Modos de Operação](#roteador-rápido-de-modos-de-operação)
2. [Domínio 1 — Primeiros Passos e Contexto Diário](#domínio-1--primeiros-passos-e-contexto-diário)
3. [Domínio 2 — Enxames Multiagente, Worktrees e Sincronização de Equipe](#domínio-2--enxames-multiagente-worktrees-e-sincronização-de-equipe)
4. [Domínio 3 — Memória Compartilhada, Conhecimento e Descoberta](#domínio-3--memória-compartilhada-conhecimento-e-descoberta)
5. [Domínio 4 — Orquestração, Autonomia e Governança](#domínio-4--orquestração-autonomia-e-governança)
6. [Domínio 5 — Verificação, Confiança, Segurança e Privacidade](#domínio-5--verificação-confiança-segurança-e-privacidade)
7. [Domínio 6 — Visibilidade, FinOps e Supervisão Humana](#domínio-6--visibilidade-finops-e-supervisão-humana)
8. [Domínio 7 — Escala, Armazenamento, Implantação e Extensibilidade](#domínio-7--escala-armazenamento-implantação-e-extensibilidade)
9. [Domínio 8 — Integrações, Ecossistema e Operações](#domínio-8--integrações-ecossistema-e-operações)
10. [Domínio 9 — Pesquisa Científica, AutoResearch e Enxames Lean 4](#domínio-9--pesquisa-científica-autoresearch-e-enxames-lean-4)
11. [Referência Principal e Governança](#referência-principal-e-governança)

---

## Roteador Rápido de Modos de Operação

| Modo de operação | Configuração típica | Para quem é | Comece aqui |
| :--- | :--- | :--- | :--- |
| **1. Solo Local** | 1 IDE em 1 notebook | Desenvolvedores individuais | [Domínio 1](#domínio-1--primeiros-passos-e-contexto-diário) · [Domínio 3](#domínio-3--memória-compartilhada-conhecimento-e-descoberta) · [Domínio 6](#domínio-6--visibilidade-finops-e-supervisão-humana) |
| **2. Multi-IDE em Um Dispositivo** | Chats e IDEs paralelos em 1 repo | Desenvolvedores avançados e líderes técnicos | [Domínio 2](#domínio-2--enxames-multiagente-worktrees-e-sincronização-de-equipe) · [Domínio 4](#domínio-4--orquestração-autonomia-e-governança) · [Domínio 5](#domínio-5--verificação-confiança-segurança-e-privacidade) |
| **3. Multidispositivo e Equipes Distribuídas** | Colegas e notebooks via Git | Squads de engenharia e equipes OSS | [Domínio 2](#domínio-2--enxames-multiagente-worktrees-e-sincronização-de-equipe) · [Domínio 5](#domínio-5--verificação-confiança-segurança-e-privacidade) · [Domínio 8](#domínio-8--integrações-ecossistema-e-operações) |
| **4. Remoto 24/7 e Nuvem Empresarial** | CI, Kubernetes e alvos personalizados | Organizações reguladas e times de plataforma | [Domínio 7](#domínio-7--escala-armazenamento-implantação-e-extensibilidade) · [Domínio 8](#domínio-8--integrações-ecossistema-e-operações) · [Domínio 9](#domínio-9--pesquisa-científica-autoresearch-e-enxames-lean-4) |

> **Resumo Corporativo e de Compras**
>
> - **Local-first por padrão:** zero chamadas externas de rede, zero servidores em nuvem e zero bancos de dados ou chaves de API obrigatórias.
> - **Fair Source e gratuito para uso interno empresarial:** o núcleo usa `FSL-1.1-Apache-2.0` (converte-se automaticamente em `Apache-2.0` após 2 anos); plugins de IDE, CI Actions e templates usam `Apache-2.0` ([Licenciamento](../LICENSING.md)).
> - **Suporte a plataformas:** nativo no macOS e Linux; Windows compatível com fluxos CLI e tarefas em segundo plano no Agendador de Tarefas.
> - **Licenciamento comercial e contato de segurança:** escreva para [support@swarmcns.ai](mailto:support@swarmcns.ai) para licenças OEM/hospedadas ou relatos privados de segurança ([Segurança](../../SECURITY.md)).

[↑ Voltar ao topo](#sumário)

---

## Domínio 1 — Primeiros Passos e Contexto Diário

- **Configuração Mínima e Teste sem Risco:** conecte qualquer repositório Git com quatro pequenos arquivos declarativos e zero Python embutido, ou teste em uma pasta descartável sem deixar rastros nos seus projetos reais. → [Guia de Instalação](../INSTALLATION.md) · [Manual de Thin-Repo e Entrada em Enxame](../handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [Teste Descartável de 60 s](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md) · [Prompt de Início](../../instructions/GET_STARTED_PROMPT.md) · [Prompt de Simulação](../../instructions/DRY_RUN_PROMPT.md)
- **Adoção de Repositórios Existentes e Hábitos Diários:** adote bases de código ativas sem renomear documentos ou roadmaps existentes, com checklists validados de escopo, privacidade e revisão. → [Manual de Adoção de Repositórios Existentes](../handbooks/ADOPTING_EXISTING_REPO_HANDBOOK.md) · [Manual de Boas Práticas](../handbooks/CNS_BEST_PRACTICES_HANDBOOK.md) · [Guia do Usuário](../USER_GUIDE.md)
- **Resumo Humano Instantâneo e Alertas de Risco em Decisões:** recarregue o contexto do projeto em menos de 15 segundos com um resumo direto de 5 seções, alertas de impacto em decisões sensíveis e busca local rápida entre sessões. → [Manual de Human Recap e Resumos Anti-YOLO](../handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md)
- **Receitas Prontas de Ponta a Ponta:** siga fluxos recomendados que combinam configuração rápida, worktrees paralelos, reversão de falhas, verificação de provas de PR e replay de builds. → [Manual de Fluxos Avançados](../handbooks/POWER_WORKFLOWS_HANDBOOK.md)

[↑ Voltar ao topo](#sumário)

---

## Domínio 2 — Enxames Multiagente, Worktrees e Sincronização de Equipe

- **Equipes Multi-IDE em Uma Máquina:** coordene Claude Code, Codex, Antigravity, Cursor e Gemini CLI em paralelo com bloqueios atômicos de arquivos, quadros de passagem ao vivo e detecção de travamentos. → [Manual de Metaswarm Local](../handbooks/LOCAL_METASWARM_HANDBOOK.md)
- **Worktrees Git Vinculados e Notas de Rollback:** isole branches paralelos em worktrees vinculados, desfaça tentativas malsucedidas sem perder histórico e deixe notas estruturadas para evitar que futuros agentes caiam nos mesmos becos sem saída. → [Manual de Worktrees e Rewind](../handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)
- **Corridas Best-of-N em Worktrees e Segurança de Merge:** dispare implementações candidatas concorrentes a partir do mesmo snapshot com portas locais isoladas, audite merges contra regressões ocultas e integre com o Herdr. → [Manual de Corrida de Worktrees e Herdr](../handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)
- **Sincronização Multidispositivo e Administração Distribuída:** sincronize quadros e bloqueios via refs ocultas do Git sem servidor central, convide colegas com links temporários e publique portais de progresso sem PII. → [Manual de Administração Metaswarm Multiusuário](../handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md) · [Manual do Portal de Enxame Comunitário](../handbooks/COMMUNITY_SWARM_PORTAL_HANDBOOK.md)
- **Supervisão de Programas e Múltiplos Repositórios:** supervisione enxames simultâneos ou encadeados, aplique limites monotônicos de segurança entre equipes e coordene frotas multirrepositório sem colisões em tempo de execução. → [Manual do Orquestrador de Programas](../handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md) · [Manual do Orquestrador Mestre](../handbooks/METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md) · [Manual de Auto-organização, Hooks e Atenção](../handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md)

[↑ Voltar ao topo](#sumário)

---

## Domínio 3 — Memória Compartilhada, Conhecimento e Descoberta

- **Fábrica de Conhecimento Nativa em Git:** armazene habilidades da equipe, notas de domínio e decisões de governança em Markdown versionado vinculado ao código que orientam, com lembretes não destrutivos de atualização. → [Manual da Fábrica de Conhecimento](../handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Manual de Base de Conhecimento e Não-Código](../handbooks/KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md)
- **Recall Local Híbrido e Gatilhos Reativos:** pesquise decisões passadas, cards entregues e sessões localmente com recall em grafo isolado por privacidade, avalie gatilhos de custo zero e compare combinações de papéis com scorecards. → [Manual de Recall, Gatilhos e Bake-Offs](../handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)
- **Descoberta Inovadora e Revisões Estruturadas de Design:** supere impasses com geração divergente de ideias, busca de contraexemplos e revisões de design com múltiplos críticos para UI, APIs ou redesenhos de sistemas. → [Manual de Descoberta Inovadora](../handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md) · [Manual de Metodologia Rigorosa de Design](../handbooks/RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md)

[↑ Voltar ao topo](#sumário)

---

## Domínio 4 — Orquestração, Autonomia e Governança

- **Fluxos Componíveis, Equipes, Personas e Painéis de Revisão:** adicione personas especialistas somente leitura, equipes nomeadas com assentos humanos, painéis dialéticos em várias rodadas e fluxos YAML puros sobre o núcleo leve. → [Manual de Fluxos, Equipes, Personas e Painéis](../handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Manual de Templates, Blueprints e Decks](../handbooks/TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md)
- **Autopilot, Kernel de Segurança e Constituição IA Humana:** evolua com segurança do modo manual solo para automação em ondas com limites claros, protegida por uma constituição humana, controle de orçamento, reflexos reativos, rollback causal de decisões e kill switch de 5 segundos. → [Manual do Ciclo de Vida Autônomo](../handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Manual de Autopilot, Reflex e ACP](../handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md)
- **Orquestração Adaptativa e Rajadas Leves de Agentes:** calibre automaticamente esforço e cerimônia, execute rajadas de modelos pequenos em dry-run com tags de quarentena, organize quadros ruidosos com topologias YAML e mantenha caches KV locais aquecidos. → [Manual de Orquestração Adaptativa e Metacognição](../handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [Manual de Microenxames, Topologia e Afinidade de Cache](../handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md)
- **Decisões Calibradas e Higiene de Regras:** combine portões determinísticos rígidos com verificações semânticas opcionais de zero tokens de saída em modo sombra, e detecte conflitos de precedência entre regras do repositório e pessoais antes que agentes colidam. → [Manual de Calibrated Decisions SPI](../handbooks/CALIBRATED_DECISIONS_SPI_HANDBOOK.md) · [Manual de Regras e Linter de Conflitos](../handbooks/RULES_AND_CONFLICT_LINTER_HANDBOOK.md)

[↑ Voltar ao topo](#sumário)

---

## Domínio 5 — Verificação, Confiança, Segurança e Privacidade

- **Provas Criptográficas de PR e Verificação Entre Modelos:** vincule o trabalho concluído a recibos de teste SHA-256 amarrados aos arquivos sob posse, bloqueie PRs não verificados no CI e exija famílias de modelos independentes para que nenhum modelo avalie suas próprias edições. → [Manual de Pacotes de Prova de PR e Confiança](../handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Manual de Verificação Entre Modelos e Cético](../handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)
- **Revisão às Cegas, Aprovação de Ações e Isolamento de Credenciais:** remova narrativas de ancoragem nas revisões, proteja ações sensíveis com aprovações de uso único negadas por padrão e mantenha credenciais de API isoladas em um proxy loopback. → [Manual de Revisão às Cegas e Política de Ações](../handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)
- **Portões de Qualidade, Leases Remotos e Segurança de Forks:** adicione portões opcionais de plano e QA, sandboxes somente leitura para revisores, leases Git entre máquinas e fluxos seguros para colaboradores externos. → [Manual de Portões de Qualidade, Leases Remotos e Modo Fork](../handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)
- **Garantia Formal e Modelo de Segurança:** sustente invariantes centrais de bloqueio, privacidade, orçamento e roteamento com 132 módulos de prova em Lean 4 exportados do código real, 30 modelos de concorrência em TLA+, ratchets estáticos de CI e limites claros de permissão. → [Manual de Verificação Formal](../handbooks/FORMAL_VERIFICATION_HANDBOOK.md) · [Verificação e Provas](../VERIFICATION.md) · [Modelo de Segurança](../../SECURITY.md) · [Permissões de Agentes](../AGENT_PERMISSIONS.md)

[↑ Voltar ao topo](#sumário)

---

## Domínio 6 — Visibilidade, FinOps e Supervisão Humana

- **Dashboard em 14 Idiomas sem CDN e Lentes de Missão:** supervisione o trabalho localmente no navegador com mapas de progresso ao vivo, grafos de dependência e conhecimento, suporte RTL para árabe e hebraico e lentes dedicadas a provas ou experimentos. → [Tour do Dashboard](../DASHBOARD_TOUR.md) · [Manual de Lentes de Missão e Plugins de Visão](../handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)
- **Sala de Controle no Terminal e FinOps Empírico:** monitore frotas ativas no terminal, acompanhe o custo real por card verificado entre provedores, compare taxas de acerto de cache e roteie tarefas entre 12 provedores de modelos com tetos rígidos em USD. → [Manual da Sala de Controle no Terminal e FinOps](../handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Manual de Roteamento de Modelos e Chaves de API](../handbooks/MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)
- **Demo Interativo, Laboratório de Colisões e Laboratório de Testes sem Custo:** explore um projeto sintético realista com 16 épicos, rode testes de estresse de colisão de reivindicações multiprocesso e execute 35 cenários determinísticos offline com custo zero em tokens. → [Manual de Demo e Laboratório de Colisões](../handbooks/DEMO_AND_COLLISION_LAB_HANDBOOK.md) · [Laboratório Avançado de Testes](../../examples/advanced-test-lab/README.md)

[↑ Voltar ao topo](#sumário)

---

## Domínio 7 — Escala, Armazenamento, Implantação e Extensibilidade

- **Escalonamento Progressivo (1 → 10.000+ Agentes):** comece com Markdown em Git sem daemons e depois habilite opcionalmente pools locais indexados, quadros de memória compartilhada, trens especulativos de merge e espelhos federados multipod. → [Manual de Enxames em Hiperescala](../handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)
- **Armazenamento Plugável e Isolamento Multissilo:** monte repositórios Git auxiliares, use SQLite local ou conecte backends personalizados mantendo escopos públicos e privados estritamente isolados em CLI, UI, busca e MCP. → [Manual de Storage Substrate SPI](../handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)
- **Workers em Nuvem, Sandboxes e Serviços de Fundo do SO:** execute agentes remotos e workers elásticos em Docker ou GPU dentro de contêineres OCI endurecidos, e ative serviços de segundo plano opcionais para macOS, Linux ou Windows. → [Manual de Cloud Workers e Sandbox](../handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [Manual de Serviços em Segundo Plano e Autostart](../handbooks/BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md)
- **Kubernetes Portátil e Alvos de Implantação Plugáveis:** implante em qualquer cluster Kubernetes padrão dentro de um único namespace com montagens de segredos somente leitura, ou crie um adaptador enxuto para Docker, Railway, Fly.io, Modal, E2B ou Cloudflare. → [DeployTarget SPI](../DEPLOY_TARGET_SPI.md) · [Manual de Implantação Portátil em Kubernetes](../handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)
- **Módulos Personalizados e Plugins Externos:** estenda o SwarmCNS com módulos de domínio opcionais ou plugins instaláveis via entry points Python (Plugin SPI 1.5), adicionando comandos CLI, ferramentas MCP com escopo e abas no Dashboard sem alterar o núcleo. → [Manual de Plugin SPI e Extensões Externas](../handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [Manual de Desenvolvimento de Módulos Personalizados](../handbooks/CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) · [Visão Geral de Módulos Opcionais](../../modules/README.md)

[↑ Voltar ao topo](#sumário)

---

## Domínio 8 — Integrações, Ecossistema e Operações

- **MCP, A2A, ACP e Plugins Oficiais de IDE:** conecte mais de 16 clientes de código e 9 frameworks de agentes usando 97 ferramentas MCP em 8 perfis de privilégio mínimo, A2A loopback, ACP e plugins de IDE sem conflitos com 19 habilidades sob demanda. → [Manual de MCP para Chefe de Gabinete](../handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [Manual de A2A e Interoperabilidade Universal](../handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) · [Manual de Plugins de IDE e Ponte GitHub](../handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) · [Adaptadores de Frameworks de Agentes](../../examples/integrations/agent-frameworks/README.md)
- **SwarmCNS Hub e Duelos Abertos de Enxames:** publique ou entre em enxames colaborativos públicos, avalie bots em Swarm Duels verificados e relate rankings exclusivamente via OIDC seguro para forks e atestações Sigstore. → [Manual do SwarmCNS Hub e Duelos](../handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)
- **Trackers, Webhooks, Quarentena de Entrada e Monitoramento de Drift:** puxe tickets filtrados de Jira, Linear, Trello, Notion ou exportações de observabilidade; envie alertas assinados; coloque e-mails e menções sociais em quarentena; e monitore mudanças em CLIs ou SDKs upstream sem ruído. → [Manual de Ponte de Trackers e CRM](../handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) · [Manual de Webhooks e Pontes de Automação](../handbooks/WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md) · [Manual de Triagem de Caixa de Entrada e Ponte de E-mail](../handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md) · [Manual do Radar de Drift Upstream](../handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)
- **Releases, Incidentes SRE, Profiling e Suporte:** padronize guias de release e postmortems sem culpa, execute varreduras SRE somente leitura, faça profiling de caminhos críticos antes de reescrever código e opere filas de suporte em duas camadas (pública e privada). → [Manual de Releases e Postmortems](../handbooks/RELEASES_AND_POSTMORTEMS_HANDBOOK.md) · [Playbook de Release](../RELEASE_PLAYBOOK.md) · [Manual de SRE e Operações de Incidentes](../handbooks/SRE_AND_INCIDENT_OPS_HANDBOOK.md) · [Runbook de Incidentes e Recuperação](../handbooks/INCIDENT_AND_RECOVERY_RUNBOOK.md) · [Manual de Profiling e Aceleração de Hot Paths](../handbooks/HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md) · [Manual do Plano de Controle de Suporte Comunitário](../handbooks/COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md)
- **Operações de Negócio, Frotas de Bots e Times Não Técnicos:** coordene pipelines de CRM, prospecção de parceiros e frotas autônomas de bots em repositórios Git privados com controles rigorosos de PII e fronteiras. → [Manual de CRM, Outreach e Operações](../handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Manual de Frota Autônoma de Bots e Operações](../handbooks/AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md) · [Manual de Bots Externos e Fluxos Automatizados](../handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md)

[↑ Voltar ao topo](#sumário)

---

## Domínio 9 — Pesquisa Científica, AutoResearch e Enxames Lean 4

- **Pesquisa Científica e Programas Teóricos:** acompanhe hipóteses, links tipados de raciocínio, alertas de premissas desatualizadas e pipelines de literatura integrados ao arXiv e Zenodo. → [Manual de Pesquisa e Teoria](../handbooks/RESEARCH_AND_THEORY_HANDBOOK.md) · [Manual de OpenResearch e Enxames Científicos](../handbooks/OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md)
- **Otimização Autônoma e Catraca AutoResearch:** execute ciclos de otimização guiados por oráculos mecânicos em benchmarks de ML, matemática e sistemas simbólicos com fronteiras greedy ou beam e rollback automático em regressões. → [Manual de Experimentos e AutoResearch](../handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)
- **Enxames de Demonstração Lean 4 em Grande Escala:** coordene de 5 a 100+ agentes paralelos demonstrando teoremas em Lean 4 contra interfaces de enunciados congeladas, com DAGs de folhas disjuntas, poda de ramos mortos e auditoria de solidez de axiomas. → [Manual de Enxames de Prova Lean 4](../handbooks/LEAN_PROOF_SWARMS_HANDBOOK.md)

[↑ Voltar ao topo](#sumário)

---

## Referência Principal e Governança

- **Comandos e Arquitetura:** [Referência CLI](../CLI_REFERENCE.md) · [Mapa de Arquitetura da Plataforma](../PLATFORM_ARCHITECTURE_MAP.md) · [Arquitetura](../ARCHITECTURE.md) · [Matriz Comparativa](../COMPARISON_MATRIX.md) · [Guia de Estilo da Documentação](../DOCS_STYLE_GUIDE.md)
- **Catálogos e Contexto para Agentes:** [Todos os 62 Manuais Operacionais](../handbooks/README.md) · [FAQ (129 P&R)](../FAQ.md) · [Vocabulário](../VOCABULARY.md) · [`llms.txt`](../../llms.txt)
- **Licenciamento, Histórico e Contribuições:** [Guia de Licenciamento](../LICENSING.md) · [Changelog](../../CHANGELOG.md) · [Contribuir](../../CONTRIBUTING.md) · [CLA](../../CLA.md) · [Proveniência](../../PROVENANCE.md) · [Segurança](../../SECURITY.md)

[↑ Voltar ao topo](#sumário)
