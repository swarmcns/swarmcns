<!-- cns-i18n-source: CAPABILITIES.md -->
<!-- cns-i18n-source-sha256: 6c1062f95e47d616ac972594d8a76a09776e3494af8ac05f5a78bbfe5e44330b -->
# Répertoire des capacités SwarmCNS™

> **🌐 Langues de présentation (8) :** 🇺🇸 [English](../CAPABILITIES.md) · 🇨🇳 [简体中文](./CAPABILITIES.zh-CN.md) · 🇯🇵 [日本語](./CAPABILITIES.ja.md) · 🇰🇷 [한국어](./CAPABILITIES.ko.md) · 🇪🇸 [Español](./CAPABILITIES.es.md) · 🇧🇷 [Português](./CAPABILITIES.pt-BR.md) · 🇩🇪 [Deutsch](./CAPABILITIES.de.md) · 🇫🇷 **Français**
>
> *Ces 8 pages constituent le répertoire multilingue des capacités — l'interface interactive du **Tableau de bord SwarmCNS** prend en charge **14 langues** (dont l'arabe et l'hébreu RTL) via **Paramètres → Langue**.*

SwarmCNS™ conserve par défaut une empreinte légère : de simples fichiers Git, des verrous de tâches atomiques, zéro serveur cloud et zéro démon. Chaque flux avancé, palier de mise à l'échelle et module spécialisé ci-dessous est strictement optionnel afin que chaque équipe n'active que la profondeur dont elle a besoin.

Commencez par le [README](../../README.md) ou le [Démarrage rapide](../../QUICKSTART.md), consultez les termes clés dans le [Vocabulaire](../VOCABULARY.md) ou parcourez les réponses courantes dans la [FAQ (129 Q&R)](../FAQ.md).

## Table des matières

1. [Guide rapide par mode opératoire](#guide-rapide-par-mode-opératoire)
2. [Domaine 1 — Prise en main et contexte quotidien](#domaine-1--prise-en-main-et-contexte-quotidien)
3. [Domaine 2 — Essaims multi-agents, worktrees et synchronisation d'équipe](#domaine-2--essaims-multi-agents-worktrees-et-synchronisation-déquipe)
4. [Domaine 3 — Mémoire partagée, connaissances et découverte](#domaine-3--mémoire-partagée-connaissances-et-découverte)
5. [Domaine 4 — Orchestration, autonomie et gouvernance](#domaine-4--orchestration-autonomie-et-gouvernance)
6. [Domaine 5 — Vérification, confiance, sécurité et confidentialité](#domaine-5--vérification-confiance-sécurité-et-confidentialité)
7. [Domaine 6 — Visibilité, FinOps et supervision humaine](#domaine-6--visibilité-finops-et-supervision-humaine)
8. [Domaine 7 — Mise à l'échelle, stockage, déploiement et extensibilité](#domaine-7--mise-à-léchelle-stockage-déploiement-et-extensibilité)
9. [Domaine 8 — Intégrations, écosystème et opérations](#domaine-8--intégrations-écosystème-et-opérations)
10. [Domaine 9 — Recherche scientifique, AutoResearch et essaims Lean 4](#domaine-9--recherche-scientifique-autoresearch-et-essaims-lean-4)
11. [Référence centrale et gouvernance](#référence-centrale-et-gouvernance)

---

## Guide rapide par mode opératoire

| Mode opératoire | Configuration typique | Pour qui | Commencer ici |
| :--- | :--- | :--- | :--- |
| **1. Solo local** | 1 IDE sur 1 ordinateur portable | Développeurs individuels | [Domaine 1](#domaine-1--prise-en-main-et-contexte-quotidien) · [Domaine 3](#domaine-3--mémoire-partagée-connaissances-et-découverte) · [Domaine 6](#domaine-6--visibilité-finops-et-supervision-humaine) |
| **2. Multi-IDE sur un appareil** | Discussions et IDE parallèles sur 1 dépôt | Développeurs avancés et tech leads | [Domaine 2](#domaine-2--essaims-multi-agents-worktrees-et-synchronisation-déquipe) · [Domaine 4](#domaine-4--orchestration-autonomie-et-gouvernance) · [Domaine 5](#domaine-5--vérification-confiance-sécurité-et-confidentialité) |
| **3. Multi-appareils et équipes distribuées** | Équipiers et postes via Git | Équipes d'ingénierie et projets OSS | [Domaine 2](#domaine-2--essaims-multi-agents-worktrees-et-synchronisation-déquipe) · [Domaine 5](#domaine-5--vérification-confiance-sécurité-et-confidentialité) · [Domaine 8](#domaine-8--intégrations-écosystème-et-opérations) |
| **4. Distant 24/7 et cloud d'entreprise** | CI, Kubernetes et cibles personnalisées | Organisations réglementées et équipes plateforme | [Domaine 7](#domaine-7--mise-à-léchelle-stockage-déploiement-et-extensibilité) · [Domaine 8](#domaine-8--intégrations-écosystème-et-opérations) · [Domaine 9](#domaine-9--recherche-scientifique-autoresearch-et-essaims-lean-4) |

> **Aperçu Entreprise et Achats**
>
> - **Local-first par défaut :** zéro appel réseau sortant, zéro serveur cloud et aucune base de données ni clé API requise à l'installation.
> - **Fair Source et gratuit en usage interne d'entreprise :** le cœur est sous `FSL-1.1-Apache-2.0` (conversion automatique vers `Apache-2.0` après 2 ans) ; les plugins IDE, Actions CI et modèles sont sous `Apache-2.0` ([Licence](../LICENSING.md)).
> - **Plateformes prises en charge :** natif sur macOS et Linux ; Windows est pris en charge pour le CLI et les tâches d'arrière-plan via le Planificateur de tâches.
> - **Licence commerciale et sécurité :** contactez [support@swarmcns.ai](mailto:support@swarmcns.ai) pour les licences OEM/hébergées ou tout signalement de sécurité privé ([Sécurité](../../SECURITY.md)).

[↑ Retour en haut](#table-des-matières)

---

## Domaine 1 — Prise en main et contexte quotidien

- **Installation minimale et essai sans risque :** connectez n'importe quel dépôt Git avec quatre petits fichiers déclaratifs et zéro Python embarqué, ou testez dans un dossier jetable sans laisser de trace sur vos vrais projets. → [Guide d'installation](../INSTALLATION.md) · [Manuel Thin-Repo et ralliement d'essaim](../handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [Essai jetable 60 s](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md) · [Prompt de démarrage](../../instructions/GET_STARTED_PROMPT.md) · [Prompt de simulation](../../instructions/DRY_RUN_PROMPT.md)
- **Adoption d'un dépôt existant et habitudes quotidiennes :** intégrez des bases de code actives sans renommer vos documents ou feuilles de route, avec des listes de contrôle éprouvées pour le cadrage, la confidentialité et la revue. → [Manuel d'adoption d'un dépôt existant](../handbooks/ADOPTING_EXISTING_REPO_HANDBOOK.md) · [Manuel des bonnes pratiques](../handbooks/CNS_BEST_PRACTICES_HANDBOOK.md) · [Guide utilisateur](../USER_GUIDE.md)
- **Synthèse humaine instantanée et notes de décision à risque :** rechargez le contexte du projet en moins de 15 secondes grâce à un résumé clair en 5 sections, des indicateurs d'impact sur les décisions sensibles et une recherche locale rapide inter-sessions. → [Manuel Human Recap et notes Anti-YOLO](../handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md)
- **Recettes prêtes à l'emploi de bout en bout :** suivez des workflows éprouvés combinant configuration rapide, worktrees parallèles, retour arrière sur échec, vérification des preuves PR et relecture de builds. → [Manuel des workflows avancés](../handbooks/POWER_WORKFLOWS_HANDBOOK.md)

[↑ Retour en haut](#table-des-matières)

---

## Domaine 2 — Essaims multi-agents, worktrees et synchronisation d'équipe

- **Équipes multi-IDE sur une seule machine :** coordonnez Claude Code, Codex, Antigravity, Cursor et Gemini CLI en parallèle avec verrous atomiques de fichiers, tableaux de relais en direct et détection des blocages. → [Manuel Metaswarm local](../handbooks/LOCAL_METASWARM_HANDBOOK.md)
- **Worktrees Git liés et notes de retour arrière :** isolez proprement les branches parallèles dans des worktrees liés, annulez les tentatives échouées sans perdre l'historique et laissez des notes structurées pour éviter les impasses. → [Manuel Worktrees et Rewind](../handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)
- **Courses Best-of-N en worktrees et sécurité de fusion :** lancez plusieurs implémentations candidates depuis un même instantané sur des ports locaux isolés, auditez les fusions contre les régressions cachées et intégrez Herdr. → [Manuel courses de worktrees et Herdr](../handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)
- **Synchronisation multi-appareils et administration distribuée :** synchronisez tableaux et verrous via des références Git cachées sans serveur central, invitez des équipiers avec des liens temporaires et publiez des portails d'avancement sans PII. → [Manuel d'administration Metaswarm multi-utilisateurs](../handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md) · [Manuel du portail d'essaim communautaire](../handbooks/COMMUNITY_SWARM_PORTAL_HANDBOOK.md)
- **Supervision de programmes et multi-dépôts :** supervisez des essaims simultanés ou enchaînés, imposez des plafonds de sécurité monotones entre équipes et coordonnez des flottes multi-dépôts sans collisions d'exécution. → [Manuel de l'orchestrateur de programme](../handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md) · [Manuel de l'orchestrateur maître](../handbooks/METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md) · [Manuel auto-organisation, hooks et attention](../handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md)

[↑ Retour en haut](#table-des-matières)

---

## Domaine 3 — Mémoire partagée, connaissances et découverte

- **Fabrique de connaissances native Git :** conservez compétences d'équipe, notes métier et décisions de gouvernance dans du Markdown versionné lié au code concerné, avec rappels de fraîcheur non destructifs. → [Manuel de la fabrique de connaissances](../handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Manuel base de connaissances et hors-code](../handbooks/KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md)
- **Rappel local hybride et déclencheurs réactifs :** recherchez localement décisions passées, cartes livrées et sessions via un graphe cloisonné par confidentialité, évaluez des déclencheurs sans coût et comparez vos configurations de rôles par grille d'évaluation. → [Manuel rappel, déclencheurs et bake-offs](../handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)
- **Découverte innovante et revues de conception structurées :** débloquez des problèmes complexes grâce à la génération divergente d'idées, la recherche de contre-exemples et les revues multi-critiques adaptées aux refontes UI, API ou système. → [Manuel de découverte innovante](../handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md) · [Manuel de méthodologie de conception rigoureuse](../handbooks/RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md)

[↑ Retour en haut](#table-des-matières)

---

## Domaine 4 — Orchestration, autonomie et gouvernance

- **Workflows composables, équipes, personas et panels de revue :** ajoutez des personas experts en lecture seule, des équipes d'agents avec sièges humains, des panels dialectiques en plusieurs tours et des workflows YAML purs au-dessus du cœur léger. → [Manuel workflows, équipes, personas et panels](../handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Manuel modèles, blueprints et decks](../handbooks/TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md)
- **Autopilot, noyau de sécurité et constitution IA humaine :** passez en toute sécurité du mode manuel solo à une automatisation bornée en vagues, encadrée par une constitution humaine, un pilotage budgétaire, des réflexes réactifs, un retour arrière causal des décisions et un arrêt d'urgence en 5 secondes. → [Manuel cycle de vie autonome](../handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Manuel Autopilot, Reflex et ACP](../handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md)
- **Orchestration adaptative et rafales légères d'agents :** calibrez automatiquement l'effort et la cérémonie, lancez des rafales de petits modèles en mode simulation avec étiquettes de quarantaine, structurez les tableaux chargés en YAML et maintenez les caches KV locaux chauds. → [Manuel orchestration adaptative et métacognition](../handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [Manuel micro-essaims, topologie et affinité de cache](../handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md)
- **Décisions calibrées et hygiène des règles :** associez portes déterministes strictes et vérifications sémantiques optionnelles sans jetons de sortie en mode ombre, et détectez les conflits de priorité entre règles de dépôt et personnelles avant toute collision. → [Manuel Calibrated Decisions SPI](../handbooks/CALIBRATED_DECISIONS_SPI_HANDBOOK.md) · [Manuel règles et linter de conflits](../handbooks/RULES_AND_CONFLICT_LINTER_HANDBOOK.md)

[↑ Retour en haut](#table-des-matières)

---

## Domaine 5 — Vérification, confiance, sécurité et confidentialité

- **Preuves cryptographiques de PR et vérification inter-modèles :** reliez le travail terminé à des reçus de test SHA-256 liés aux fichiers possédés, bloquez les PR non vérifiées en CI et imposez des familles de modèles indépendantes afin qu'un modèle ne note jamais ses propres modifications. → [Manuel paquets de preuve PR et confiance](../handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Manuel vérification inter-modèles et sceptique](../handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)
- **Revue à l'aveugle, approbation d'actions et isolation des identifiants :** retirez les récits biaisants lors des revues, protégez les actions sensibles par des approbations à usage unique refusées par défaut et isolez les clés API dans un proxy loopback. → [Manuel revue à l'aveugle et politique d'actions](../handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)
- **Portes qualité, baux distants et sécurité des forks :** ajoutez des portes optionnelles de plan et de QA, des bacs à sable en lecture seule pour les relecteurs, des baux Git inter-machines et des flux sûrs pour les contributeurs externes. → [Manuel portes qualité, baux distants et mode fork](../handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)
- **Assurance formelle et modèle de sécurité :** appuyez les invariants de verrous, de confidentialité, de budget et de routage sur 132 modules de preuve Lean 4 exportés du code réel, 30 modèles de concurrence TLA+, des cliquets statiques CI et des frontières de permissions claires. → [Manuel de vérification formelle](../handbooks/FORMAL_VERIFICATION_HANDBOOK.md) · [Vérification et preuves](../VERIFICATION.md) · [Modèle de sécurité](../../SECURITY.md) · [Permissions des agents](../AGENT_PERMISSIONS.md)

[↑ Retour en haut](#table-des-matières)

---

## Domaine 6 — Visibilité, FinOps et supervision humaine

- **Tableau de bord 14 langues sans CDN et lentilles de mission :** supervisez vos projets localement dans le navigateur avec cartes de progression en direct, graphes de dépendances et de connaissances, prise en charge RTL arabe/hébreu et lentilles dédiées aux preuves ou expériences. → [Tour du tableau de bord](../DASHBOARD_TOUR.md) · [Manuel lentilles de mission et plugins de vue](../handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)
- **Salle de contrôle terminal et FinOps empirique :** surveillez vos flottes actives dans le terminal, suivez le coût réel par carte vérifiée selon le fournisseur, comparez les taux de cache et routez les tâches vers 12 fournisseurs de modèles avec des plafonds stricts en USD. → [Manuel salle de contrôle terminal et FinOps](../handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Manuel routage de modèles et clés API](../handbooks/MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)
- **Démo interactive, laboratoire de collisions et banc d'essai gratuit :** explorez un projet synthétique réaliste de 16 epics, lancez des tests de charge sur les collisions de verrous multi-processus et exécutez 35 scénarios déterministes hors ligne sans coût en tokens. → [Manuel démo et laboratoire de collisions](../handbooks/DEMO_AND_COLLISION_LAB_HANDBOOK.md) · [Laboratoire de tests avancé](../../examples/advanced-test-lab/README.md)

[↑ Retour en haut](#table-des-matières)

---

## Domaine 7 — Mise à l'échelle, stockage, déploiement et extensibilité

- **Montée en charge progressive (1 → 10 000+ agents) :** démarrez en simple Markdown Git sans démon, puis activez à la carte des pools locaux indexés, tableaux mémoire partagés, trains de fusion spéculatifs et miroirs fédérés multi-pods. → [Manuel essaims hyperscale](../handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)
- **Stockage enfichable et isolation multi-silos :** montez des dépôts Git compagnons, utilisez SQLite local ou branchez vos propres backends de stockage tout en gardant les périmètres publics et privés strictement isolés entre CLI, UI, recherche et MCP. → [Manuel Storage Substrate SPI](../handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)
- **Workers cloud, sandboxes et services d'arrière-plan OS :** exécutez des agents de code distants et des workers élastiques Docker ou GPU dans des conteneurs OCI durcis, et activez des services d'arrière-plan optionnels pour macOS, Linux ou Windows. → [Manuel workers cloud et sandbox](../handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [Manuel services d'arrière-plan et démarrage automatique](../handbooks/BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md)
- **Kubernetes portable et cibles de déploiement enfichables :** déployez dans tout cluster Kubernetes standard au sein d'un seul espace de noms avec montages de secrets en lecture seule, ou rédigez un adaptateur compact pour Docker, Railway, Fly.io, Modal, E2B ou Cloudflare. → [DeployTarget SPI](../DEPLOY_TARGET_SPI.md) · [Manuel déploiement portable Kubernetes](../handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)
- **Modules personnalisés et plugins externes :** étendez SwarmCNS avec des modules métier optionnels ou des plugins Python installables (Plugin SPI 1.5) ajoutant commandes CLI, outils MCP cloisonnés et onglets au tableau de bord sans modifier le cœur. → [Manuel Plugin SPI et extensions externes](../handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [Manuel développement de modules personnalisés](../handbooks/CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) · [Aperçu des modules optionnels](../../modules/README.md)

[↑ Retour en haut](#table-des-matières)

---

## Domaine 8 — Intégrations, écosystème et opérations

- **MCP, A2A, ACP et plugins IDE officiels :** connectez plus de 16 clients de code et 9 frameworks d'agents grâce à 97 outils MCP répartis sur 8 profils à moindre privilège, A2A en loopback, ACP et des plugins IDE sans conflit embarquant 19 compétences à la demande. → [Manuel MCP Chef de cabinet](../handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [Manuel A2A et interopérabilité universelle](../handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) · [Manuel plugins IDE et passerelle GitHub](../handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) · [Adaptateurs de frameworks d'agents](../../examples/integrations/agent-frameworks/README.md)
- **SwarmCNS Hub et duels ouverts d'essaims :** publiez ou rejoignez des essaims collaboratifs publics, évaluez vos bots dans des Swarm Duels vérifiés et publiez les classements uniquement via OIDC sûr pour les forks et attestations Sigstore. → [Manuel SwarmCNS Hub et duels](../handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)
- **Outils de suivi, webhooks, quarantaine d'entrée et suivi de dérive :** importez des tickets filtrés depuis Jira, Linear, Trello, Notion ou vos exports d'observabilité ; envoyez des alertes signées ; placez e-mails et messages sociaux en quarantaine ; et surveillez les évolutions CLI/SDK amont sans bruit. → [Manuel passerelle trackers et CRM](../handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) · [Manuel webhooks et passerelles d'automatisation](../handbooks/WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md) · [Manuel tri de boîte de réception et passerelle e-mail](../handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md) · [Manuel radar de dérive amont](../handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)
- **Versions, incidents SRE, profilage et support :** standardisez guides de publication et postmortems sans blâme, effectuez des audits SRE en lecture seule, profilez les chemins critiques avant toute réécriture et gérez des files de support publique/privée à deux niveaux. → [Manuel releases et postmortems](../handbooks/RELEASES_AND_POSTMORTEMS_HANDBOOK.md) · [Playbook de release](../RELEASE_PLAYBOOK.md) · [Manuel SRE et gestion d'incidents](../handbooks/SRE_AND_INCIDENT_OPS_HANDBOOK.md) · [Runbook incidents et reprise](../handbooks/INCIDENT_AND_RECOVERY_RUNBOOK.md) · [Manuel profilage et accélération des chemins critiques](../handbooks/HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md) · [Manuel plan de contrôle support communautaire](../handbooks/COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md)
- **Opérations métier, flottes de bots et équipes hors-code :** coordonnez pipelines CRM, prospection partenaires et flottes autonomes de bots sur des dépôts Git privés avec contrôles stricts des PII et des frontières. → [Manuel CRM, prospection et opérations](../handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Manuel flotte autonome de bots et opérations](../handbooks/AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md) · [Manuel bots externes et flux automatisés](../handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md)

[↑ Retour en haut](#table-des-matières)

---

## Domaine 9 — Recherche scientifique, AutoResearch et essaims Lean 4

- **Recherche scientifique et programmes théoriques :** suivez hypothèses, liens de raisonnement typés, alertes sur prémisses obsolètes et flux bibliographiques intégrés à arXiv et Zenodo. → [Manuel recherche et théorie](../handbooks/RESEARCH_AND_THEORY_HANDBOOK.md) · [Manuel OpenResearch et essaims scientifiques](../handbooks/OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md)
- **Optimisation autonome et cliquet AutoResearch :** exécutez des boucles d'optimisation par oracle mécanique sur des benchmarks ML, mathématiques et symboliques avec frontières gloutonnes ou faisceau et retour arrière automatique en cas de régression. → [Manuel expériences et AutoResearch](../handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)
- **Essaims de preuve Lean 4 à grande échelle :** coordonnez 5 à 100+ agents en parallèle prouvant des théorèmes Lean 4 sur des interfaces d'énoncés figées, avec DAGs de feuilles disjointes, élagage des branches mortes et audit de validité des axiomes. → [Manuel essaims de preuve Lean 4](../handbooks/LEAN_PROOF_SWARMS_HANDBOOK.md)

[↑ Retour en haut](#table-des-matières)

---

## Référence centrale et gouvernance

- **Commandes et architecture :** [Référence CLI](../CLI_REFERENCE.md) · [Carte d'architecture de la plateforme](../PLATFORM_ARCHITECTURE_MAP.md) · [Architecture](../ARCHITECTURE.md) · [Matrice comparative](../COMPARISON_MATRIX.md) · [Guide de style documentaire](../DOCS_STYLE_GUIDE.md)
- **Catalogues et contexte agent :** [Les 62 manuels opérationnels](../handbooks/README.md) · [FAQ (129 Q&R)](../FAQ.md) · [Vocabulaire](../VOCABULARY.md) · [`llms.txt`](../../llms.txt)
- **Licence, historique et contribution :** [Guide de licence](../LICENSING.md) · [Journal des modifications](../../CHANGELOG.md) · [Contribuer](../../CONTRIBUTING.md) · [CLA](../../CLA.md) · [Provenance](../../PROVENANCE.md) · [Sécurité](../../SECURITY.md)

[↑ Retour en haut](#table-des-matières)
