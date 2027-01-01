<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: 372a0792e2cd8ba75daa47a36fb9a7ff40a816caf4099cb46acd82b850b5714f -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — Le système nerveux central des agents de code IA](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS) : Plan de contrôle natif Git pour agents de code IA

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)

**SwarmCNS™ empêche les agents de code IA de perdre le contexte lors d’une réinitialisation de chat ou d’écraser le travail des autres — d’un développeur sur son portable à des milliers d’agents actifs en continu en entreprise.** Vos outils IA écrivent le code ; SwarmCNS les coordonne dans de simples fichiers Git avec mémoire partagée, verrous de fichiers, preuves de test vérifiées et garde-fous sous contrôle humain — sans serveur cloud, sans base de données et gratuit pour un usage personnel et commercial.

```sh
pip install swarmcns
cns init --repo .
cns ui
```

[Démarrage rapide](../../QUICKSTART.md) · [**Répertoire des capacités**](../../docs/CAPABILITIES.md) · [Visite du tableau de bord](../../docs/DASHBOARD_TOUR.md) · [Comparaison](../../docs/COMPARISON_MATRIX.md) · [Sécurité](../../SECURITY.md) · [Les 62 guides](../../docs/handbooks/README.md)

*Langues : 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](./README.zh-CN.md) · 🇯🇵 [日本語](./README.ja.md) · 🇰🇷 [한국어](./README.ko.md) · 🇪🇸 [Español](./README.es.md) · 🇧🇷 [Português](./README.pt-BR.md) · 🇩🇪 [Deutsch](./README.de.md) · 🇫🇷 **Français*** *(L’interface du tableau de bord prend en charge **14 langues**, dont l’arabe et l’hébreu RTL · Agents IA : lisez [`llms.txt`](../../llms.txt))*

---

![Vue d’ensemble du tableau de bord local en direct SwarmCNS](../../docs/images/dashboard-overview.png)
*Tableau de bord local sans CDN (`cns ui`) pour suivre le travail actif, les résumés instantanés de contexte, les graphes de dépendances et les validations du propriétaire — voir la [Visite du tableau de bord](../../docs/DASHBOARD_TOUR.md).*

---

## Pourquoi les équipes et les entreprises adoptent SwarmCNS

Adoptez SwarmCNS sans changer de fournisseur d’IA, déployer de base de données SaaS ni enfermer votre organisation d’ingénierie sur une seule plateforme. Commencez seul en 60 secondes et passez à un plan de contrôle d’entreprise avec les mêmes fichiers Git simples.

| Mode d’exécution | Configuration | Pour qui | Fonctionnement |
| :--- | :--- | :--- | :--- |
| **1. Solo local** | 1 IDE sur 1 portable | Développeurs individuels | Conserve décisions, tâches actives et résumés instantanés dans Git pour que les réinitialisations de chat n’effacent jamais le contexte ([Démarrage rapide](../../QUICKSTART.md)). |
| **2. Multi-IDE sur un appareil** | IDEs et chats en parallèle sur 1 dépôt | Développeurs avancés et tech leads | Partage la mémoire et des verrous de fichiers atomiques entre Claude Code, Codex, Cursor et Antigravity pour éviter les collisions ([Metaswarm local](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md)). |
| **3. Multi-appareils et équipes distribuées** | Coéquipiers et portables via Git | Squads d’ingénierie et équipes OSS | Synchronise l’état partagé via des références Git cachées sans serveur central, avec repli en lecture seule sûr pour les forks et contrôles PR vérifiés ([Admin multi-utilisateurs](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)). |
| **4. Distant 24/7 et cloud d’entreprise** | CI, Kubernetes et cibles personnalisées | Organisations réglementées et équipes plateforme | Exécute des agents en continu dans un espace de noms Kubernetes unique ou tout cloud interne via le DeployTarget SPI enfichable ([DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [Guide Kubernetes](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)). |

- **Évolue de 1 à plus de 10 000 agents sans complexité superflue :** Markdown Git simple par défaut ; pools indexés, trains de fusion et miroirs fédérés multi-pods uniquement lorsque votre flotte grandit.
- **Zéro verrouillage fournisseur :** Connectez-vous via 97 outils MCP répartis en 8 profils à moindre privilège, ACP natif et A2A en loopback avec 19 compétences IDE à la demande et Plugin SPI 1.5.
- **Sûreté vérifiée formellement, pas de simples prompts :** Les règles clés de verrouillage, confidentialité et basculement sont étayées par **132 modules de preuve Lean 4** (`1,131` théorèmes publics / `1,335` au total, `0 sorry`), **30 modèles TLA+** (`65` configurations) et un **arrêt d’urgence global en `<= 5s`** ([Vérification](../../docs/VERIFICATION.md)).
- **Contrôle humain total et gratuit pour l’usage interne en entreprise :** Fair Source (`FSL-1.1-Apache-2.0`, conversion automatique en `Apache-2.0` après 2 ans ; plugins périphériques et CI Actions sous `Apache-2.0`), zéro appel cloud sortant par défaut et validations contrôlées par l’humain ([Licences](../../docs/LICENSING.md)).

*Compatible avec : Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Goose · Amp · VS Code / Copilot · Hermes · LangGraph · CrewAI · Google ADK · PydanticAI · et tout client MCP, ACP ou A2A.*

---

## Démarrage rapide (60 secondes)

Nécessite **Git** et **Python 3.10+** (`PyYAML`). Installez une seule fois, initialisez un Thin Repo léger (quatre fichiers déclaratifs, zéro Python embarqué) et ouvrez le tableau de bord local en loopback :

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

Une fois connecté, dites à n’importe quel agent IA *"card this in your CNS"* ou exécutez `/recap` pour recharger le contexte en moins de 15 secondes — ou collez le [prompt de démarrage](../../instructions/GET_STARTED_PROMPT.md) (ou testez sur une copie avec le [prompt d’essai](../../instructions/DRY_RUN_PROMPT.md)). Pour les installations hors ligne, plugins IDE et mises à niveau sûres, consultez le [Guide d’installation](../../docs/INSTALLATION.md).

<details>
<summary><b>Essai jetable de 60 secondes (zéro risque — suppression sans trace)</b></summary>

Testez la capture, le `/recap` instantané et les fiches de décision signalées par risque dans un dossier temporaire ([prompt complet pour agents](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)), ou explorez le **Demo Project** synthétique fourni avec `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766`.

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

## Tableau de bord en direct et visite visuelle

Le tableau de bord local sans CDN et en 14 langues se lie strictement à loopback (`127.0.0.1`) et fonctionne en lecture seule sauf si `--writable` est fourni. Découvrez Kanban, Board & Swarms, Attention du propriétaire, FinOps, Orchestration et le mode clair dans la [Visite du tableau de bord](../../docs/DASHBOARD_TOUR.md).

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-recap-drawer.png" alt="Tiroir de résumé humain instantané">
      <br><b>Résumé humain instantané</b> — Rechargez tout le contexte en moins de 15 secondes : objectifs, décisions clés, questions ouvertes et prochaines actions.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-dag.png" alt="Carte des dépendances et chemin critique">
      <br><b>Carte des dépendances &amp; chemin critique</b> — Graphe zoomable avec focus sur l’épique active, mise en évidence du chemin critique et minimap en direct.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge-graph.png" alt="Graphe de connaissances multi-échelle">
      <br><b>Graphe de connaissances (Macro / Méso / Micro)</b> — Zoom multi-échelle reliant spécifications, décisions, cartes et preuves de vérification.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="Graphe mémoire et rappel local">
      <br><b>Graphe mémoire &amp; rappel local</b> — Vue en direct des connaissances connectées du projet, filtres de relations et repères opérationnels.
    </td>
  </tr>
</table>

<details>
<summary><b>Autres vues : lentilles de mission, assistant de configuration, planificateur d’échelle et pont A2A</b></summary>

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="Lentilles de mission et frontière de preuve">
      <br><b>Lentilles de mission &amp; frontière de preuve</b> — Suivez les arbres de preuve Lean 4, la progression des expériences et les marques de vérification.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="Assistant de configuration selon l’usage du dépôt">
      <br><b>Assistant d’usage du dépôt</b> — Ajustez les modules code, Lean 4, recherche et ops en un seul clic.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="Planificateur d’échelle et pods hyperscale">
      <br><b>Planificateur d’échelle &amp; pods</b> — Dimensionnez les topologies Tier 0/1/2 et partitionnez les épiques avec des contrôles propres de vidage et de fusion.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="Pont A2A et modèles multi-laboratoires">
      <br><b>Pont A2A &amp; modèles multi-laboratoires</b> — Pont agent local en loopback et préréglages de modèles multi-fournisseurs avec garde-fous de portée.
    </td>
  </tr>
</table>

</details>

---

## Ce qui ne casse plus

- **Les réinitialisations de contexte n’effacent plus les progrès :** Décisions, tâches actives et rappel de graphe local vivent dans Git ; chaque nouvelle session recharge le contexte complet en quelques secondes au lieu de repartir de zéro.
- **Les éditions parallèles n’entrent plus en collision :** Verrous de cartes atomiques, propriété explicite des fichiers et worktrees Git liés empêchent les IDE et agents simultanés de s’écraser.
- **Les faux « terminé » ne passent plus en revue :** Le travail achevé comporte des reçus de test SHA-256 liés aux fichiers possédés, avec en option des revues à l’aveugle et multi-modèles ([Manuel des preuves de PR](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md)).
- **Les boucles emballées ne brûlent plus le budget :** Chiens de garde de blocage, disjoncteurs de réessai, plafonds stricts en USD et arrêt d’urgence global en `<= 5s` coupent les dépenses inutiles avant qu’elles ne se propagent.
- **Le verrouillage fournisseur disparaît :** Fichiers Git simples, SPI ouverts et [workflows, équipes, personas et panels de revue](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) optionnels restent portables d’un fournisseur IA et d’un IDE à l’autre.

---

## Mise à l’échelle, sûreté formelle et SwarmCNS Hub

SwarmCNS conserve du Markdown Git simple par défaut afin que les petits dépôts ne paient aucun surcoût, et n’active le stockage indexé et la fédération multi-pods que lorsque votre flotte grandit ([Manuel des essaims hyperscale](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)).

| Palier | Mode | Taille de flotte | Architecture |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *(par défaut)* | `1–20` agents | Markdown simple, zéro import SQLite, zéro démon, verrous atomiques et tableaux respectant les priorités. |
| **Tier 1** | `git_indexed` *(optionnel)* | `20–1,000` agents | Cartes fragmentées, bases WAL en pool, baux rapides par trie, rappel sur tableau noir partagé et trains de fusion spéculatifs. |
| **Tier 2** | `federated_refs` *(multi-pods)* | `1,000–10,000+` agents | Miroirs Git nus multi-pods, SPI enfichables bail/tableau/synchro, trains de fusion hiérarchisés et cartes thermiques de flotte. |

Les invariants essentiels de sûreté et de routage sont vérifiés par **132 modules de preuve Lean 4** (`1,131` théorèmes publics / `1,335` au total, `0 sorry`, exportés en direct depuis Python), **30 modèles de concurrence TLA+** (`65` configurations), **35 scénarios Sim-Lab à `$0`**, **3,947 clés d’interface × 14 langues**, **62 manuels opérationnels** et **129 FAQ** ([Vérification et preuves](../../docs/VERIFICATION.md)). *Remarque : la CI automatisée vérifie à chaque modification la parité Python-Lean, les garde-fous statiques de sécurité et les simulations ; la compilation Lean complète avec `lake` requiert une chaîne d’outils Lean 4.*

Rejoignez des essaims collaboratifs publics et des Swarm Duels vérifiés par OIDC/Sigstore sur **[SwarmCNS Hub](https://hub.swarmcns.ai)** ([Manuel du Hub](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)). Parcourez chaque module, cible de déploiement et les 62 guides dans le **[Répertoire des capacités](../../docs/CAPABILITIES.md)**.

---

## CLI essentielle (6 commandes quotidiennes)

| Commande | Rôle |
| :--- | :--- |
| `cns join` | Rejoindre avec consentement et sans diff un dépôt cloné, avec synchro automatique des refs Git cachées |
| `cns ready --epic specs/EPIC_001_APP` | Lister les cartes de travail dont les dépendances sont satisfaites |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | Verrouiller atomiquement une carte et déclarer les fichiers possédés |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | Enregistrer un reçu de vérification SHA-256 à partir de tests réels |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | Libérer le verrou et marquer la tâche comme terminée |
| `cns recap` | Afficher un résumé humain concis en 5 sections en moins de 15 secondes |

Consultez toutes les sous-commandes, opérations du tableau Metaswarm, vérifications sandbox et options du serveur MCP dans la [Référence CLI](../../docs/CLI_REFERENCE.md).

---

## Nouveautés de `v2.20.0`

- **Kubernetes portable et `DeployTarget` SPI enfichable (`v2.20.0`) :** Déployez `cns-mcp` et ses services compagnons dans un seul espace de noms via Helm/OCI avec des contrôles de sécurité fail-closed, ou branchez n’importe quel cloud ou environnement sur site via la `DeployTarget` SPI sans dépendance ([DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).
- **`/recap` humain, fiches de décision anti-YOLO et tableau de bord UX v2 :** Rechargez tout le contexte en moins de 15 secondes avec `/recap` en 5 sections, 8 indicateurs de risque de rayon d’impact, recherche inter-sessions en `<50ms` (`cns find-session`), barre de focus persistante, vue d’ensemble SWR en `<200ms`, découverte automatique du portefeuille et 12 nouvelles captures du tableau de bord ([Visite du tableau de bord](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).
- **Decisions SPI v1.5 calibrée, sécurité multi-IDE et performances hyperscale (5,5M fichiers) :** `DecisionsEngine` fermé et indépendant du domaine, confiance interne et autodiagnostic multi-IDE renforcés, index d’arborescence SQLite/FTS5 élagué (`tools/list` `<300ms`) et le nouveau [Répertoire des capacités](../../docs/CAPABILITIES.md) ([`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).

Consultez l’historique complet dans [CHANGELOG.md](../../CHANGELOG.md) ou abonnez-vous sur [updates.swarmcns.ai](https://updates.swarmcns.ai).

---

## Licence Fair Source, genèse et communauté

### Licence entreprise et Fair Source

- **Gratuit pour un usage personnel, académique, de recherche et interne en entreprise :** Le cœur est sous licence **`FSL-1.1-Apache-2.0`** (`Copyright (c) 2026 Nova Spivack`) et se convertit automatiquement en **`Apache-2.0`** après 2 ans ([LICENSE](../../LICENSE) · [Guide des licences](../../docs/LICENSING.md)).
- **Composants périphériques sous `Apache-2.0` :** Les CI Actions, plugins IDE, compétences et modèles de workflows sont sous licence permissive **`Apache-2.0`**. Les versions historiques `<= v1.10.x` restent sous `AGPL-3.0-only`.
- **Plateformes prises en charge et demandes commerciales :** Natif sur macOS et Linux (Windows pris en charge pour la CLI et les services du Planificateur de tâches). Pour les licences commerciales OEM/hébergées ou les signalements de sécurité privés, écrivez à **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](../../SECURITY.md)).

### Comment SwarmCNS a été conçu et provenance multi-agents

Créé et maintenu par **Nova Spivack**, SwarmCNS est né de la coordination d’environ 15 millions de lignes de code agentique — et coordonne désormais des Metaswarms multi-IDE sur son propre dépôt :

1. **Antigravity** — Constructeur principal et orchestrateur Metaswarm multi-agents de `v0.1` à `v2.20.0`.
2. **Claude Code** — Co-développement multi-IDE, contributions au module optionnel Theory et tests multi-sessions.
3. **Codex** — Tests de coordination multi-IDE, amélioration de la CLI et revues de code.
4. **Grok Build (formerly Cursor)** — Tests de coordination multi-IDE, intégration de l’espace de travail et itérations d’interface.

### Communauté et sponsors

[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)

- **Rejoindre et suivre :** [Étoile sur GitHub](https://github.com/swarmcns/swarmcns) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions) · [Atom des annonces](https://updates.swarmcns.ai/feed.atom) · [Atom des versions](https://github.com/swarmcns/swarmcns/releases.atom) · [Contribuer](../../CONTRIBUTING.md) · [CLA](../../CLA.md)
- **Soutien optionnel au projet :** [GitHub Sponsors](https://github.com/sponsors/swarmcns) · Pourboire USDT (ERC-20) optionnel : `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([détails](https://hub.swarmcns.ai/about#support))

*Agents de code IA : lisez [`llms.txt`](../../llms.txt) pour une carte complète de la plateforme en une seule lecture.*
