<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: f0197988d4a335bf241c06219f27a822a63c9e181df1af3d3fb3dabb922885ae -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — Das zentrale Nervensystem für KI-Coding-Agenten](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): Fair-Source-, Git-natives zentrales Nervensystem für KI-Agenten

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/swarmcns)](https://pypi.org/project/swarmcns/)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)
[![Verified by SwarmCNS](https://github.com/swarmcns/swarmcns/actions/workflows/cns-pr-proof.yml/badge.svg)](https://github.com/swarmcns/swarmcns)
[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)

Sag einfach *"card this in your CNS"* in einem beliebigen KI-Agenten — **SwarmCNS™ (`CNS`)** (`pip install swarmcns`, CLI: `cns` / `swarmcns`) verbindet die KI-Agenten und Coding-Tools, für die du bereits bezahlst, über Chats, IDEs, Geräte und Teams hinweg in einfachen Git-Dateien — für Softwareentwicklung, wissenschaftliche Forschung, Unternehmensabläufe, CRM und Wissensmanagement. Deine Modelle und IDEs sind die **Gehirne**; SwarmCNS ist das **zentrale Nervensystem**, das sie verbindet — mit gemeinsamem **Gedächtnis**, Live-**Koordination**, `$0`-**Sicherheits-Leitplanken** und optionaler **Autopilot-Orchestrierung**, ganz ohne Cloud-Server, ohne Datenbank und ohne verpflichtende API-Keys.

[Schnellstart](QUICKSTART.de.md) · [Installation & Plugins](../../docs/INSTALLATION.md) · [CLI-Referenz](../../docs/CLI_REFERENCE.md) · [Dashboard-Tour](../../docs/DASHBOARD_TOUR.md) · [Plattform-Karte](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [Vergleichsmatrix](../../docs/COMPARISON_MATRIX.md) · [Handbücher (52 Leitfäden)](../../docs/handbooks/README.md) · [FAQ (116 F&A)](../../docs/FAQ.md) · [Sicherheit](../../SECURITY.md) · [Verifikation](../../docs/VERIFICATION.md)

**Folge uns auf X:** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Star, Anmeldung & Updates:** **[Star auf GitHub](https://github.com/swarmcns/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)** ([Ankündigungs-Atom](https://updates.swarmcns.ai/feed.atom) · [Release-Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions))

*Sprachen: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](README.zh-CN.md) · 🇯🇵 [日本語](README.ja.md) · 🇰🇷 [한국어](README.ko.md) · 🇪🇸 [Español](README.es.md) · 🇧🇷 [Português](README.pt-BR.md) · 🇩🇪 **Deutsch** · 🇫🇷 [Français](README.fr.md)* *(Dashboard-UI unterstützt **15 Sprachen** inkl. Arabisch & Hebräisch RTL)*

*KI-Coding-Agenten: Lest [`llms.txt`](../../llms.txt) für eine vollständige Plattformübersicht in einem Zug.*

---

## Live-Dashboard & Visuelle Tour

Starte das lokale Dashboard ohne CDN (`cns ui` oder `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766` für das mitgelieferte **Demo Project**):

![SwarmCNS Live-Dashboard-Übersicht](../../docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-kanban.png" alt="Kanban & Kartenaktionen">
      <br><b>Kanban &amp; Kartenaktionen</b> — Per Drag-and-Drop priorisierbare Warteschlangen, Dateibereichs-Sperren und Live-Kartenaktionen.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-board.png" alt="Multi-IDE-Metaswarm-Board & Präsenz">
      <br><b>Multi-IDE-Metaswarm-Board &amp; Präsenz</b> — Live-Multi-IDE-Sitzungen, Reservierungen und strukturierte Übergaben in Threads.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-autopilot.png" alt="Optionaler Autopilot & Kill-Switch">
      <br><b>Optionaler Autopilot &amp; Kill-Switch</b> — Begrenzte autonome Wellen, Budgetbänder und globaler Stopp in <code>&lt;= 5s</code>.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="Wissensgraph & GraphRAG-Abruf">
      <br><b>Wissensgraph &amp; GraphRAG-Abruf</b> — Interaktiver Graph, der Entscheidungen, Dokumente und Code verknüpft.
    </td>
  </tr>
</table>

Weitere 20+ Screenshots und Multi-Window-Rundgänge findest du in der **[Dashboard-Tour (`docs/DASHBOARD_TOUR.md`)](../../docs/DASHBOARD_TOUR.md)**.

---

## Warum es SwarmCNS gibt

Eingebaute Agenten-Swarms in Claude Code, Codex, Antigravity und Cursor sind flüchtig und in einem einzigen Chat gefangen. Wie ein biologisches **zentrales Nervensystem** verbindet SwarmCNS jeden Agenten und jedes Tool über vier Schichten — **Gemeinsames Gedächtnis** (Git-versionierte Arbeit, Entscheidungen und lokaler GraphRAG-Abruf), **Lebende Nerven** (Multi-IDE-Koordination, Dateisperren und Aufnahme externer Bots), **`$0`-Sicherheitsreflexe** (menschlich kontrollierte Regeln, Hänger-Sicherungen und ein `<= 5s`-Kill-Switch) und **Optionale Orchestrierung** (Teams, Panels und Autopilot genau dann, wenn du sie brauchst).

Zusammen lösen sie die sieben zentralen Probleme bei der Arbeit mit mehreren Agenten:

- **Kontextverlust & Sitzungsamnesie:** Chat-Resets löschen Entscheidungen und Verlauf — SwarmCNS hält Entscheidungen, Arbeitshistorie und lokalen GraphRAG-Abruf direkt in Git, sodass neue Sitzungen ohne erneutes Erklären anknüpfen.
- **Kollidierende Agenten & Branch-Drift:** Parallele Sitzungen überschreiben stillschweigend die Dateien der anderen — atomare Kartenübernahmen, Dateibesitz-Sperren und isolierte Git-Worktrees verhindern Kollisionen vor dem Merge-Konflikt.
- **„Fake done“-Behauptungen:** Agenten melden Erfolg, ohne Tests auszuführen — SwarmCNS bindet abgeschlossene Arbeit an manipulationssichere Test-Belege, blinde Holdout-Prüfungen und optionales Cross-Model-Review.
- **Ausufernde Kosten & stille Schleifen:** Unbeaufsichtigte Agenten verbrennen Tokens mit wiederholten fehlerhaften Änderungen — Retry-Sicherungen, Ausgabenlimits und Stall-Watchdogs stoppen Verschwendung automatisch.
- **Cloud- & Anbieter-Bindung:** Gehostete Fabriken sperren deinen Arbeitsstand hinter SaaS-Abos — SwarmCNS läuft lokal in einfachen Git-Dateien ohne Cloud-Server, Datenbank oder verpflichtende API-Keys.
- **Blinde externe Bots:** E-Mail-, Social-, CRM- und Support-Bots arbeiten ohne gemeinsamen Kontext — SwarmCNS leitet externe Eingänge in isolierte Triage-Ströme mit sauberen Übergaben.
- **Fehlende menschliche Leitplanken:** Autonome Tools brauchen harte Grenzen — SwarmCNS erzwingt eine menschlich kontrollierte KI-Verfassung, strikte lokale Datenschutzgrenzen und einen globalen `<= 5s`-Kill-Switch.

Vergleiche SwarmCNS direkt mit gehosteten Fabriken, Harnesses und Frameworks in der **[Vergleichsmatrix (`docs/COMPARISON_MATRIX.md`)](../../docs/COMPARISON_MATRIX.md)**.

---

## Bahnbrechende Fähigkeiten

- **Thin-Repo (Repo-as-Carrier), Auto-`refs/cns/*`-Sync & Zero-Diff-`cns join`:** Verbinde jedes Git-Repository mit `<80` Zeilen deklarativer Apache-2.0-Dateien und null eingebettetem Python (`--vendor` bleibt für Air-Gapped-Repos optional). Automatischer `refs/cns/*`-Sync über mehrere Rechner koordiniert Dateisperren und Live-Boards mit schreibgeschütztem Fork-Fallback; `cns join` (mit Einwilligung) bindet einen zweiten Laptop ohne Diff an verfolgten Dateien ein ([Handbuch Thin-Repo & Swarm Join](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)).
- **Multi-IDE-Metaswarms über Geräte & Teams (in einfachem Git):** Lass Claude Code, Codex, Antigravity, Cursor, Gemini CLI und OpenClaw gemeinsam laufen — auf einem Laptop, über mehrere Rechner oder in einem verteilten Team — ganz ohne Cloud-Server oder Datenbank. Ambient-Peer-Erkennung, `<200ms`-Preflight-Kohärenzprüfungen, Dateibesitz-Sperren, verknüpfte Git-Worktrees und signierte Git-Refs halten parallele Agenten ohne Merge-Konflikte abgestimmt ([Handbuch für lokale Metaswarms](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Multi-User-Admin-Handbuch](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)).
- **Kryptografische PR-Verifikation (`Verified by SwarmCNS`) & Cross-Model-Review:** Schluss mit „Fake done“ und abgenickten KI-Pull-Requests. Jede abgeschlossene Aufgabe trägt einen manipulationssicheren SHA-256-Testbeleg, der exakt an die bearbeiteten Dateien gebunden ist, optionales Cross-Model-Review (`Writer != Auditor`), damit kein Modell seinen eigenen Code bewertet, blinde Holdout-Prüfungen sowie eine 5-zeilige GitHub Action, die unverifizierte oder ausufernde PRs vor dem Merge blockiert ([Handbuch für PR-Proof & Vertrauen](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Cross-Model-Verifikations-Handbuch](../../docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)).
- **Zeitreise-Rewind, Negatives Gedächtnis & Kausales Entscheidungs-Rollback:** Erhole dich sauber, wenn ein Agent feststeckt oder eine Architekturentscheidung sich als falsch erweist. `cns rewind` setzt fehlgeschlagene Versuche zurück und speichert strukturiertes „Negatives Gedächtnis“, damit der nächste Agent denselben Fehler nicht wiederholt, und kausales Entscheidungs-Rollback macht abhängige Arbeit sicher rückgängig, ohne menschliche Commits zu überschreiben ([Worktree- & `cns rewind`-Handbuch](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [Handbuch zum autonomen Projektlebenszyklus](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).
- **Kostenloses Git-Gedächtnis, Hebb’scher GraphRAG-Abruf & Aktualitätsprüfungen:** Verliere nie wieder Architekturkontext bei einem Chat-Reset. SwarmCNS versioniert Entscheidungen, Specs und Teamwissen direkt in Git, indiziert sie lokal mit selbstverstärkendem Hebb’schem GraphRAG-Abruf (`cns recall`), der lernt, welche Lösungen und Designpfade sich wirklich bewähren, und prüft per `cns resolve`, ob exportierte Dokumente noch durch aktuelle Entscheidungen gedeckt sind — ganz ohne Vektor-DB-Gebühren (live mit Kantenstärke-Wärmekarte unter Dashboard **Graphs → Hebbian Memory** visualisierbar) ([Knowledge-Factory-Handbuch](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Dashboard-Tour](../../docs/DASHBOARD_TOUR.md)).
- **Verlustfreies Follow-On-Ledger & Multi-Stream-Hintergrundketten:** Verliere keine Folgeaufgaben und offenen Entscheidungen mehr im Chat-Verlauf. SwarmCNS sammelt und verfolgt dauerhafte Follow-Ons automatisch über Chats, Dashboard, MCP und Autopilot hinweg (`cns followon`), und ein einzelner Orchestrator führt sequenzielle Multi-Stream-Hintergrundketten (`cns chain`) ohne manuelles Prompt-Babysitting aus ([Handbuch zum autonomen Projektlebenszyklus](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Program-Orchestrator-Handbuch](../../docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)).
- **Konstitutioneller Autopilot, komponierbare Workflows, Teams & dialektische Panels (Opt-in):** Nutze beim Solo-Coding leichte Git-Karten ohne Overhead und aktiviere autonome Orchestrierung erst, wenn du sie brauchst. Steige nahtlos auf begrenzten Multi-Wave-Autopilot (selbstheilende Retry-Schleifen, Ausgabenlimits, `$0`-Self-Housekeeping und menschlich kontrollierte KI-Verfassung) um — ergänzt durch wiederverwendbare Pure-YAML-Workflows, Spezialistenteams mit menschlichen Sitzen und mehrstufige dialektische Review-Panels, die schwierige Design- oder Debugging-Blockaden lösen ([Handbuch für Workflows, Teams & Panels](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Handbuch für bahnbrechende Entdeckung](../../docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)).
- **Austauschbare Speicher-Backends & Multi-Silo-Isolation:** Starte mit einfachem Git-Markdown ohne Einrichtung oder binde externe Begleit-Repos, lokale SQLite-Datenbanken oder eigene Speicher-Plugins an, wenn Teams strikte Datengrenzen benötigen. Öffentliche Roadmaps, private Gründer-Notizen und Abteilungssilos koexistieren sauber in einem Workspace — mit automatischer Sichtbarkeits-Isolation über CLI, Dashboard, Suche und MCP, damit vertrauliche Daten niemals abfließen ([Speichersubstrat-Leitfaden](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)).
- **Mathematisch verifizierte Leitplanken & `$0`-Stresstest-Sim-Lab:** Die meisten Agenten-Tools verlassen sich für Sicherheit auf Prompts; SwarmCNS erzwingt Sicherheit mechanisch. Kritische Sperren, Datenschutzgrenzen und Budget-Stopps sind durch maschinell geprüfte Lean-4-Beweise, TLA+-Nebenläufigkeitsmodelle und ein integriertes `$0`-Digital-Twin-Sim-Lab abgesichert — stresstestet mit 20–50 gleichzeitigen Agenten ohne verlorene Übernahmen, ohne beschädigten Zustand und mit `<= 5s`-Kill-Switch ([Verifikation & Beweise](../../docs/VERIFICATION.md) · [Handbuch für formale Verifikation](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)).
- **Empirisches FinOps, Role-Stack-Bake-Offs & rauschfreies Upstream-Drift-Radar:** Erkenne, welche Modelle tatsächlich Mehrwert liefern, statt zu raten. Vergleiche Modelle anhand realer Kosten pro verifizierter Karte (inkl. Prompt-Cache-Trefferquote und Nacharbeits-Tracking), fahre direkte Role-Stack-Bake-Offs (`cns bakeoff`), route Aufgaben über 12 LLM-Anbieter mit harten USD-Limits und aktiviere optional die rauschfreie Überwachung auf Breaking Changes bei CLIs, Protokollen oder SDKs (`cns upstream`) ([Control-Room- & FinOps-Handbuch](../../docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Upstream-Drift-Radar-Handbuch](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **Über Coding hinaus — Company Ops, Wissensdatenbanken, Bot-Flotten & Forschungs-Swarms:** SwarmCNS funktioniert auch in Nicht-Code-Repositories. Betreibe CRM-Pipelines, E-Mail- und Support-Triage, Social-/Community-Monitore, persönliche oder betriebliche Wissensdatenbanken sowie standardmäßig im Dry-Run laufende OpenAPI-Tools in isolierten Streams — oder aktiviere optionale Module für Lean-4-Beweis-Swarms, AutoResearch-Experiment-Ratchets und strukturiertes Theorie-Tracking ([Handbuch für externe Bots](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [CRM- & Business-Ops-Handbuch](../../docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Handbuch für Experimente & AutoResearch](../../docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)).
- **14-sprachiges Offline-Dashboard, Terminal-Kontrollraum & natives MCP/ACP:** Überwache deine gesamte Flotte in einem schnellen, lokalen Dashboard ohne CDN (14 Sprachen inkl. Arabisch & Hebräisch RTL, Kanban, Subway-Map, Wissensgraph und Live-Konfliktlöser) oder im Terminal-Kontrollraum (`cns top`), und binde jede IDE oder jedes Agenten-Framework über Least-Privilege-MCP und -ACP an ([Dashboard-Tour](../../docs/DASHBOARD_TOUR.md) · [Chief-of-Staff-MCP-Handbuch](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)).
- **Local-First-Datenschutz, Zero-Trust-Sandboxing & Fair-Source-Freiheit:** Von Tag eins an für reale Produktions- und kommerzielle Repositories gebaut. Vier Datenschutz-Stufen halten interne Strategie, PII und Geheimnisse aus öffentlichem Git fern; nicht vertrauenswürdige Mitwirkende laufen in gehärteten OCI-Sandboxen; und Fair Source (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge) hält SwarmCNS **intern 100 % kostenlos**, vom Solo-Entwickler bis zum Großunternehmen ([SECURITY.md](../../SECURITY.md) · [Verständlicher Lizenzleitfaden](../../docs/LICENSING.md)).

---

## Schnellstart (60 Sekunden)

Erfordert **Git** und **Python 3.10+** (`PyYAML`) unter macOS oder Linux.

```sh
# 1. SwarmCNS-CLI & MCP-Server über PyPI installieren
pip install swarmcns

# 2. Thin-Repo-Init (<80 Zeilen, null eingebettetes Python; --vendor für Air-Gapped-Repos)
cns init --repo .

# 3. Epic anlegen, Arbeitskarte erstellen, übernehmen, mit echten Tests verifizieren und freigeben
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "Core App"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Implement auth"
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/auth.py
cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q
cns release S1-01 --agent agent-1 --status done --note "Verified tests" --epic specs/EPIC_001_APP

# 4. Zweiter Laptop: mit Einwilligung & ohne Diff beitreten (Auto-refs/cns/*-Sync + Fork-Lesemodus)
cns join
cns board tail

# 5. Lokales Live-Dashboard öffnen (nur Loopback 127.0.0.1)
cns ui
```

Oder füge den **[Einstiegs-Prompt](../../instructions/GET_STARTED_PROMPT.md)** in einen beliebigen Coding-Agenten ein (oder teste zuerst auf einer isolierten Kopie mit dem **[Dry-Run-Prompt](../../instructions/DRY_RUN_PROMPT.md)**). Siehe **[QUICKSTART.de.md](QUICKSTART.de.md)** und **[docs/INSTALLATION.md](../../docs/INSTALLATION.md)** für vollständige Einrichtung, IDE-Plugins und sichere Upgrades.

**Funktioniert mit:** Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Cognition Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Block Goose · Sourcegraph Amp · VS Code / GitHub Copilot · Claude Desktop · Nous Research Hermes · LangGraph · CrewAI · Google ADK · OpenAI Agents SDK · PydanticAI · sowie jedem MCP- oder ACP-Client.

---

## Einsatzmöglichkeiten von SwarmCNS

**Schlanker Kern als Standard** — starte mit einfachen Git-Karten und aktiviere Cross-Model-Review, Spezialistenteams, Workflows oder Autopilot erst, wenn dein Projekt sie benötigt:

- **Solo-Entwickler:** Halte Entscheidungen, Arbeitshistorie, verknüpfte Worktrees und das Negative Gedächtnis von `cns rewind` in Git, damit Solo-Sitzungen bei Chat-Resets keinen Kontext verlieren ([Benutzerhandbuch](../../docs/USER_GUIDE.md) · [Worktree- & `cns rewind`-Handbuch](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)).
- **Multi-IDE-Metaswarm:** Arbeite mit mehreren Coding-IDEs und parallelen Chats auf einem Repository — mit atomaren Dateisperren, Live-Übergabe-Boards und Zero-Trust-Sandboxing ([Handbuch für lokale Metaswarms](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Sicherheitsmodell](../../SECURITY.md)).
- **Teams, Workflows & Review-Panels (Opt-in):** Ergänze fertige Agenten-Teams, schreibgeschützte Spezialisten-Personas, mehrstufige dialektische Review-Panels und wiederverwendbare Pure-YAML-Workflows ([Handbuch für Workflows, Teams, Personas & Panels](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md)).
- **Externer Bot-Hub (über Coding hinaus):** Leite E-Mail-Bridges, Social-Watcher, CRM-Pipelines und Support-Alarme in isolierte Triage-Warteschlangen, damit Bots sicher ohne direkten Repo-Schreibzugriff zusammenarbeiten ([Handbuch für externe Bots](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [Posteingangs- & E-Mail-Bridge-Handbuch](../../docs/handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)).
- **Optionaler Autopilot & `$0`-Self-Housekeeping:** Steigere dich sicher über die Autonomie-Stufen 0–5 unter einer menschlich kontrollierten KI-Verfassung, Budgetgrenzen und einem `<= 5s`-Kill-Switch — oder probiere alles offline für `$0` im **[Advanced Test Lab](../../examples/advanced-test-lab/README.md)** aus ([Handbuch zum autonomen Projektlebenszyklus](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).

### Wähle deine Autonomie-Stufe (Stufen 0–5)

| Stufe | Modus | So startest du | Wichtige Leitplanken |
| :--- | :--- | :--- | :--- |
| **0–1** | **Solo-Git-Gedächtnis & geführte Warteschlange** | `cns new` → `claim` → `verify` → `release` | Null Zeremonie, atomare Dateisperren, SHA-256-Testbelege |
| **2** | **Koordinierte Swarms, Teams & Panels** | `/swarm`, `/cns-flow`, `/cns-panel`, `cns teams` | Disjunkte Dateibesitz-Sperren, schreibgeschützte Reviewer-Personas, menschliche Checkpoints |
| **3–4** | **Autopilot Canary & begrenzter Multi-Wave** | `/cns-autopilot dry-run` → `start --once` | Isolierte Worktrees, Ausgabenlimits, Cross-Model-Verifikation, `<= 5s`-Kill-Switch |
| **5** | **Reflex-gesteuerter Dauer-Autopilot** | `cns reflex eval` + `cns service install` | Menschlich kontrollierte KI-Verfassung, Entscheidungs-Rollback, harte Freigabegrenzen |

---

## Plattform-Fähigkeiten auf einen Blick

| Fähigkeit | Was SwarmCNS dir bietet | Vertiefung |
| :--- | :--- | :--- |
| **Formal verifiziert & stresstestet** | **95 Lean-4-Beweismodule** (`795` öffentliche / `975` Theoreme gesamt, `0 sorry`, `0 axiom`), **15 TLA+-Nebenläufigkeitsmodelle** (`30` Konfigurationen), `<1s`-statische Sicherheits-Ratchets, integriertes `$0`-Digital-Twin-Sim-Lab (`cns sim-lab`) und Scale-Tests mit 20–50 Agenten ohne verlorene Übernahmen oder Datenkorruption. | [docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [Handbuch für formale Verifikation](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **Nativer MCP- & ACP-Server** | Abhängigkeitsfreier `stdio`- und lokaler HTTP-MCP-Server mit **`90` Tools in `7` Least-Privilege-Profilen** (kompakter `20`-Tool-Standard plus eingeschränktes `14`-Tool-Cloud-Worker-Profil), `16` IDE-/Client-Presets, Agenten-Framework-Rezepten und nativem `cns acp serve`. | [Chief-of-Staff-MCP-Handbuch](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [MCP-Profile](../../docs/CLI_REFERENCE.md#least-privilege-mcp-profiles--tool-tiers) |
| **Offizielle IDE-Plugins & sichere Upgrades** | Konfliktfreie Installation in **10 IDE-Ökosystemen** mit nativen `/cns*`-Slash-Befehlen, On-Demand-Skills (`0` dauerhafter Kontext-Overhead) und nicht-destruktivem `<5s`-`--upgrade`. | [docs/INSTALLATION.md](../../docs/INSTALLATION.md) · [IDE-Plugin-Handbuch](../../docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **Lokaler GraphRAG-Abruf & schnelle Suche** | Lokales `0o600`-SQLite-FTS5 + 2-Hop-Graph-Recall (`cns recall`) und sofortige Kartensuche (`cns find`) mit strikter Datenschutz-Trennung zwischen öffentlichen und privaten Workspaces. | [Knowledge-Factory-Handbuch](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Recall-Handbuch](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **Komponierbare Module, Blueprints & Backends** | Abhängigkeitsfreier Kern (`PyYAML` + Python-Stdlib), austauschbare Git-/SQLite-/Plugin-Speicher-Backends, `8` optionale Domain-Module (Autopilot, Theory, Lean 4, Experiments, Releases, CRM/Ops, GitHub, Trackers), wiederverwendbare YAML-Blueprints und **52 Betriebshandbücher**. | [Plattform-Karte](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [52 Handbücher](../../docs/handbooks/README.md) |

---

## Was ist neu in `v2.10.1`

- **Verlustfreier Prioritäts-Board-Rollover, Epic-Kanal-Routing & Skalierungshärtung (`v2.10.1`):** Schützt unbestätigte kritische, Direktiven-, Eskalations-, Eigentümer- und `needs_human`-Nachrichten vor Chatter-Rollover und Verlusten bei der Remote-Synchronisierung, leitet Multi-Agenten-/Offline-Beiträge mit `--to-epic` an `epic:<EPIC_ID>` statt `@all` weiter, ergänzt `O(M+S)`-Direktiven-Cursor-Scans und `stat`-gesteuerte Board-Watcher, bereinigt gelöste Umgebungs-Konflikte mit konfigurierbarer 24-Stunden-Archiv-TTL, stellt privat gefiltertes `/api/board/archive` auf rückwärts streamende Paginierung um, hebt das Port-Limit von `6,143` Worktrees per optionalem `--allocate-ports` auf (unter Beibehaltung der Race-Ports) und ersetzt riesige Private-ID-Regexes durch `O(tokens)`-`frozenset`-Matcher — ohne jeglichen Overhead auf kleinen Plain-Git-Repositories ([`CHANGELOG.md#2101--2026-12-26`](../../CHANGELOG.md#2101--2026-12-26)).

- **SwarmCNS™-Hub-Protokoll, `cns hub`-CLI, OIDC-Attestierungen & 6 neue formale Beweise (`v2.10.0`):** Verbinde jedes öffentliche Repository über das optionale `cns/hub.yaml`, die SSRF-gesicherte `cns hub`-CLI, den Apache-2.0-OIDC-+-Sigstore-Reporter (`actions/cns-hub-report/`), 6 neue Lean-4-Gate-Beweise (`#90`–`#95` → `95` Module / `795` öffentliche / `975` Theoreme gesamt), `CnsHubCredLedger.tla` (`#15`), gehärtete Lean-4-Metaprogramming-Prüfung (`modules/lean/lean_audit.py`), exakte Tag-Installation (`scripts/install.py --ref` / `--released`), 14-sprachige Dashboard-Links **Hub ↗**, **About ↗** und **♥ Support ↗** sowie Handbuch `#51` mit **[hub.swarmcns.ai](https://hub.swarmcns.ai)** ([SwarmCNS-Hub-Handbuch](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md) · [`CHANGELOG.md#2100--2026-12-26`](../../CHANGELOG.md#2100--2026-12-26)).

- **Präzisere `DOC-12`-Backlog-Prüfung & gültige `--moved-to`-Hinweise (`v2.9.1`):** Verhindert Fehlalarme bei `DOC-12` durch generische Repository-Tags, Standard-QA-/Migrationsbegriffe und explizit zurückgestellte Teilzitate und stellt sicher, dass jeder `--moved-to`-Befehl `<EPIC_ID>/<CARD_ID>` enthält ([`CHANGELOG.md#291--2026-12-26`](../../CHANGELOG.md#291--2026-12-26)).

- **Worktree-Rennmodus, Merge-Audit & Herdr-Ökosystem-Paket (`v2.9.0`):** Starte mehrere isolierte Kandidaten-Worktrees ab einem unveränderlichen Fork-Commit mit disjunkten Localhost-Portbereichen, schreibgeschützten Prüfer-Checkouts, automatischen `refs/cns-backups/*`-Snapshots, nachweisbasiertem Ranking und atomarem Compare-and-Swap-Merge — ergänzt durch Offline-`cns merge-audit`, ein schlankes `Apache-2.0`-Herdr-Plugin und datenschutzgefilterte `herdr-dagr`-Exporte ([Worktree-Renn- & Herdr-Handbuch](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)).
- **Progressives Sub-500ms-Dashboard, Worktree-Rennen-Ansicht & Hebbian-Canvas-Feinschliff:** Live-`cns ui` lädt eine schlanke App-Shell mit unveränderlichem Asset-Cache, kompaktem Overview-Bootstrap, Hintergrund-Hydrierung samt Tab-Ladeanzeigen, schnellerer FinOps-Zuordnung, einer 14-sprachigen **Worktree-Rennen & Ports**-Ansicht, aufgelösten `light-dark()`-Canvas-Farben in System/Dark/Light, Makro-Steuerelementen und einer aufklappbaren **Legende** ([Dashboard-Tour](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)).

- **Schneller HiDPI-Canvas-Hebbian-Speichergraph & `DOC-05`-Alt-Diagnosen (`v2.8.1`):** **Graphen → Hebbian-Speicher** nutzt eine flüssige HiDPI-2D-Canvas mit klaren Linsen, Kantenlimit, 5 Filter-Pills, Epic-Makroansicht, 3 Einblicks-Panels und ruhigen `INFO`-Hinweisen für abgeschlossene Pre-Ledger-Epics ([Dashboard-Tour](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#281--2026-12-25`](../../CHANGELOG.md#281--2026-12-25)).

- **Thin-Repo-Standard, automatische `refs/cns/*`-Synchronisierung & Zero-Diff-`cns join` (`v2.8.0`):** `cns init` schreibt nur vier deklarative Apache-2.0-/Benutzerdateien (`<80` Zeilen, null eingebettetes Python; `--vendor` bleibt optional), aktiviert maschinenübergreifende `refs/cns/*`-Synchronisierung mit schreibgeschütztem Fork-Fallback und bringt zustimmungspflichtiges Zero-Diff-`cns join` sowie `cns board tail` ([Handbuch Thin-Repo & Swarm Join](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](../../CHANGELOG.md#280--2026-12-25)).

### Letzte Releases

- **Automatischer einmaliger historischer Hebbian-Backfill & `cns recall --backfill-hebbian` (`v2.7.6`):** Bestehende Repositories befüllen abgeschlossene Epics automatisch mit echten Abschlusszeiten und strikter `PRIV-06`- und Multi-Scope-Isolation; zudem korrigierte Epic-Erstellung im Schnellstart und automatische `--stage`-Erkennung in `cns new` ([Recall-Handbuch](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#276--2026-12-25`](../../CHANGELOG.md#276--2026-12-25)).

### Jüngste Releases

- **Direkte Hebbian-Zitationsverstärkung bei `cns release --status done` & optionales `cns claim --recall` (`v2.7.5`):** Beim Abschließen einer Karte werden verifizierte strukturelle Zitationen direkt verstärkt (ohne vorherige 15-Minuten-`cns recall`-Abfrage, unter Ausschluss von `owns_paths`-Rauschen sowie mit strikter `PRIV-06`-Scope-Isolation und Anti-Echokammer-Grenzen), plus optionaler Related-Memory-Footer via `cns claim --recall` (`recall.on_claim: true` oder MCP `cns_claim(recall=True)`) ([Recall-Handbuch](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#275--2026-12-25`](../../CHANGELOG.md#275--2026-12-25)).

- **Interaktiver Hebbian-Speichergraph im Dashboard (`v2.7.4`):** Erkunde dein lokales GraphRAG-Speichernetzwerk in **Graphs → Hebbian Memory** mit Live-Hebbian-Wärme (`1.0× Kalt` → `2.0× Myelinisiert`, 90-Tage-Halbwertszeit), effektivem Gewicht als Linienstärke, den Linsen **Semantik + Heiß**, **Heiße Pfade** und **Voll + Code-Überschneidung**, nicht-mutierender Abfrage-Hervorhebung, Herkunftsringen und 14-Sprachen-RTL-Support ([Dashboard-Tour](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#274--2026-12-25`](../../CHANGELOG.md#274--2026-12-25)).

- **Gezielte `DOC-24`-Prüfung, Lieferketten-Hinweis & CI-Stabilität (`v2.7.3`):** `cns doctor` beschränkt globale IDE-MCP-Prüfungen (`DOC-24`) auf SwarmCNS-Einträge und `cns_mcp_*`-Tokens, Installationsdoku warnt vor Drittanbieter-Skill-Leaderboards, und CI-Timing-Flakes wurden behoben ([`CHANGELOG.md#273--2026-12-22`](../../CHANGELOG.md#273--2026-12-22)).

- **Auto-Sentinel-Bereinigung, Gedächtnis-Links, Kanban-Schutz & Next Batch (`v2.7.2`):** Automatische Bereinigung erledigter Auto-Sentinels, `<10ms`-Sentinel-Aktionen, umbenannte **Gedächtnis**-Suche mit **Karte/Spec/Entscheidung öffnen**, aufklappbare 5-Kategorien-**Next-Batch**-Warteschlange, Kanban-Priorisierungs-Schutz und Offline-FinOps-Preishilfe in allen 14 Sprachen ([`CHANGELOG.md#272--2026-12-21`](../../CHANGELOG.md#272--2026-12-21)).

- **Sichere Legacy-Migration, Dual-Read-Plugins & Funktionsäquivalenz (`v2.7.1`):** Einheitliche `_cns/`/`_eos/`-Auflösung über `cns_config.resolve_epic_subdir()`, Schutz historischer Ordner bei `cns migrate`, Legacy-Schema-Preflight (`DOC-20`) und obligatorische Äquivalenzprüfung ([`CHANGELOG.md#271--2026-12-21`](../../CHANGELOG.md#271--2026-12-21)).

- **Universelle Cloud- & Remote-Agenten auf 7 Plattformen (`v2.7.0`):** Schlüsselfertige Air-Gapped- und Live-MCP-Adapter (`cns cloud init`) für Antigravity Remote, Claude Code Cloud, Codex Cloud, Cursor Cloud, GitHub Copilot Coding Agent, Devin und OpenHands samt eingeschränktem `cloud_worker`-MCP-Profil (`14` Tools, `88` gesamt), `DOC-24`-Secret-Hygiene, konfliktfreien Cloud-PRs und `$0`-Cloud-Simulation ([Cloud-Worker- & Sandbox-Handbuch](../../docs/handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [`CHANGELOG.md#270--2026-12-21`](../../CHANGELOG.md#270--2026-12-21)).

- **Abo-Abrechnungsmodus für FinOps & Prüfbeleg-Politik (`v2.6.3`):** Umschalten zwischen `api` und `subscription` (`API-equiv est.`), selbstreferenzielle Ausschlüsse in Prüfbelegen und sofortige Aktualisierung von Parent-Repo-Einstellungen ([`CHANGELOG.md#263--2026-12-20`](../../CHANGELOG.md#263--2026-12-20)).

- **Schnelles Warm-Start-Dashboard-Caching, präziseres FinOps & MCP-Hinweise (`v2.6.2`):** Fügte Single-Pass-Snapshot-Indexierung, einen privaten `0o600`-Warm-Start-Festplattencache, `ETag`/`304`-Caching für Sekundäransichten, automatische Reparatur von Prompt-Cache-Nennern, Abgrenzung von Geschwister-Repository-Transkripten, `--since-days`-Filterung, Aufschlüsselung nicht zugeordneter Ausgaben sowie aktualisierte Tool-Zahlen in [`docs/AGENT_PERMISSIONS.md`](../../docs/AGENT_PERMISSIONS.md) hinzu ([`CHANGELOG.md#262--2026-12-20`](../../CHANGELOG.md#262--2026-12-20)).
- **Doctor-Sicherheitsprüfungen & Einstellungs-Cache (`v2.6.1`):** Fügte Nur-Lese-Prüfungen in `cns doctor` für nicht gemergte lokale Git-Branches (`DOC-22`) und nicht expandierte `~/`-Pfade in IDE-MCP-Konfigurationen (`DOC-23`), betrachter-isoliertes Caching für Dashboard-Einstellungen, aktualisierte Sim-Lab-Vorlagen und eine statische Hygieneprüfung für Einstiegsseiten hinzu ([`CHANGELOG.md#261--2026-12-20`](../../CHANGELOG.md#261--2026-12-20)).

- **Austauschbare Speicher-Backends, Multi-Silo-Isolation & Quellen-Aktualität (`v2.6.0`):** Standardmäßig einfaches Git ohne Einrichtung, oder binde Begleit-Repos, lokale SQLite-Datenbanken und eigene Plugins in jedem Workflow ein — mit isolierter Sichtbarkeit, getrennten Such-Shards, `cns resolve`-Aktualitätsprüfung, integriertem `$0`-4-Silo-Sim-Lab, automatischer MCP-Workspace-Erkennung und 3,5×–8× schnelleren Hot Paths ([Speichersubstrat-Leitfaden](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md) · [`CHANGELOG.md#260--2026-12-19`](../../CHANGELOG.md#260--2026-12-19)).
- **Härtung von Datenschutz, Vertrauen & Audit (`v2.5.2`):** Fail-closed-Datenschutzprüfungen über alle Karten-Links hinweg, echte Blob-basierte Git-Hooks, Bereinigung geheimer `age`-Schlüssel und vertrauenswürdige `ssh-keygen`-Auflösung ([`CHANGELOG.md#252--2026-12-18`](../../CHANGELOG.md#252--2026-12-18)).
- **OpenCode-Hooks, Prompt-Cache-Analysen & Dashboard-Hintergrunddienst (`v2.5.1`):** Natives OpenCode-Lebenszyklus-Plugin, FinOps-Prompt-Cache-Trefferquoten, optionaler Auto-Import von IDE-Kosten und ein optionaler lokaler Dauer-Dashboard-Dienst ([`CHANGELOG.md#251--2026-12-17`](../../CHANGELOG.md#251--2026-12-17)).
- **Optionales Upstream-Drift-Radar (`v2.5.0`):** Rauscharmes Monitoring für Breaking Changes in CLIs, Protokollen und SDKs mit abgestufter Draft-PR-Wartung und wöchentlichen Live-SDK-Canary-Checks ([`CHANGELOG.md#250--2026-12-16`](../../CHANGELOG.md#250--2026-12-16) · [Upstream-Drift-Radar-Handbuch](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **Preflight-Kohärenz-Gate, leichtes Onboarding & Framework-Rezepte (`v2.4.0`–`v2.4.1`):** Schnelle projektübergreifende Preflight-Checks (`cns preflight`), schlanke Standard-Einrichtung, Überlappungswarnungen, Quellen-Aktualitätsstempel, lokales Devcontainer-QA und Rezepte für LangGraph, CrewAI, Google ADK und OpenAI Agents SDK ([`CHANGELOG.md#240--2026-12-16`](../../CHANGELOG.md#240--2026-12-16)).
- **Swarm-Ketten, dauerhafte Follow-Ons & selbstverstärkendes GraphRAG (`v2.3.0`–`v2.3.3`):** Multi-Stream-Hintergrundketten (`cns chain`), verlustfreies Follow-On-Tracking (`cns followon`), vereinheitlichte Triage-Batches (`cns next`), Unterscheidung zwischen Entwurfs- und geprüften Arbeitsnotizen sowie nutzenbestätigter GraphRAG-Abruf ([`CHANGELOG.md#230--2026-12-14`](../../CHANGELOG.md#230--2026-12-14)).
- **Ambient-Multi-Chat-Erkennung, OpenAPI-Bridge & `$0`-Self-Housekeeping (`v2.2.0`–`v2.2.4`):** Automatische Überschneidungs-Aushandlung zwischen Chats (`cns ambient`), standardmäßig im Dry-Run laufendes OpenAPI-Tool-Routing (`cns openapi`), sichere automatische Bereinigung (`cns housekeep`) und Remote-Git-Leases ([`CHANGELOG.md#223--2026-12-14`](../../CHANGELOG.md#223--2026-12-14)).
- **Auf dem Laufenden bleiben:** Abonniere Release-Ankündigungen und Atom-Feeds unter **[https://updates.swarmcns.ai](https://updates.swarmcns.ai)** oder lies die vollständige technische Historie in **[CHANGELOG.md](../../CHANGELOG.md)**.

---

## Essenzielle CLI (6 Alltagsbefehle)

| Befehl | Zweck |
| :--- | :--- |
| `cns join` / `cns board tail` | Einem neuen Klon ohne Diff beitreten und aktuelle Remote-Board-Nachrichten abrufen |
| `cns ready --epic specs/EPIC_001_APP` | Arbeitskarten auflisten, deren Abhängigkeiten vollständig erfüllt sind |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | Eine Karte atomar sperren und eigene Dateipfade deklarieren |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | Einen manipulationssicheren SHA-256-Verifikationsbeleg erfassen |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | Sperre freigeben und Arbeit als abgeschlossen markieren |
| `cns recall "auth token" --limit 8` / `cns digest --strategy` | Lokales GraphRAG-Gedächtnis durchsuchen oder lokales Strategie-Briefing erstellen |
| `cns chain status` / `cns followon list` / `cns doctor` | Hintergrundketten, Follow-On-Ledger oder Repository-Gesundheit prüfen |

```sh
# Geklontem Repo ohne Diff beitreten, Board abrufen, dann den täglichen Loop starten
cns join
cns board tail
cns ready --epic specs/EPIC_001_APP
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/app.py
cns release S1-01 --agent agent-1 --status done --note "Tests green" --epic specs/EPIC_001_APP
cns checkpoint --epic specs/EPIC_001_APP

# Multi-Stream-Ketten, dauerhafte Follow-Ons, lokales Strategie-Briefing & optionales Upstream-Radar
cns chain status
cns followon list
cns digest --strategy
cns upstream status
```

Alle Unterbefehle, Metaswarm-Board-Operationen, Sandbox-Prüfungen und MCP-Server-Flags findest du in der vollständigen **[CLI-Referenz (`docs/CLI_REFERENCE.md`)](../../docs/CLI_REFERENCE.md)**.

---

## Fair-Source-Lizenz, Entstehungsgeschichte & Community

### Fair-Source-Lizenz (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge)

- **100 % kostenlos für private, akademische, Forschungs- und interne Unternehmensnutzung:** Einzelpersonen, Startups und Großunternehmen dürfen SwarmCNS (`FSL-1.1-Apache-2.0`, `Copyright (c) 2026 Nova Spivack`) frei in privaten oder kommerziellen Repositories einsetzen; nach 2 Jahren erfolgt automatisch die Umwandlung in **`Apache-2.0`** ([LICENSE](../../LICENSE) · [Verständlicher Lizenzleitfaden (`docs/LICENSING.md`)](../../docs/LICENSING.md)).
- **`Apache-2.0`-Edge-Komponenten:** CI-Actions, die das Repository berühren (`actions/cns-proof-check/`), IDE-Plugins (`plugins/`), Skills und CI-Vorlagen (`examples/ci/`) stehen unter **`Apache-2.0`**. *(Historische Releases `<= v1.10.x` bleiben `AGPL-3.0-only`; kommerzielle OEM-/Hosted-Lizenzen erhältst du über **[support@swarmcns.ai](mailto:support@swarmcns.ai)**.)*
- **Betriebsgrenzen:** SwarmCNS ist eine lokale, Git-native Control Plane — einzelne Dateischreibvorgänge sind absturzsicher atomar, mehrdateiige Checkpoints sind koordinierte Single-Writer-Aktualisierungen, und das lokale Dashboard bindet strikt an Loopback (`127.0.0.1` / `localhost` / `::1`) und läuft schreibgeschützt, sofern `--writable` nicht übergeben wird ([Architektur](../../docs/ARCHITECTURE.md) · [Sicherheitsmodell](../../SECURITY.md)).

### Wie SwarmCNS entstand & Multi-Agenten-Herkunft

SwarmCNS entstand beim Schreiben von rund **15 Millionen Zeilen agentischen Codes** über Cursor, Claude Code, Codex und Antigravity — und nutzt sich heute selbst, um Multi-IDE-Metaswarms auf seiner eigenen Codebasis zu koordinieren. Erstellt und gepflegt von **Nova Spivack**, wurde SwarmCNS kollaborativ entwickelt mit:

1. **Antigravity** — Hauptentwickler und Multi-Agenten-Metaswarm-Orchestrator von SwarmCNS `v0.1` bis `v2.10.1`, verantwortlich für die Git-native Kern-CLI, den MCP-Server, das lokale Dashboard, optionale Module und die formale Verifikations-Suite.
2. **Claude Code** — Multi-IDE-Co-Entwicklung, Beiträge zum optionalen Modul für Theorie & Schlussfolgern sowie Multi-Session-Tests.
3. **Codex** — Multi-IDE-Koordinationstests, CLI-Verfeinerung und Code-Reviews.
4. **Grok Build (ehemals Cursor)** — Multi-IDE-Koordinationstests, Workspace-Integration und UI-Iteration.

### Mitwirken, Sicherheit & Community

- **Mitwirken & Sicherheitslücken melden:** Pull Requests sind unter **[CONTRIBUTING.md](../../CONTRIBUTING.md)** und **[CLA.md](../../CLA.md)** willkommen; Sicherheitsmeldungen oder private Support-Anfragen bitte an **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](../../SECURITY.md)).
- **SwarmCNS™ unterstützen:** SwarmCNS und SwarmCNS Hub sind kostenlose offene Infrastruktur. Unterstütze Entwicklung und Hosting über **[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** oder ein Trinkgeld in **USDT (Ethereum / ERC-20)** an `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([QR & Details](https://hub.swarmcns.ai/about#support)).
- **Star geben, registrieren & diskutieren:** **[Diesem Repo einen Star geben](https://github.com/swarmcns/swarmcns)** · **[Unter updates.swarmcns.ai registrieren](https://updates.swarmcns.ai)** · **[GitHub Discussions beitreten](https://github.com/swarmcns/swarmcns/discussions)**.
