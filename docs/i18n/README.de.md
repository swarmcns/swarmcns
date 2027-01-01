<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: 372a0792e2cd8ba75daa47a36fb9a7ff40a816caf4099cb46acd82b850b5714f -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — Das zentrale Nervensystem für KI-Coding-Agenten](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): Git-native Steuerungsebene für KI-Coding-Agenten

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)

**SwarmCNS™ verhindert, dass KI-Coding-Agenten bei Chat-Resets den Kontext verlieren oder gegenseitig ihre Arbeit überschreiben — vom einzelnen Entwickler auf dem Laptop bis zu tausenden dauerhaft aktiven Agenten im Unternehmen.** Ihre KI-Tools schreiben den Code; SwarmCNS koordiniert sie in einfachen Git-Dateien mit gemeinsamem Gedächtnis, Dateisperren, verifizierten Testnachweisen und menschlich kontrollierten Leitplanken — ohne Cloud-Server, ohne Datenbank und kostenlos für private wie kommerzielle Nutzung.

```sh
pip install swarmcns
cns init --repo .
cns ui
```

[Schnellstart](../../QUICKSTART.md) · [**Funktionsverzeichnis**](../../docs/CAPABILITIES.md) · [Dashboard-Tour](../../docs/DASHBOARD_TOUR.md) · [Vergleich](../../docs/COMPARISON_MATRIX.md) · [Sicherheit](../../SECURITY.md) · [Alle 62 Leitfäden](../../docs/handbooks/README.md)

*Sprachen: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](./README.zh-CN.md) · 🇯🇵 [日本語](./README.ja.md) · 🇰🇷 [한국어](./README.ko.md) · 🇪🇸 [Español](./README.es.md) · 🇧🇷 [Português](./README.pt-BR.md) · 🇩🇪 **Deutsch** · 🇫🇷 [Français](./README.fr.md)* *(Die Dashboard-UI unterstützt **14 Sprachen** inkl. Arabisch & Hebräisch RTL · KI-Agenten: [`llms.txt`](../../llms.txt) lesen)*

---

![Übersicht des lokalen Live-Dashboards von SwarmCNS](../../docs/images/dashboard-overview.png)
*Lokales Zero-CDN-Dashboard (`cns ui`) für aktive Aufgaben, sofortige Kontextzusammenfassungen, Abhängigkeitsgraphen und Eigentümer-Freigaben — siehe [Dashboard-Tour](../../docs/DASHBOARD_TOUR.md).*

---

## Warum Teams und Unternehmen SwarmCNS einsetzen

Führen Sie SwarmCNS ein, ohne Ihren KI-Anbieter zu wechseln, eine SaaS-Datenbank zu betreiben oder Ihre Entwicklungsorganisation an eine einzelne Plattform zu binden. Starten Sie als einzelner Entwickler in 60 Sekunden und skalieren Sie mit denselben einfachen Git-Dateien zur unternehmensweiten Steuerungsebene.

| Betriebsmodus | Setup | Für wen | Funktionsweise |
| :--- | :--- | :--- | :--- |
| **1. Solo Lokal** | 1 IDE auf 1 Laptop | Einzelentwickler | Speichert Entscheidungen, aktive Aufgaben und sofortige Zusammenfassungen in Git, sodass Chat-Resets keinen Projektkontext löschen ([Schnellstart](../../QUICKSTART.md)). |
| **2. Mehrere IDEs auf einem Gerät** | Parallele IDEs & Chats in 1 Repo | Power-Entwickler & Tech Leads | Teilt Gedächtnis und atomare Dateisperren zwischen Claude Code, Codex, Cursor und Antigravity, damit parallele Sitzungen nicht kollidieren ([Lokaler Metaswarm](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md)). |
| **3. Mehrere Geräte & verteilte Teams** | Teammitglieder & Laptops über Git | Entwicklerteams & OSS-Projekte | Synchronisiert den gemeinsamen Zustand über versteckte Git-Refs ohne zentralen Server, mit Fork-sicherem schreibgeschütztem Fallback und verifizierten PR-Prüfungen ([Multi-User-Administration](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)). |
| **4. Remote 24/7 & Enterprise-Cloud** | CI, Kubernetes & eigene Ziele | Regulierte Organisationen & Plattformteams | Führt dauerhaft aktive Agenten in Single-Namespace-Kubernetes oder jeder internen Cloud über das austauschbare DeployTarget SPI aus ([DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [Kubernetes-Leitfaden](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)). |

- **Skaliert von 1 auf 10.000+ Agenten ohne Komplexitätssteuer:** Standardmäßig einfaches Git-Markdown; indexierte Pools, Merge-Trains und föderierte Multi-Pod-Spiegel erst bei wachsender Flotte.
- **Kein Vendor-Lock-in:** Anbindung über 97 MCP-Werkzeuge in 8 Least-Privilege-Profilen, natives ACP und Loopback-A2A mit 19 On-Demand-IDE-Skills und Plugin SPI 1.5.
- **Formal verifizierte Sicherheit statt Prompt-Hoffnung:** Zentrale Sperr-, Datenschutz- und Failover-Regeln werden durch **132 Lean-4-Beweismodule** (`1,131` öffentliche / `1,335` gesamte Theoreme, `0 sorry`), **30 TLA+-Modelle** (`65` Konfigurationen) und einen **globalen Kill-Switch in `<= 5s`** abgesichert ([Verifikation](../../docs/VERIFICATION.md)).
- **Volle menschliche Kontrolle & kostenlos für interne Unternehmensnutzung:** Fair Source (`FSL-1.1-Apache-2.0`, automatische Umwandlung in `Apache-2.0` nach 2 Jahren; Edge-Plugins und CI Actions stehen unter `Apache-2.0`), standardmäßig keine ausgehenden Cloud-Aufrufe und menschlich kontrollierte Freigabe-Gates ([Lizenzierung](../../docs/LICENSING.md)).

*Funktioniert mit: Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Goose · Amp · VS Code / Copilot · Hermes · LangGraph · CrewAI · Google ADK · PydanticAI · sowie jedem MCP-, ACP- oder A2A-Client.*

---

## Schnellstart (60 Sekunden)

Erfordert **Git** und **Python 3.10+** (`PyYAML`). Einmal installieren, ein schlankes Thin Repo initialisieren (vier deklarative Dateien, kein eingebettetes Python) und das lokale Loopback-Dashboard öffnen:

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

Nach der Verbindung genügt ein *"card this in your CNS"* an einen beliebigen KI-Agenten oder `/recap`, um den Kontext in unter 15 Sekunden neu zu laden — oder fügen Sie den [Start-Prompt](../../instructions/GET_STARTED_PROMPT.md) ein (bzw. testen Sie auf einer Kopie mit dem [Dry-Run-Prompt](../../instructions/DRY_RUN_PROMPT.md)). Für Air-Gapped-Installationen, IDE-Plugins und sichere Upgrades siehe den [Installationsleitfaden](../../docs/INSTALLATION.md).

<details>
<summary><b>60-Sekunden-Einweg-Test (null Risiko — rückstandslos löschbar)</b></summary>

Testen Sie Erfassung, sofortiges `/recap` und risikogekennzeichnete Entscheidungsbriefings in einem temporären Ordner ([vollständiger Agenten-Prompt](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)) oder erkunden Sie das mitgelieferte synthetische **Demo Project** mit `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766`.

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

## Live-Dashboard & visuelle Tour

Das Zero-CDN-Dashboard in 14 Sprachen bindet strikt an Loopback (`127.0.0.1`) und läuft schreibgeschützt, sofern `--writable` nicht übergeben wird. Entdecken Sie Kanban, Board & Swarms, Owner Attention, FinOps, Orchestrierung und den hellen Modus in der [Dashboard-Tour](../../docs/DASHBOARD_TOUR.md).

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-recap-drawer.png" alt="Sofortige Kontextzusammenfassung als Ausklappansicht">
      <br><b>Sofortige Kontextzusammenfassung</b> — Lädt den vollen Kontext in unter 15 Sekunden mit Zielen, Schlüsselentscheidungen, offenen Fragen und nächsten Schritten.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-dag.png" alt="Abhängigkeitskarte und kritischer Pfad">
      <br><b>Abhängigkeitskarte &amp; kritischer Pfad</b> — Zoombarer Aufgabengraph mit Fokus auf das aktive Epic, Hervorhebung des kritischen Pfads und Live-Minimap.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge-graph.png" alt="Mehrskaliger Wissensgraph">
      <br><b>Wissensgraph (Makro / Meso / Mikro)</b> — Mehrskaliger Zoom verbindet Spezifikationen, Entscheidungen, Karten und Verifikationsnachweise.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="Speichergraph und lokaler Abruf">
      <br><b>Speichergraph &amp; lokaler Abruf</b> — Live-Ansicht auf vernetztes Projektwissen, Beziehungsfilter und operative Einblicke.
    </td>
  </tr>
</table>

<details>
<summary><b>Weitere Ansichten: Missionslinsen, Einrichtungsassistent, Skalierungsplaner &amp; A2A-Bridge</b></summary>

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="Missionslinsen und Beweisfront">
      <br><b>Missionslinsen &amp; Beweisfront</b> — Verfolgen Sie Lean-4-Beweisbäume, Experimentfortschritte und Verifikationsmarkierungen.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="Einrichtungsassistent für Repository-Zwecke">
      <br><b>Repository-Einrichtungsassistent</b> — Passen Sie Coding-, Lean-4-, Forschungs- und Ops-Module mit einem Klick an.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="Skalierungs- und Hyperscale-Pod-Planer">
      <br><b>Skalierungs- &amp; Pod-Planer</b> — Dimensionieren Sie Tier-0/1/2-Topologien und partitionieren Sie Epics mit sauberen Drain- und Collapse-Steuerungen.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="A2A-Bridge und Multi-Lab-Modelle">
      <br><b>A2A-Bridge &amp; Multi-Lab-Modelle</b> — Loopback-Agentenbrücke und anbieterübergreifende Modellvoreinstellungen mit Scope-Leitplanken.
    </td>
  </tr>
</table>

</details>

---

## Was nicht mehr schiefgeht

- **Kontext-Resets löschen keinen Fortschritt mehr:** Entscheidungen, aktive Aufgaben und lokaler Graph-Abruf liegen in Git, sodass jede neue Sitzung den vollen Kontext in Sekunden statt von Grund auf neu lädt.
- **Parallele Änderungen kollidieren nicht mehr:** Atomare Kartensperren, deklarierte Dateizuständigkeiten und verknüpfte Git-Worktrees verhindern, dass gleichzeitige IDEs und Agenten einander überschreiben.
- **Schein-Fertigmeldungen bestehen kein Review mehr:** Abgeschlossene Aufgaben tragen SHA-256-Testnachweise für die eigenen Dateien, ergänzt durch optionale Blind- und Cross-Model-Prüfungen ([PR-Proof-Handbuch](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md)).
- **Ausreißer-Schleifen verbrennen kein Budget mehr:** Stall-Watchdogs, Retry-Breaker, harte USD-Obergrenzen und ein globaler Kill-Switch in `<= 5s` stoppen verschwendete Kosten, bevor sie eskalieren.
- **Vendor-Lock-in entfällt:** Einfache Git-Dateien, offene SPIs sowie optionale [Workflows, Teams, Personas und Review-Panels](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) bleiben über alle KI-Anbieter und IDEs hinweg portabel.

---

## Skalierung, formale Sicherheit & SwarmCNS Hub

SwarmCNS nutzt standardmäßig einfaches Git-Markdown, sodass kleine Repositories keinen Overhead zahlen, und schaltet indexierten Speicher sowie Multi-Pod-Föderation erst bei Bedarf frei ([Hyperscale-Swarms-Handbuch](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)).

| Stufe | Modus | Flottengröße | Architektur |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *(Standard)* | `1–20` Agenten | Einfaches Markdown, keine SQLite-Imports, keine Daemons, atomare Sperren und prioritätswahrende Boards. |
| **Tier 1** | `git_indexed` *(optional)* | `20–1,000` Agenten | Geshardete Karten, gepoolte WAL-Datenbanken, schnelle Trie-Leases, gemeinsamer Blackboard-Abruf und spekulative Merge-Trains. |
| **Tier 2** | `federated_refs` *(Multi-Pod)* | `1,000–10,000+` Agenten | Bare-Git-Spiegel über mehrere Pods, austauschbare Lease-/Board-/Sync-SPIs, gestufte Merge-Trains und Flotten-Heatmaps. |

Zentrale Sicherheits- und Routing-Invarianten werden durch **132 Lean-4-Beweismodule** (`1,131` öffentliche / `1,335` gesamte Theoreme, `0 sorry`, live aus Python exportiert), **30 TLA+-Nebenläufigkeitsmodelle** (`65` Konfigurationen), **35 `$0`-Sim-Lab-Szenarien**, **3,947 UI-Schlüssel × 14 Sprachen**, **62 Betriebshandbücher** und **129 FAQs** verifiziert ([Verifikation & Beweise](../../docs/VERIFICATION.md)). *Hinweis: Die automatisierte CI erzwingt bei jeder Änderung Python-zu-Lean-Parität, statische Sicherheits-Ratchets und Simulationstests; eine vollständige `lake`-Lean-Kompilierung erfordert eine Lean-4-Toolchain.*

Treten Sie öffentlichen kollaborativen Swarms und OIDC/Sigstore-verifizierten Swarm Duels im **[SwarmCNS Hub](https://hub.swarmcns.ai)** bei ([Hub-Handbuch](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)). Durchsuchen Sie alle Module, Deploy-Targets und alle 62 Leitfäden im **[Funktionsverzeichnis](../../docs/CAPABILITIES.md)**.

---

## Zentrale CLI (6 tägliche Befehle)

| Befehl | Zweck |
| :--- | :--- |
| `cns join` | Zustimmungsbasierter Beitritt ohne Git-Diff in einem geklonten Repo mit automatischem Sync versteckter Git-Refs |
| `cns ready --epic specs/EPIC_001_APP` | Alle Aufgabenkarten auflisten, deren Abhängigkeiten erfüllt sind |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | Eine Karte atomar sperren und eigene Dateipfade deklarieren |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | Einen SHA-256-Verifikationsnachweis aus echten Tests erfassen |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | Sperre freigeben und Arbeit als erledigt markieren |
| `cns recap` | Eine prägnante 5-teilige Kontextzusammenfassung in unter 15 Sekunden ausgeben |

Alle Unterbefehle, Metaswarm-Board-Operationen, Sandbox-Prüfungen und MCP-Server-Flags finden Sie in der [CLI-Referenz](../../docs/CLI_REFERENCE.md).

---

## Neu in `v2.20.0`

- **Portables Kubernetes & austauschbare `DeployTarget` SPI (`v2.20.0`):** Stellen Sie `cns-mcp` und Begleitdienste in einem einzigen Namespace per Helm/OCI mit Fail-Closed-Sicherheitsgates bereit oder binden Sie über die abhängigkeitsfreie `DeployTarget` SPI beliebige Cloud- oder On-Premises-Ziele an ([DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).
- **Lesbares `/recap`, Anti-YOLO-Entscheidungsbriefs & Dashboard UX v2:** Laden Sie den gesamten Kontext in unter 15 Sekunden mit dem 5-Abschnitte-`/recap`, 8 Blast-Radius-Risikoflags, sitzungsübergreifender Suche in `<50ms` (`cns find-session`), permanenter Fokusleiste, `<200ms`-SWR-Übersicht, Portfolio-Auto-Discovery und 12 neuen Dashboard-Screenshots ([Dashboard-Tour](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).
- **Kalibrierte Decisions SPI v1.5, Multi-IDE-Sicherheit & 5,5M-Dateien-Hyperscale-Leistung:** Domänenneutrale, geschlossene `DecisionsEngine`, gehärtetes Multi-IDE-Selbstvertrauen mit Selbstdiagnose, beschnittener SQLite/FTS5-Baumindex (`tools/list` `<300ms`) und das neue [Funktionsverzeichnis](../../docs/CAPABILITIES.md) ([`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).

Den vollständigen Release-Verlauf finden Sie in [CHANGELOG.md](../../CHANGELOG.md) oder per Abo unter [updates.swarmcns.ai](https://updates.swarmcns.ai).

---

## Fair-Source-Lizenz, Entstehung & Community

### Enterprise- & Fair-Source-Lizenzierung

- **Kostenlos für private, akademische, Forschungs- und interne Unternehmensnutzung:** Der Kern steht unter **`FSL-1.1-Apache-2.0`** (`Copyright (c) 2026 Nova Spivack`) und wandelt sich nach 2 Jahren automatisch in **`Apache-2.0`** um ([LICENSE](../../LICENSE) · [Lizenzleitfaden](../../docs/LICENSING.md)).
- **`Apache-2.0`-Edge-Komponenten:** CI Actions, IDE-Plugins, Skills und Workflow-Vorlagen stehen permissiv unter **`Apache-2.0`**. Historische Releases `<= v1.10.x` verbleiben unter `AGPL-3.0-only`.
- **Plattform-Support & kommerzielle Anfragen:** Nativ unter macOS und Linux (Windows unterstützt für CLI und Aufgabenplanungsdienste). Für kommerzielle OEM-/Hosting-Lizenzen oder vertrauliche Sicherheitsmeldungen kontaktieren Sie **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](../../SECURITY.md)).

### Wie SwarmCNS entstand & Multi-Agenten-Herkunft

Erstellt und gepflegt von **Nova Spivack**, entstand SwarmCNS bei der Koordination von rund 15 Millionen Zeilen agentisch erzeugten Codes — und koordiniert heute Multi-IDE-Metaswarms auf dem eigenen Repository:

1. **Antigravity** — Hauptentwickler und Multi-Agenten-Metaswarm-Orchestrator von `v0.1` bis `v2.20.0`.
2. **Claude Code** — IDE-übergreifende Co-Entwicklung, Beiträge zum optionalen Theory-Modul und Multi-Session-Tests.
3. **Codex** — IDE-übergreifende Koordinationstests, CLI-Verfeinerung und Code-Reviews.
4. **Grok Build (formerly Cursor)** — IDE-übergreifende Koordinationstests, Workspace-Integration und UI-Iteration.

### Community & Sponsoren

[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)

- **Mitmachen & folgen:** [Auf GitHub mit Stern markieren](https://github.com/swarmcns/swarmcns) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions) · [Ankündigungen-Atom](https://updates.swarmcns.ai/feed.atom) · [Releases-Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [Mitwirken](../../CONTRIBUTING.md) · [CLA](../../CLA.md)
- **Optionale Projektunterstützung:** [GitHub Sponsors](https://github.com/sponsors/swarmcns) · Optionales USDT (ERC-20) Trinkgeld: `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([Details](https://hub.swarmcns.ai/about#support))

*KI-Coding-Agenten: Lesen Sie [`llms.txt`](../../llms.txt) für eine vollständige Plattformübersicht in einem Aufruf.*
