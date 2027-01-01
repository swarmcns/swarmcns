<!-- cns-i18n-source: CAPABILITIES.md -->
<!-- cns-i18n-source-sha256: 6c1062f95e47d616ac972594d8a76a09776e3494af8ac05f5a78bbfe5e44330b -->
# SwarmCNS™ Funktionsverzeichnis

> **🌐 Einstiegssprachen (8):** 🇺🇸 [English](../CAPABILITIES.md) · 🇨🇳 [简体中文](./CAPABILITIES.zh-CN.md) · 🇯🇵 [日本語](./CAPABILITIES.ja.md) · 🇰🇷 [한국어](./CAPABILITIES.ko.md) · 🇪🇸 [Español](./CAPABILITIES.es.md) · 🇧🇷 [Português](./CAPABILITIES.pt-BR.md) · 🇩🇪 **Deutsch** · 🇫🇷 [Français](./CAPABILITIES.fr.md)
>
> *Diese 8 Seiten bilden das mehrsprachige Funktionsverzeichnis — die interaktive **SwarmCNS Dashboard-UI** unterstützt **14 Sprachen** (inkl. Arabisch & Hebräisch RTL) unter **Einstellungen → Sprache**.*

SwarmCNS™ bleibt standardmäßig schlank: einfache Git-Dateien, atomare Aufgabensperren sowie null Cloud-Server oder Daemons. Jeder erweiterte Workflow, jede Skalierungsstufe und jedes spezialisierte Domänenmodul unten ist strikt optional, sodass Teams nur die Tiefe aktivieren, die sie wirklich brauchen.

Starte mit der [README](../../README.md) oder dem [Schnellstart](../../QUICKSTART.md), schlage zentrale Begriffe im [Glossar](../VOCABULARY.md) nach oder stöbere in den [FAQ (129 F&A)](../FAQ.md).

## Inhaltsverzeichnis

1. [Schnellwahl nach Betriebsmodus](#schnellwahl-nach-betriebsmodus)
2. [Bereich 1 — Einstieg & täglicher Kontext](#bereich-1--einstieg--täglicher-kontext)
3. [Bereich 2 — Multi-Agenten-Swarms, Worktrees & Team-Sync](#bereich-2--multi-agenten-swarms-worktrees--team-sync)
4. [Bereich 3 — Geteiltes Gedächtnis, Wissen & Problemlösung](#bereich-3--geteiltes-gedächtnis-wissen--problemlösung)
5. [Bereich 4 — Orchestrierung, Autonomie & Governance](#bereich-4--orchestrierung-autonomie--governance)
6. [Bereich 5 — Verifikation, Vertrauen, Sicherheit & Datenschutz](#bereich-5--verifikation-vertrauen-sicherheit--datenschutz)
7. [Bereich 6 — Transparenz, FinOps & menschliche Aufsicht](#bereich-6--transparenz-finops--menschliche-aufsicht)
8. [Bereich 7 — Skalierung, Speicher, Deployment & Erweiterbarkeit](#bereich-7--skalierung-speicher-deployment--erweiterbarkeit)
9. [Bereich 8 — Integrationen, Ökosystem & Betrieb](#bereich-8--integrationen-ökosystem--betrieb)
10. [Bereich 9 — Wissenschaftliche Forschung, AutoResearch & Lean 4 Beweis-Swarms](#bereich-9--wissenschaftliche-forschung-autoresearch--lean-4-beweis-swarms)
11. [Zentrale Referenz & Governance](#zentrale-referenz--governance)

---

## Schnellwahl nach Betriebsmodus

| Betriebsmodus | Typisches Setup | Für wen | Hier starten |
| :--- | :--- | :--- | :--- |
| **1. Lokal allein** | 1 IDE auf 1 Laptop | Einzelentwickler | [Bereich 1](#bereich-1--einstieg--täglicher-kontext) · [Bereich 3](#bereich-3--geteiltes-gedächtnis-wissen--problemlösung) · [Bereich 6](#bereich-6--transparenz-finops--menschliche-aufsicht) |
| **2. Multi-IDE auf einem Gerät** | Parallele Chats & IDEs auf 1 Repo | Power-Entwickler & Tech Leads | [Bereich 2](#bereich-2--multi-agenten-swarms-worktrees--team-sync) · [Bereich 4](#bereich-4--orchestrierung-autonomie--governance) · [Bereich 5](#bereich-5--verifikation-vertrauen-sicherheit--datenschutz) |
| **3. Multi-Gerät & verteilte Teams** | Teammitglieder & Laptops über Git | Entwicklerteams & OSS-Teams | [Bereich 2](#bereich-2--multi-agenten-swarms-worktrees--team-sync) · [Bereich 5](#bereich-5--verifikation-vertrauen-sicherheit--datenschutz) · [Bereich 8](#bereich-8--integrationen-ökosystem--betrieb) |
| **4. Remote 24/7 & Enterprise Cloud** | CI, Kubernetes & eigene Ziele | Regulierte Organisationen & Plattformteams | [Bereich 7](#bereich-7--skalierung-speicher-deployment--erweiterbarkeit) · [Bereich 8](#bereich-8--integrationen-ökosystem--betrieb) · [Bereich 9](#bereich-9--wissenschaftliche-forschung-autoresearch--lean-4-beweis-swarms) |

> **Enterprise- & Einkaufsübersicht**
>
> - **Standardmäßig Local-first:** null ausgehende Netzwerkaufrufe, null Cloud-Server und keine verpflichtenden Datenbanken oder API-Keys.
> - **Fair Source & kostenlos für den internen Unternehmenseinsatz:** Der Kern steht unter `FSL-1.1-Apache-2.0` (automatische Umwandlung in `Apache-2.0` nach 2 Jahren); IDE-Plugins, CI-Actions und Vorlagen nutzen `Apache-2.0` ([Lizenzierung](../LICENSING.md)).
> - **Plattformunterstützung:** nativ auf macOS und Linux; Windows wird für CLI- und Aufgabenplanungs-Workflows im Hintergrund unterstützt.
> - **Kommerzielle Lizenzen & Sicherheitskontakt:** Kontaktiere [support@swarmcns.ai](mailto:support@swarmcns.ai) für OEM-/Hosting-Lizenzen oder vertrauliche Sicherheitsmeldungen ([Sicherheit](../../SECURITY.md)).

[↑ Nach oben](#inhaltsverzeichnis)

---

## Bereich 1 — Einstieg & täglicher Kontext

- **Minimales Repo-Setup & risikofreier Test:** Verbinde jedes Git-Repository mit vier kleinen deklarativen Dateien und ohne eingebettetes Python — oder teste spurlos in einem Wegwerf-Ordner. → [Installationsanleitung](../INSTALLATION.md) · [Thin-Repo- & Swarm-Beitrittshandbuch](../handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [60-Sekunden-Testprompt](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md) · [Start-Prompt](../../instructions/GET_STARTED_PROMPT.md) · [Dry-Run-Prompt](../../instructions/DRY_RUN_PROMPT.md)
- **Bestehende Repos übernehmen & tägliche Routinen:** Binde aktive Codebasen ein, ohne bestehende Dokumente oder Roadmaps umzubenennen, gestützt auf bewährte Scoping-, Datenschutz- und Review-Checklisten. → [Handbuch: Bestehende Repos übernehmen](../handbooks/ADOPTING_EXISTING_REPO_HANDBOOK.md) · [Best-Practices-Handbuch](../handbooks/CNS_BEST_PRACTICES_HANDBOOK.md) · [Benutzerhandbuch](../USER_GUIDE.md)
- **Sofortiger Human Recap & risikokennzeichnete Entscheidungsbriefs:** Lade den Projektkontext in unter 15 Sekunden über einen prägnanten 5-Abschnitte-Brief neu — samt Auswirkungsmarkierungen bei heiklen Entscheidungen und schneller lokaler Suche über Sitzungen hinweg. → [Handbuch: Human Recap & Anti-YOLO-Briefs](../handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md)
- **End-to-End-Starterrezepte:** Folge praxiserprobten Abläufen aus schnellem Setup, parallelen Worktrees, Fehler-Rollback, PR-Nachweisen und Build-Replays. → [Power-Workflows-Handbuch](../handbooks/POWER_WORKFLOWS_HANDBOOK.md)

[↑ Nach oben](#inhaltsverzeichnis)

---

## Bereich 2 — Multi-Agenten-Swarms, Worktrees & Team-Sync

- **Multi-IDE-Teams auf einer Maschine:** Koordiniere Claude Code, Codex, Antigravity, Cursor und Gemini CLI gleichzeitig mit atomaren Dateisperren, Live-Übergabeboards und Stillstandserkennung. → [Lokales Metaswarm-Handbuch](../handbooks/LOCAL_METASWARM_HANDBOOK.md)
- **Verknüpfte Git-Worktrees & Rollback-Notizen:** Isoliere parallele Branches sauber in verknüpften Worktrees, setze fehlgeschlagene Versuche ohne Historienverlust zurück und hinterlasse strukturierte Notizen gegen Sackgassen. → [Worktree- & Rewind-Handbuch](../handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)
- **Best-of-N-Worktree-Rennen & Merge-Sicherheit:** Starte konkurrierende Implementierungskandidaten vom selben Snapshot auf isolierten lokalen Ports, prüfe Merges auf versteckte Regressionen und integriere Herdr. → [Worktree-Rennen- & Herdr-Handbuch](../handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)
- **Multi-Geräte-Sync & verteilte Teamverwaltung:** Synchronisiere Boards und Locks ohne zentralen Server über versteckte Git-Refs, lade Teammitglieder mit ablaufenden Links ein und veröffentliche PII-freie Fortschrittsportale. → [Multi-User-Metaswarm-Admin-Handbuch](../handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md) · [Community-Swarm-Portal-Handbuch](../handbooks/COMMUNITY_SWARM_PORTAL_HANDBOOK.md)
- **Programm- & Multi-Repo-Aufsicht:** Überwache parallele oder verkettete Swarms, setze monotone Sicherheitsgrenzen teamübergreifend durch und koordiniere Multi-Repo-Flotten ohne Laufzeitkonflikte. → [Programm-Orchestrator-Handbuch](../handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md) · [Master-Orchestrator-Handbuch](../handbooks/METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md) · [Selbstorganisation, Hooks & Aufmerksamkeit](../handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md)

[↑ Nach oben](#inhaltsverzeichnis)

---

## Bereich 3 — Geteiltes Gedächtnis, Wissen & Problemlösung

- **Git-native Wissensfabrik:** Speichere Team-Skills, Fachnotizen und Governance-Entscheidungen in versioniertem Markdown direkt verknüpft mit dem zugehörigen Code — samt schonenden Aktualitätshinweisen. → [Wissensfabrik-Handbuch](../handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Wissensbasis & Nicht-Code-Handbuch](../handbooks/KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md)
- **Hybride lokale Suche & reaktive Trigger:** Durchsuche frühere Entscheidungen, ausgelieferte Karten und Sitzungen lokal mit datenschutzgetrenntem Graph-Recall, bewerte kostenfreie Aufweck-Trigger und vergleiche Rollen-Stacks per Bake-Off-Scorecard. → [Recall-, Trigger- & Bake-Off-Handbuch](../handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)
- **Durchbruch-Ideenfindung & strukturierte Design-Reviews:** Löse Blockaden mit divergenter Ideenfindung, Gegenbeispielsuche und Multi-Kritiker-Reviews für UI-, API- oder System-Redesigns. → [Breakthrough-Discovery-Handbuch](../handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md) · [Handbuch für rigorose Designmethodik](../handbooks/RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md)

[↑ Nach oben](#inhaltsverzeichnis)

---

## Bereich 4 — Orchestrierung, Autonomie & Governance

- **Kombinierbare Workflows, Teams, Personas & Review-Gremien:** Lege schreibgeschützte Experten-Personas, benannte Agententeams mit menschlichen Sitzen, mehrstufige dialektische Gremien und reine YAML-Workflows über den schlanken Kern. → [Workflows, Teams, Personas & Panels](../handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Vorlagen, Blueprints & Decks](../handbooks/TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md)
- **Autopilot, Sicherheitskern & menschliche KI-Verfassung:** Steigere dich sicher vom manuellen Solomodus zu begrenzter Multi-Wave-Automatisierung — geschützt durch eine menschliche Verfassung, Budgetsteuerung, reaktive Reflexe, kausales Entscheidungs-Rollback und einen 5-Sekunden-Kill-Switch. → [Handbuch: Autonomer Projektlebenszyklus](../handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Autopilot-, Reflex- & ACP-Handbuch](../handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md)
- **Adaptive Orchestrierung & leichte Agenten-Bursts:** Justiere Aufwand und Prozessgrad automatisch, führe Dry-Run-basierte Kleinmodell-Bursts hinter Quarantäne-Tags aus, beruhige laute Boards mit YAML-Topologien und halte lokale KV-Caches warm. → [Adaptive Orchestrierung & Metakognition](../handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [Micro-Swarms, Topologie & Cache-Affinität](../handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md)
- **Kalibrierte Entscheidungen & Regelhygiene:** Kombiniere deterministische harte Gates mit optionalen semantischen Schattenprüfungen ohne Ausgabetokens und prüfe Repo- und persönliche Regeln vorab auf Vorrangkonflikte. → [Calibrated Decisions SPI Handbuch](../handbooks/CALIBRATED_DECISIONS_SPI_HANDBOOK.md) · [Regeln & Konflikt-Linter](../handbooks/RULES_AND_CONFLICT_LINTER_HANDBOOK.md)

[↑ Nach oben](#inhaltsverzeichnis)

---

## Bereich 5 — Verifikation, Vertrauen, Sicherheit & Datenschutz

- **Kryptografische PR-Nachweise & Cross-Model-Prüfung:** Binde erledigte Arbeit an SHA-256-Testbelege für die eigenen Dateien, blockiere ungeprüfte PRs in der CI und erzwinge unabhängige Modellfamilien, damit kein Modell seine eigenen Änderungen bewertet. → [PR-Nachweispakete & Vertrauen](../handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Cross-Model-Verifikation & Skeptiker](../handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)
- **Blind-Review, Aktionsfreigaben & Zugangsdatentrennung:** Entferne verzerrende Narrative in Reviews, sichere heikle Aktionen hinter standardmäßig verweigerten Einmalfreigaben und isoliere API-Schlüssel in einem Loopback-Proxy. → [Blind-Review & Aktionsrichtlinien](../handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)
- **Qualitäts-Gates, Remote-Leases & Fork-Sicherheit:** Ergänze optionale Plan- und QA-Gates, isolierte Nur-Lese-Reviewer-Sandboxes, maschinenübergreifende Git-Leases und sichere Abläufe für externe Mitwirkende. → [Qualitäts-Gates, Remote-Leases & Fork-Modus](../handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)
- **Formale Absicherung & Sicherheitsmodell:** Sichere zentrale Sperr-, Datenschutz-, Budget- und Routing-Invarianten mit 132 aus dem Live-Code exportierten Beweismodulen in Lean 4, 30 TLA+-Nebenläufigkeitsmodellen, statischen CI-Ratchets und klaren Berechtigungsgrenzen. → [Handbuch: Formale Verifikation](../handbooks/FORMAL_VERIFICATION_HANDBOOK.md) · [Verifikation & Beweise](../VERIFICATION.md) · [Sicherheitsmodell](../../SECURITY.md) · [Agentenberechtigungen](../AGENT_PERMISSIONS.md)

[↑ Nach oben](#inhaltsverzeichnis)

---

## Bereich 6 — Transparenz, FinOps & menschliche Aufsicht

- **Zero-CDN-Dashboard in 14 Sprachen & Missionslinsen:** Überwache Arbeit lokal im Browser mit Live-Fortschrittskarten, Abhängigkeits- und Wissensgraphen, RTL-Unterstützung für Arabisch und Hebräisch sowie domänenspezifischen Beweis- oder Experimentlinsen. → [Dashboard-Tour](../DASHBOARD_TOUR.md) · [Missionslinsen & View-Plugins](../handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)
- **Terminal-Leitstand & empirisches FinOps:** Beobachte aktive Flotten im Terminal, miss reale Kosten pro verifizierter Karte je Anbieter, vergleiche Cache-Trefferquoten und route Aufgaben mit harten USD-Obergrenzen über 12 Modellanbieter. → [Terminal-Leitstand & FinOps](../handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Modell-Routing & API-Keys](../handbooks/MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)
- **Demo-Showcase, Kollisionslabor & kostenloses Testlabor:** Erkunde ein realistisches synthetisches 16-Epic-Projekt, starte Multiprozess-Stresstests für Lock-Kollisionen und führe 35 deterministische Offline-Szenarien ohne Tokenkosten aus. → [Demo- & Kollisionslabor-Handbuch](../handbooks/DEMO_AND_COLLISION_LAB_HANDBOOK.md) · [Erweitertes Testlabor](../../examples/advanced-test-lab/README.md)

[↑ Nach oben](#inhaltsverzeichnis)

---

## Bereich 7 — Skalierung, Speicher, Deployment & Erweiterbarkeit

- **Stufenweise Skalierung (1 → 10.000+ Agenten):** Beginne mit einfachem Git-Markdown ohne Daemon-Overhead und aktiviere bei Bedarf indizierte lokale Pools, Shared-Memory-Blackboards, spekulative Merge-Trains und föderierte Multi-Pod-Spiegel. → [Hyperscale-Swarms-Handbuch](../handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)
- **Austauschbarer Speicher & Multi-Silo-Isolation:** Hänge Begleit-Git-Repos ein, nutze lokales SQLite oder eigene Speicher-Backends — mit strikter Trennung öffentlicher und privater Bereiche über CLI, UI, Suche und MCP. → [Storage Substrate SPI Handbuch](../handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)
- **Cloud-Worker, Sandboxes & OS-Hintergrunddienste:** Führe Remote-Coding-Agenten sowie elastische Docker- oder GPU-Worker in gehärteten OCI-Containern aus und aktiviere optionale Hintergrunddienste unter macOS, Linux oder Windows. → [Cloud-Worker- & Sandbox-Handbuch](../handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [Hintergrunddienste & Autostart](../handbooks/BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md)
- **Portables Kubernetes & steckbare Deployment-Ziele:** Deploye in jeden Standard-Kubernetes-Cluster innerhalb eines einzigen Namespace mit schreibgeschützten Secret-Mounts oder schreibe einen kompakten Adapter für Docker, Railway, Fly.io, Modal, E2B oder Cloudflare. → [DeployTarget SPI](../DEPLOY_TARGET_SPI.md) · [Kubernetes-Deployment-Handbuch](../handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)
- **Eigene Module & externe Plugins:** Erweitere SwarmCNS über optionale Fachmodule oder installierbare Python-Entry-Point-Plugins (Plugin SPI 1.5) mit eigenen CLI-Befehlen, begrenzten MCP-Tools und Dashboard-Tabs ohne Kernänderungen. → [Plugin SPI & externe Erweiterungen](../handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [Entwicklung eigener Module](../handbooks/CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) · [Übersicht optionaler Module](../../modules/README.md)

[↑ Nach oben](#inhaltsverzeichnis)

---

## Bereich 8 — Integrationen, Ökosystem & Betrieb

- **MCP, A2A, ACP & offizielle IDE-Plugins:** Verbinde über 16 Coding-Clients und 9 Agenten-Frameworks über 97 MCP-Tools in 8 Minimal-Rechte-Profilen, Loopback-A2A, ACP sowie konfliktfreie IDE-Plugins mit 19 On-Demand-Skills. → [Chief-of-Staff-MCP-Handbuch](../handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [A2A & universelle Interoperabilität](../handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) · [IDE-Plugins & GitHub-Bridge](../handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) · [Agenten-Framework-Adapter](../../examples/integrations/agent-frameworks/README.md)
- **SwarmCNS Hub & offene Swarm-Duelle:** Veröffentliche oder betrete öffentliche Gemeinschafts-Swarms, miss Bots in verifizierten Swarm Duels und melde Ranglisten ausschließlich über Fork-sicheres OIDC und Sigstore-Attestierungen. → [SwarmCNS Hub & Duelle](../handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)
- **Tracker, Webhooks, Quarantäne-Eingang & Drift-Monitoring:** Importiere gefilterte Tickets aus Jira, Linear, Trello, Notion oder Observability-Exporten; sende signierte Warnungen; isoliere E-Mail- und Social-Meldungen; und überwache Upstream-CLI- oder SDK-Änderungen ohne Rauschen. → [Tracker- & CRM-Bridge](../handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) · [Webhooks & Automatisierungsbrücken](../handbooks/WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md) · [Posteingangs-Triage & E-Mail-Bridge](../handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md) · [Upstream-Drift-Radar](../handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)
- **Releases, SRE-Störungen, Profiling & Support-Betrieb:** Standardisiere Release-Playbooks und schuldfreie Postmortems, führe schreibgeschützte SRE-Prüfungen durch, profiliere Hot-Paths vor Umschreibungen und betreibe zweistufige öffentliche/private Support-Queues. → [Releases & Postmortems](../handbooks/RELEASES_AND_POSTMORTEMS_HANDBOOK.md) · [Release-Playbook](../RELEASE_PLAYBOOK.md) · [SRE- & Incident-Betrieb](../handbooks/SRE_AND_INCIDENT_OPS_HANDBOOK.md) · [Incident- & Recovery-Runbook](../handbooks/INCIDENT_AND_RECOVERY_RUNBOOK.md) · [Hot-Path-Profiling & Beschleunigung](../handbooks/HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md) · [Community-Support-Steuerebene](../handbooks/COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md)
- **Geschäftsabläufe, Bot-Flotten & Nicht-Code-Teams:** Koordiniere CRM-Pipelines, Partner-Outreach und autonome Bot-Flotten in privaten Git-Repos mit strengen PII- und Bereichsgrenzen. → [CRM, Outreach & Betrieb](../handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Autonome Bot-Flotte & Unternehmensbetrieb](../handbooks/AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md) · [Externe Bots & automatisierte Ströme](../handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md)

[↑ Nach oben](#inhaltsverzeichnis)

---

## Bereich 9 — Wissenschaftliche Forschung, AutoResearch & Lean 4 Beweis-Swarms

- **Wissenschaftliche Forschung & Theorieprogramme:** Verfolge Hypothesen, typisierte Begründungsverknüpfungen, Warnungen zu veralteten Annahmen und Literatur-Pipelines mit arXiv- und Zenodo-Anbindung. → [Forschungs- & Theoriehandbuch](../handbooks/RESEARCH_AND_THEORY_HANDBOOK.md) · [OpenResearch & wissenschaftliche Swarms](../handbooks/OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md)
- **Autonome Optimierung & AutoResearch-Ratchets:** Betreibe mechanisch geprüfte Optimierungsschleifen für ML-, Mathematik- und Symbol-Benchmarks mit Greedy-/Beam-Strategien und automatischem Regressions-Rollback. → [Experimente- & AutoResearch-Handbuch](../handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)
- **Großskalige Lean 4 Beweis-Swarms:** Koordiniere 5–100+ parallele Agenten, die Theoreme in Lean 4 gegen eingefrorene Aussagenschnittstellen beweisen — mit disjunkten Blatt-DAGs, Pruning toter Zweige und Axiom-Korrektheitsprüfungen. → [Lean 4 Beweis-Swarms-Handbuch](../handbooks/LEAN_PROOF_SWARMS_HANDBOOK.md)

[↑ Nach oben](#inhaltsverzeichnis)

---

## Zentrale Referenz & Governance

- **Befehle & Architektur:** [CLI-Referenz](../CLI_REFERENCE.md) · [Plattform-Architekturkarte](../PLATFORM_ARCHITECTURE_MAP.md) · [Architektur](../ARCHITECTURE.md) · [Vergleichsmatrix](../COMPARISON_MATRIX.md) · [Dokumentations-Styleguide](../DOCS_STYLE_GUIDE.md)
- **Kataloge & Agentenkontext:** [Alle 62 Betriebshandbücher](../handbooks/README.md) · [FAQ (129 F&A)](../FAQ.md) · [Glossar](../VOCABULARY.md) · [`llms.txt`](../../llms.txt)
- **Lizenzierung, Historie & Mitwirken:** [Lizenzleitfaden](../LICENSING.md) · [Changelog](../../CHANGELOG.md) · [Mitwirken](../../CONTRIBUTING.md) · [CLA](../../CLA.md) · [Herkunft](../../PROVENANCE.md) · [Sicherheit](../../SECURITY.md)

[↑ Nach oben](#inhaltsverzeichnis)
