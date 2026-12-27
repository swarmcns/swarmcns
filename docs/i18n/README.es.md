<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: f0197988d4a335bf241c06219f27a822a63c9e181df1af3d3fb3dabb922885ae -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — El Sistema Nervioso Central para Agentes de Programación IA](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): Sistema Nervioso Central Fair Source y nativo en Git para agentes IA

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/swarmcns)](https://pypi.org/project/swarmcns/)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)
[![Verified by SwarmCNS](https://github.com/swarmcns/swarmcns/actions/workflows/cns-pr-proof.yml/badge.svg)](https://github.com/swarmcns/swarmcns)
[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)

Di *"card this in your CNS"* en cualquier agente de IA: **SwarmCNS™ (`CNS`)** (`pip install swarmcns`, CLI: `cns` / `swarmcns`) conecta los agentes de IA y herramientas de programación que ya pagas entre chats, IDEs, dispositivos y equipos mediante archivos Git planos — para ingeniería de software, investigación científica, operaciones empresariales, CRM y gestión del conocimiento. Tus modelos e IDEs son los **cerebros**; SwarmCNS es el **Sistema Nervioso Central** que los conecta, brindando a tus agentes **Memoria** compartida, **Coordinación** en vivo, **Guardarraíles de Seguridad** de `$0` y **Orquestación Autopilot** opcional — sin servidor en la nube, sin base de datos y sin claves API obligatorias.

[Inicio Rápido](QUICKSTART.es.md) · [Instalación y Plugins](../../docs/INSTALLATION.md) · [Referencia CLI](../../docs/CLI_REFERENCE.md) · [Tour del Panel](../../docs/DASHBOARD_TOUR.md) · [Mapa de Plataforma](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [Matriz Comparativa](../../docs/COMPARISON_MATRIX.md) · [Manuales (52 Guías)](../../docs/handbooks/README.md) · [FAQ (116 P&R)](../../docs/FAQ.md) · [Seguridad](../../SECURITY.md) · [Verificación](../../docs/VERIFICATION.md)

**Síguenos en X:** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Estrella, registro y avisos:** **[Star en GitHub](https://github.com/swarmcns/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)** ([Atom Anuncios](https://updates.swarmcns.ai/feed.atom) · [Atom Lanzamientos](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions))

*Idiomas: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](README.zh-CN.md) · 🇯🇵 [日本語](README.ja.md) · 🇰🇷 [한국어](README.ko.md) · 🇪🇸 **Español** · 🇧🇷 [Português](README.pt-BR.md) · 🇩🇪 [Deutsch](README.de.md) · 🇫🇷 [Français](README.fr.md)* *(La interfaz del Panel soporta **15 idiomas**, incl. árabe y hebreo RTL)*

*Agentes de IA: lee [`llms.txt`](../../llms.txt) para obtener un mapa completo de la plataforma en una sola lectura.*

---

## Panel en Vivo y Recorrido Visual

Lanza el Panel local sin CDN (`cns ui`, o `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766` para explorar el **Proyecto Demo** incluido):

![Vista general del Panel en vivo de SwarmCNS](../../docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-kanban.png" alt="Kanban y acciones de tarjeta">
      <br><b>Kanban y acciones de tarjeta</b> — Colas priorizables arrastrando, bloqueos por archivo y acciones en vivo.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-board.png" alt="Tablero Meta-enjambre multi-IDE y presencia">
      <br><b>Tablero Meta-enjambre multi-IDE y presencia</b> — Sesiones multi-IDE en vivo, reservas y traspasos en hilos.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-autopilot.png" alt="Autopilot opcional e interruptor de emergencia">
      <br><b>Autopilot opcional e interruptor de emergencia</b> — Oleadas autónomas acotadas, límites de presupuesto y parada global <code>&lt;= 5s</code>.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="Grafo de conocimiento y recuperación GraphRAG">
      <br><b>Grafo de conocimiento y recuperación GraphRAG</b> — Grafo interactivo que enlaza decisiones, documentos y código.
    </td>
  </tr>
</table>

Explora más de 20 capturas y recorridos en múltiples ventanas en el **[Tour del Panel (`docs/DASHBOARD_TOUR.md`)](../../docs/DASHBOARD_TOUR.md)**.

---

## Por qué existe SwarmCNS

Los enjambres integrados en Claude Code, Codex, Antigravity y Cursor son efímeros y quedan atrapados en un solo chat. Como un **Sistema Nervioso Central** biológico, SwarmCNS conecta cada agente y herramienta mediante cuatro capas: **Memoria Compartida** (trabajo versionado en Git, decisiones y recuperación GraphRAG local), **Nervios en Vivo** (coordinación multi-IDE, bloqueos de archivo y entrada de bots externos), **Reflejos de Seguridad de `$0`** (reglas controladas por humanos, cortacircuitos de bloqueo y parada global `<= 5s`) y **Orquestación Opcional** (equipos, paneles y Autopilot solo cuando los necesitas).

En conjunto, resuelven los siete problemas reales del trabajo multi-agente:

- **Degradación de contexto y amnesia entre sesiones:** Reiniciar un chat borra decisiones e historial; SwarmCNS guarda decisiones, historial y recuperación GraphRAG local directamente en Git para retomar sin volver a explicarlo todo.
- **Colisiones entre agentes y deriva de ramas:** Sesiones en paralelo sobrescriben archivos sin avisar; los reclamos atómicos de tarjetas, bloqueos de propiedad de archivos y worktrees Git aislados evitan colisiones antes de que ocurran conflictos de fusión.
- **Falsos "listo":** Los agentes declaran éxito sin ejecutar pruebas; SwarmCNS vincula cada trabajo terminado a recibos de prueba SHA-256 a prueba de manipulaciones, verificaciones ciegas y revisión opcional entre modelos.
- **Gasto descontrolado y bucles silenciosos:** Los agentes sin supervisión queman tokens repitiendo ediciones rotas; cortacircuitos de reintento, topes de gasto y guardianes de estancamiento detienen el desperdicio automáticamente.
- **Dependencia de la nube y de proveedores:** Las fábricas alojadas encierran tu estado detrás de suscripciones SaaS; SwarmCNS funciona en local sobre archivos Git planos, sin servidor cloud, sin base de datos y sin claves API obligatorias.
- **Bots externos sin contexto:** Los bots de correo, redes, CRM y soporte operan aislados; SwarmCNS canaliza las entradas externas hacia flujos de triaje en cuarentena con traspasos limpios.
- **Falta de guardarraíles humanos:** Las herramientas autónomas necesitan frenos firmes; SwarmCNS aplica una Constitución de IA controlada por humanos, límites estrictos de privacidad local y un interruptor global de parada `<= 5s`.

Compara SwarmCNS lado a lado con fábricas alojadas, harnesses y frameworks en la **[Matriz Comparativa (`docs/COMPARISON_MATRIX.md`)](../../docs/COMPARISON_MATRIX.md)**.

---

## Capacidades Destacadas

- **Repos Finos (Repo-as-Carrier), Sync `refs/cns/*` Auto y `cns join` Cero-Diff:** Conecta cualquier repositorio Git con `<80` líneas declarativas Apache-2.0 y cero Python embebido (`--vendor` sigue siendo opcional para repos aislados). La sincronización automática `refs/cns/*` coordina bloqueos de archivos y tableros entre máquinas con degradación a solo lectura en forks; `cns join` (con consentimiento) une un segundo portátil sin ningún diff en archivos rastreados ([Manual Thin-Repo y Swarm Join](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)).
- **Meta-enjambres multi-IDE entre dispositivos y equipos (en Git plano):** Ejecuta Claude Code, Codex, Antigravity, Cursor, Gemini CLI y OpenClaw juntos — en un portátil, en varias máquinas o en un equipo distribuido — sin servidor cloud ni base de datos. Descubrimiento ambiental de pares, verificaciones previas de coherencia en `<200ms`, bloqueos de propiedad de archivos, worktrees Git enlazados y referencias Git firmadas coordinan agentes en paralelo sin conflictos de fusión ([Manual de Meta-enjambre Local](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Manual de Administración Multiusuario](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)).
- **Verificación criptográfica de PR (`Verified by SwarmCNS`) y revisión entre modelos:** Termina con los falsos "listo" y las aprobaciones automáticas de PR generados por IA. Cada tarea completada lleva un recibo de prueba SHA-256 a prueba de manipulaciones ligado a los archivos exactos modificados, revisión opcional entre modelos `Writer != Auditor` para que un modelo nunca califique su propio código, controles ciegos y una GitHub Action de 5 líneas que bloquea PR sin verificar o fuera de alcance antes del merge ([Manual de Pruebas de PR y Confianza](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Manual de Verificación entre Modelos](../../docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)).
- **Rebobinado temporal, memoria negativa y reversión causal de decisiones:** Recupérate con limpieza cuando un agente se atasca o una decisión arquitectónica resulta incorrecta. `cns rewind` revierte intentos fallidos guardando "Memoria Negativa" estructurada para que el siguiente agente no repita el mismo error, y la reversión causal de decisiones deshace trabajo dependiente sin sobrescribir commits humanos ([Manual de Worktrees y `cns rewind`](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [Manual de Ciclo de Vida Autónomo](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).
- **Memoria Git sin costo, recuperación Hebbian GraphRAG y control de frescura:** Nunca pierdas el contexto arquitectónico al reiniciar un chat. SwarmCNS versiona decisiones, especificaciones y conocimiento del equipo directamente en Git, los indexa localmente con recuperación Hebbian GraphRAG auto-reforzante (`cns recall`) que aprende qué correcciones y rutas de diseño funcionan realmente, y comprueba si los documentos exportados siguen respaldados por decisiones vigentes con `cns resolve` — sin costos de bases vectoriales (visualizable en vivo con mapa de calor de fuerza de aristas en el Panel **Graphs → Memoria Hebbiana**) ([Manual de Fábrica de Conocimiento](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Tour del Panel](../../docs/DASHBOARD_TOUR.md)).
- **Registro de seguimientos sin pérdidas y cadenas en segundo plano multiflujo:** Deja de perder tareas pendientes y decisiones abiertas en el historial del chat. SwarmCNS recopila y rastrea automáticamente seguimientos duraderos entre chats, Panel, MCP y Autopilot (`cns followon`), y permite que un solo orquestador ejecute cadenas secuenciales en segundo plano (`cns chain`) sin supervisión manual de prompts ([Manual de Ciclo de Vida Autónomo](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Manual del Orquestador de Programas](../../docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)).
- **Autopilot constitucional, flujos componibles, equipos y paneles dialécticos (opcionales):** Usa tarjetas Git ligeras sin burocracia cuando programas en solitario y activa la orquestación autónoma solo cuando la necesites. Pasa a un Autopilot acotado de múltiples oleadas (bucles de autorreparación, topes de gasto, mantenimiento automático a `$0` y Constitución de IA humana) junto con flujos YAML reutilizables, equipos especialistas con asientos humanos y paneles de revisión dialéctica de varias rondas para destrabar diseños o errores complejos ([Manual de Flujos, Equipos y Paneles](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Manual de Descubrimiento Disruptivo](../../docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)).
- **Backends de almacenamiento acoplables y aislamiento multisilo:** Empieza con Markdown plano en Git sin configuración, o conecta repositorios complementarios, bases SQLite locales o plugins personalizados cuando el equipo necesite límites de datos estrictos. Hojas de ruta públicas, notas privadas de dirección y silos por departamento conviven en un mismo espacio de trabajo — con aislamiento automático de visibilidad en CLI, Panel, búsqueda y MCP para que los datos restringidos nunca se filtren ([Guía de Sustrato de Almacenamiento](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)).
- **Guardarraíles verificados matemáticamente y Sim-Lab de estrés a `$0`:** Mientras muchas herramientas confían la seguridad a prompts, SwarmCNS la hace cumplir mecánicamente. Los bloqueos críticos, límites de privacidad y frenos de presupuesto están respaldados por pruebas Lean 4 verificadas por máquina, modelos de concurrencia TLA+ y un Sim-Lab de gemelo digital integrado a `$0` — probado con 20–50 agentes concurrentes sin pérdida de reclamos, sin corrupción de estado y con parada global `<= 5s` ([Verificación y Pruebas](../../docs/VERIFICATION.md) · [Manual de Verificación Formal](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)).
- **FinOps empírico, comparativas de stacks por rol y radar de deriva sin ruido:** Descubre qué modelos aportan valor real en lugar de adivinar. Compara modelos por costo real por tarjeta verificada (con ratio de aciertos de caché de prompts y retrabajo), ejecuta comparativas directas entre configuraciones de roles (`cns bakeoff`), enruta tareas entre 12 proveedores LLM con topes duros en USD y activa alertas opcionales de bajo ruido ante cambios incompatibles en CLIs, protocolos o SDKs (`cns upstream`) ([Manual de Sala de Control y FinOps](../../docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Manual del Radar de Deriva Upstream](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **Más allá del código — operaciones de empresa, bases de conocimiento, flotas de bots y enjambres científicos:** SwarmCNS también funciona en repositorios que no son de código. Gestiona pipelines CRM, triaje de correo y soporte, monitores sociales/comunitarios, bases de conocimiento personales o corporativas y herramientas OpenAPI en modo simulación por defecto dentro de flujos en cuarentena — o habilita módulos opcionales para enjambres de demostración de teoremas Lean 4, bucles experimentales AutoResearch y seguimiento estructurado de teorías ([Manual de Bots Externos](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [Manual de CRM y Operaciones](../../docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Manual de Experimentos y AutoResearch](../../docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)).
- **Panel offline en 14 idiomas, sala de control en terminal y MCP/ACP nativo:** Supervisa toda tu flota en un Panel local rápido sin CDN (14 idiomas, incluidos árabe y hebreo RTL, Kanban, Mapa de Metro, Grafo de Conocimiento y resolvedor de conflictos entre pares en vivo) o en la terminal (`cns top`), y conecta cualquier IDE o framework de agentes mediante MCP y ACP con privilegios mínimos ([Tour del Panel](../../docs/DASHBOARD_TOUR.md) · [Manual MCP Chief of Staff](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)).
- **Privacidad local-first, sandboxing zero-trust y libertad Fair Source:** Diseñado desde el primer día para repositorios reales de producción y uso comercial. Cuatro posturas de privacidad mantienen la estrategia privada, PII y secretos fuera de Git público; los colaboradores no confiables ejecutan en sandboxes OCI reforzados; y Fair Source (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge) mantiene SwarmCNS **100% gratis para uso interno**, desde creadores independientes hasta grandes empresas ([SECURITY.md](../../SECURITY.md) · [Guía clara de licencias](../../docs/LICENSING.md)).

---

## Inicio Rápido (60 Segundos)

Requiere **Git** y **Python 3.10+** (`PyYAML`) en macOS o Linux.

```sh
# 1. Instala la CLI de SwarmCNS y el servidor MCP desde PyPI
pip install swarmcns

# 2. Init Thin-Repo (<80 líneas, cero Python embebido; añade --vendor para repos aislados)
cns init --repo .

# 3. Crea un épico y luego crea, reclama, verifica con pruebas reales y libera una tarjeta de trabajo
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "Core App"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Implement auth"
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/auth.py
cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q
cns release S1-01 --agent agent-1 --status done --note "Verified tests" --epic specs/EPIC_001_APP

# 4. En un segundo portátil: únete con consentimiento y cero diff (sync refs/cns/* auto + solo lectura en fork)
cns join
cns board tail

# 5. Abre el Panel local en vivo (solo loopback 127.0.0.1)
cns ui
```

También puedes pegar el **[Prompt de Inicio](../../instructions/GET_STARTED_PROMPT.md)** en cualquier agente de código (o probar primero en una copia aislada con el **[Prompt de Prueba en Seco](../../instructions/DRY_RUN_PROMPT.md)**). Consulta **[QUICKSTART.es.md](QUICKSTART.es.md)** y **[docs/INSTALLATION.md](../../docs/INSTALLATION.md)** para la configuración completa, plugins de IDE y actualizaciones seguras.

**Compatible con:** Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Cognition Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Block Goose · Sourcegraph Amp · VS Code / GitHub Copilot · Claude Desktop · Nous Research Hermes · LangGraph · CrewAI · Google ADK · OpenAI Agents SDK · PydanticAI · y cualquier cliente MCP o ACP.

---

## Formas de usar SwarmCNS

**Núcleo ligero por defecto** — empieza con tarjetas Git simples y activa la revisión entre modelos, equipos especialistas, flujos o Autopilot solo cuando tu proyecto lo requiera:

- **Desarrollador individual:** Conserva decisiones, historial, worktrees enlazados y Memoria Negativa de `cns rewind` en Git para no perder contexto entre reinicios de chat ([Guía de Usuario](../../docs/USER_GUIDE.md) · [Manual de Worktrees y `cns rewind`](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)).
- **Meta-enjambre multi-IDE:** Ejecuta varios IDEs y chats en paralelo sobre un mismo repositorio con bloqueos atómicos de archivo, tableros de traspaso en vivo y sandboxing zero-trust ([Manual de Meta-enjambre Local](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Modelo de Seguridad](../../SECURITY.md)).
- **Equipos, flujos y paneles de revisión (opcional):** Añade equipos de agentes preconfigurados, personas especialistas de solo lectura, paneles dialécticos de varias rondas y flujos YAML reutilizables ([Manual de Flujos, Equipos, Personas y Paneles](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md)).
- **Centro de bots externos (más allá del código):** Dirige puentes de correo, vigilantes sociales, pipelines CRM y alertas de soporte a colas de triaje en cuarentena para que colaboren sin permiso de escritura directo en el repositorio ([Manual de Bots Externos](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [Manual de Bandeja y Puente de Correo](../../docs/handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)).
- **Autopilot opcional y mantenimiento a `$0`:** Avanza con seguridad por los Niveles de Autonomía 0–5 bajo una Constitución de IA humana, topes de presupuesto y parada `<= 5s` — o pruébalo todo offline a `$0` en el **[Laboratorio de Pruebas Avanzadas](../../examples/advanced-test-lab/README.md)** ([Manual de Ciclo de Vida Autónomo](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).

### Elige tu nivel de autonomía (Niveles 0–5)

| Nivel | Modo | Cómo empiezas | Guardarraíles clave |
| :--- | :--- | :--- | :--- |
| **0–1** | **Memoria Git individual y cola guiada** | `cns new` → `claim` → `verify` → `release` | Sin burocracia, bloqueos atómicos de archivo, recibos SHA-256 |
| **2** | **Enjambres coordinados, equipos y paneles** | `/swarm`, `/cns-flow`, `/cns-panel`, `cns teams` | Bloqueos disjuntos de archivos, personas revisoras de solo lectura, puntos de control humanos |
| **3–4** | **Autopilot canario y multioleada acotado** | `/cns-autopilot dry-run` → `start --once` | Worktrees aislados, topes de gasto, verificación entre modelos, parada `<= 5s` |
| **5** | **Autopilot continuo guiado por reflejos** | `cns reflex eval` + `cns service install` | Constitución de IA humana, reversión de decisiones, límites estrictos de aprobación humana |

---

## Capacidades de la plataforma de un vistazo

| Capacidad | Qué te ofrece SwarmCNS | Profundizar |
| :--- | :--- | :--- |
| **Verificado formalmente y probado bajo estrés** | **95 módulos de prueba Lean 4** (`795` teoremas públicos / `975` en total, `0 sorry`, `0 axiom`), **15 modelos de concurrencia TLA+** (`30` configuraciones), controles estáticos `<1s`, Sim-Lab de gemelo digital integrado a `$0` (`cns sim-lab`) y pruebas de escala con 20–50 agentes sin pérdida de reclamos ni corrupción de estado. | [docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [Manual de Verificación Formal](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **Servidor MCP y ACP nativo** | Servidor MCP `stdio` y HTTP local sin dependencias que expone **`90` herramientas en `7` perfiles de privilegios mínimos** (perfil compacto de `20` herramientas por defecto más perfil acotado `cloud_worker` de `14`), `16` preajustes de IDE/cliente, recetas de frameworks y `cns acp serve` nativo. | [Manual MCP Chief of Staff](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [Perfiles MCP](../../docs/CLI_REFERENCE.md#least-privilege-mcp-profiles--tool-tiers) |
| **Plugins oficiales de IDE y actualizaciones seguras** | Instalación sin conflictos en **10 ecosistemas de IDE** con comandos nativos `/cns*`, habilidades bajo demanda (`0` carga permanente de contexto) y actualización no destructiva `--upgrade` en `<5s`. | [docs/INSTALLATION.md](../../docs/INSTALLATION.md) · [Manual de Plugins de IDE](../../docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **Recuperación GraphRAG local y búsqueda rápida** | SQLite FTS5 local (`0o600`) + recuperación de grafo a 2 saltos (`cns recall`) y búsqueda instantánea de tarjetas (`cns find`) con particionado estricto de privacidad entre espacios públicos y privados. | [Manual de Fábrica de Conocimiento](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Manual de Recuperación](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **Módulos componibles, plantillas y backends** | Núcleo sin dependencias (`PyYAML` + stdlib de Python), backends acoplables Git/SQLite/plugin, `8` módulos de dominio opcionales (Autopilot, Theory, Lean 4, Experiments, Releases, CRM/Ops, GitHub, Trackers), planos YAML reutilizables y **52 Manuales Operativos**. | [Mapa de Plataforma](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [52 Manuales](../../docs/handbooks/README.md) |

---

## Novedades en `v2.10.1`

- **Rotación de tablero prioritaria sin pérdidas, enrutamiento por canal de épica y endurecimiento de escala (`v2.10.1`):** Protege los mensajes críticos, directivas, escalados, del propietario y `needs_human` sin confirmar frente a la rotación de ruido y las pérdidas de sincronización remota, enruta las publicaciones multi-agente/sin conexión con `--to-epic` hacia `epic:<EPIC_ID>` en lugar de `@all`, añade escaneos de cursor de directivas `O(M+S)` y observadores de tablero controlados por `stat`, poda conflictos ambientales resueltos con un TTL de archivo configurable de 24 h, cambia `/api/board/archive` con filtro privado a paginación por transmisión inversa, elimina el límite de `6,143` puertos de worktree mediante `--allocate-ports` opcional (manteniendo intactos los puertos de carrera) y reemplaza expresiones regulares gigantes de ID privados por comparadores `frozenset` en `O(tokens)` — con cero sobrecarga en repositorios pequeños de Git plano ([`CHANGELOG.md#2101--2026-12-26`](../../CHANGELOG.md#2101--2026-12-26)).

- **Protocolo SwarmCNS™ Hub, CLI `cns hub`, Atestaciones OIDC y 6 Nuevas Pruebas Formales (`v2.10.0`):** Conecta cualquier repositorio público a **[hub.swarmcns.ai](https://hub.swarmcns.ai)** mediante `cns/hub.yaml` opcional, la CLI `cns hub` con protección SSRF, el reportero Apache-2.0 de atestaciones OIDC + Sigstore (`actions/cns-hub-report/`), 6 nuevas pruebas Lean 4 (`#90`–`#95` → `95` módulos / `795` públicos / `975` teoremas), `CnsHubCredLedger.tla` (`#15`), auditoría Lean 4 reforzada contra metaprogramación (`modules/lean/lean_audit.py`), instalación por etiqueta exacta (`scripts/install.py --ref` / `--released`), enlaces **Hub ↗**, **About ↗** y **♥ Support ↗** en 14 idiomas en el Panel, y el Manual `#51` ([Manual de SwarmCNS Hub](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md) · [`CHANGELOG.md#2100--2026-12-26`](../../CHANGELOG.md#2100--2026-12-26)).

- **Reconciliación `DOC-12` sin falsos positivos y comandos `--moved-to` válidos (`v2.9.1`):** Elimina advertencias falsas de `DOC-12` por etiquetas genéricas del repositorio, palabras de QA/migración y citas explícitamente pospuestas, y asegura que cada sugerencia incluya `--moved-to <EPIC_ID>/<CARD_ID>` ([`CHANGELOG.md#291--2026-12-26`](../../CHANGELOG.md#291--2026-12-26)).

- **Modo Carrera de Worktrees, Auditoría de Merges y Paquete Herdr (`v2.9.0`):** Compite con múltiples worktrees aislados desde un commit de bifurcación inmutable con rangos de puertos localhost disjuntos, modo verificador de solo lectura, copias de seguridad automáticas `refs/cns-backups/*`, clasificación por recibos SHA-256 y merge atómico CAS — junto con `cns merge-audit` offline, un plugin ligero `Apache-2.0` para Herdr y exportación `herdr-dagr` filtrada por privacidad ([Manual de Carreras de Worktree y Herdr](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)).
- **Panel Progresivo Sub-500ms, Vista de Carreras y Canvas Hebbiano Pulido:** `cns ui` en vivo sirve una interfaz ligera con caché inmutable de recursos, carga inicial compacta de Resumen, hidratación en segundo plano con esqueletos por pestaña, atribución FinOps más rápida, sección **Carreras de worktree y puertos** en 14 idiomas, colores `light-dark()` resueltos en Sistema/Oscuro/Claro, controles macro y **Leyenda** desplegable ([Tour del Panel](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)).

- **Grafo de Memoria Hebbiana en Canvas HiDPI y `DOC-05` silencioso (`v2.8.1`):** **Grafos → Memoria Hebbiana** ahora usa un Canvas 2D HiDPI fluido con lentes distintas, límite de aristas, 5 filtros de relación, Vista Macro de Épicas, 3 paneles de análisis y avisos `INFO` discretos para épicas históricas completadas ([Tour del Panel](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#281--2026-12-25`](../../CHANGELOG.md#281--2026-12-25)).

- **Thin-Repo por defecto, sincronización `refs/cns/*` y `cns join` cero-diff (`v2.8.0`):** `cns init` escribe solo cuatro archivos declarativos Apache-2.0 / del usuario (`<80` líneas, cero Python embebido; `--vendor` sigue siendo opcional), habilita la sincronización entre máquinas con respaldo de solo lectura en forks y añade `cns join` y `cns board tail` ([Manual Thin-Repo y Swarm Join](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](../../CHANGELOG.md#280--2026-12-25)).

### Lanzamientos recientes

- **Relleno histórico automático único de memoria hebbiana y `cns recall --backfill-hebbian` (`v2.7.6`):** Los repositorios existentes siembran automáticamente las rutas de citas estructurales de épicos completados con marca temporal real y aislamiento estricto `PRIV-06`/multi-scope, además del arranque de épico en el Inicio Rápido y la inferencia automática de `--stage` en `cns new` ([Manual de Recall](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#276--2026-12-25`](../../CHANGELOG.md#276--2026-12-25)).

- **Refuerzo directo de citas hebbianas en `cns release --status done` y `cns claim --recall` opcional (`v2.7.5`):** Al completar una tarjeta se refuerzan directamente sus citas estructurales verificadas sin exigir una consulta `cns recall` previa en los últimos 15 minutos (excluyendo ruido `owns_paths` con estricto aislamiento `PRIV-06` y límites anti-cámara de eco), además de recuperación opcional vía `cns claim --recall` (`recall.on_claim: true` o MCP `cns_claim(recall=True)`) ([Manual de Recall](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#275--2026-12-25`](../../CHANGELOG.md#275--2026-12-25)).

- **Grafo interactivo de Memoria Hebbiana en el Panel (`v2.7.4`):** Explora tu red de memoria GraphRAG local en **Graphs → Memoria Hebbiana** con calor de refuerzo hebbiano en vivo (`1.0× Frío` → `2.0× Mielinizado`, semivida de 90 días), grosor por peso efectivo, lentes **Semántico + Calientes**, **Rutas calientes** y **Completo + Código compartido**, resaltado de consultas sin mutar pesos, anillos de procedencia y soporte RTL en 14 idiomas ([Tour del Panel](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#274--2026-12-25`](../../CHANGELOG.md#274--2026-12-25)).

- **Auditoría `DOC-24` acotada, aviso de cadena de suministro y estabilidad CI (`v2.7.3`):** `cns doctor` limita las comprobaciones MCP globales (`DOC-24`) a entradas de SwarmCNS y tokens `cns_mcp_*`, la documentación advierte contra rankings de skills de terceros y se corrigieron fallos intermitentes de CI ([`CHANGELOG.md#273--2026-12-22`](../../CHANGELOG.md#273--2026-12-22)).

- **Limpieza automática de centinelas, Memoria con `Abrir tarjeta`, protección Kanban y Next Batch (`v2.7.2`):** Limpieza automática de centinelas completados, acciones `<10ms`, búsqueda de **Memoria** con botones **Abrir tarjeta / spec / decisión**, cola desplegable de 5 grupos **Next Batch**, protección Kanban y ayuda de precios FinOps en los 14 idiomas ([`CHANGELOG.md#272--2026-12-21`](../../CHANGELOG.md#272--2026-12-21)).

- **Migración heredada segura, lectura dual de plugins y equivalencia funcional (`v2.7.1`):** Resolución compartida `_cns/`/`_eos/` en todos los plugins, protección de carpetas históricas en `cns migrate`, pre-chequeo `DOC-20` y verificación obligatoria de equivalencia ([`CHANGELOG.md#271--2026-12-21`](../../CHANGELOG.md#271--2026-12-21)).

- **Agentes remotos y en la nube en 7 plataformas (`v2.7.0`):** Adaptadores listos para usar (`cns cloud init`) para Antigravity Remote, Claude Code Cloud, Codex Cloud, Cursor Cloud, GitHub Copilot Coding Agent, Devin y OpenHands, con perfil MCP `cloud_worker` (`14` herramientas, `88` en total), higiene de secretos `DOC-24`, PRs sin conflictos y simulación `$0` ([Manual de Workers en la Nube y Sandboxes](../../docs/handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [`CHANGELOG.md#270--2026-12-21`](../../CHANGELOG.md#270--2026-12-21)).

- **Facturación por suscripción en FinOps y mejoras de verificación (`v2.6.3`):** Alterna entre vistas `api` y `subscription` (`API-equiv est.`), excluye rutas autorreferenciales en recibos de verificación y refresca al instante los ajustes del repositorio padre ([`CHANGELOG.md#263--2026-12-20`](../../CHANGELOG.md#263--2026-12-20)).

- **Caché de arranque en caliente, FinOps más preciso y guía MCP (`v2.6.2`):** Añadió indexación de instantáneas en una sola pasada, caché privada en disco `0o600`, caché `ETag`/`304` en vistas secundarias, autorreparación de denominadores de caché de prompts, aislamiento de transcripciones de repositorios hermanos, filtro `--since-days`, desglose de gasto sin atribuir y conteos actualizados en [`docs/AGENT_PERMISSIONS.md`](../../docs/AGENT_PERMISSIONS.md) ([`CHANGELOG.md#262--2026-12-20`](../../CHANGELOG.md#262--2026-12-20)).
- **Controles de seguridad de Doctor y caché de Ajustes (`v2.6.1`):** Añadió comprobaciones de solo lectura en `cns doctor` para ramas Git locales sin fusionar (`DOC-22`) y rutas `~/` sin expandir en configuraciones MCP de IDE (`DOC-23`), caché aislada por lector para Ajustes del Panel, plantillas Sim-Lab actualizadas y verificación estática de higiene en las páginas de entrada ([`CHANGELOG.md#261--2026-12-20`](../../CHANGELOG.md#261--2026-12-20)).

- **Backends de almacenamiento acoplables, aislamiento multisilo y frescura de fuentes (`v2.6.0`):** Mantén Git plano sin configuración por defecto o monta repositorios Git complementarios, bases SQLite locales y plugins personalizados en todo el flujo — con visibilidad aislada, búsqueda segmentada, verificación de frescura `cns resolve`, Sim-Lab integrado de 4 silos a `$0`, descubrimiento automático de espacios MCP y aceleraciones de 3.5×–8× en rutas críticas ([Guía de Sustrato de Almacenamiento](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md) · [`CHANGELOG.md#260--2026-12-19`](../../CHANGELOG.md#260--2026-12-19)).

- **Refuerzo de privacidad, confianza y auditoría (`v2.5.2`):** Controles de privacidad fail-closed en todos los enlaces de tarjeta, hooks Git reales a nivel de blob, limpieza de claves secretas `age` y resolución confiable de `ssh-keygen` ([`CHANGELOG.md#252--2026-12-18`](../../CHANGELOG.md#252--2026-12-18)).
- **Hooks de OpenCode, analítica de caché de prompts y Panel en segundo plano (`v2.5.1`):** Plugin nativo de ciclo de vida para OpenCode, ratios de acierto de caché de prompts en FinOps, importación automática opcional de costos de IDE y servicio local opcional para mantener el Panel siempre activo ([`CHANGELOG.md#251--2026-12-17`](../../CHANGELOG.md#251--2026-12-17)).
- **Radar opcional de deriva upstream (`v2.5.0`):** Supervisión de bajo ruido para cambios incompatibles en CLIs, protocolos y SDKs con mantenimiento gradual mediante Draft PRs y pruebas canario semanales contra SDKs reales ([`CHANGELOG.md#250--2026-12-16`](../../CHANGELOG.md#250--2026-12-16) · [Manual del Radar de Deriva Upstream](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **Compuerta de coherencia previa, inicio ligero y recetas de frameworks (`v2.4.0`–`v2.4.1`):** Comprobaciones rápidas entre proyectos (`cns preflight`), configuración ligera por defecto, avisos de solapamiento, sellos de frescura de fuentes, QA local en Devcontainer y recetas para LangGraph, CrewAI, Google ADK y OpenAI Agents SDK ([`CHANGELOG.md#240--2026-12-16`](../../CHANGELOG.md#240--2026-12-16)).
- **Cadenas de enjambre, seguimientos duraderos y GraphRAG auto-reforzante (`v2.3.0`–`v2.3.3`):** Cadenas en segundo plano multiflujo (`cns chain`), seguimiento sin pérdidas (`cns followon`), lotes unificados de triaje (`cns next`), separación de notas en borrador y revisadas, y recuperación GraphRAG validada por utilidad ([`CHANGELOG.md#230--2026-12-14`](../../CHANGELOG.md#230--2026-12-14)).
- **Descubrimiento ambiental multi-chat, puente OpenAPI y mantenimiento automático a `$0` (`v2.2.0`–`v2.2.4`):** Negociación automática de solapamientos entre chats (`cns ambient`), enrutamiento OpenAPI en simulación por defecto (`cns openapi`), limpieza automática segura (`cns housekeep`) y concesiones Git remotas ([`CHANGELOG.md#223--2026-12-14`](../../CHANGELOG.md#223--2026-12-14)).
- **Mantente al día:** Suscríbete a los anuncios y feeds Atom en **[https://updates.swarmcns.ai](https://updates.swarmcns.ai)** o consulta el historial técnico completo en **[CHANGELOG.md](../../CHANGELOG.md)**.

---

## CLI Esencial (6 Comandos Diarios)

| Comando | Propósito |
| :--- | :--- |
| `cns join` / `cns board tail` | Unirse a un clon nuevo sin diff y traer los últimos mensajes remotos del tablero |
| `cns ready --epic specs/EPIC_001_APP` | Lista las tarjetas de trabajo con todas sus dependencias resueltas |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | Bloquea atómicamente una tarjeta y declara los archivos propios |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | Registra un recibo de verificación SHA-256 a prueba de manipulaciones |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | Libera el bloqueo y marca el trabajo como completado |
| `cns recall "auth token" --limit 8` / `cns digest --strategy` | Busca en la memoria GraphRAG local o genera un resumen estratégico |
| `cns chain status` / `cns followon list` / `cns doctor` | Revisa cadenas en segundo plano, seguimientos o la salud del repositorio |

```sh
# Únete a un clon sin diff, obtén el tablero remoto y ejecuta el bucle diario
cns join
cns board tail
cns ready --epic specs/EPIC_001_APP
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/app.py
cns release S1-01 --agent agent-1 --status done --note "Tests green" --epic specs/EPIC_001_APP
cns checkpoint --epic specs/EPIC_001_APP

# Cadenas multiflujo, seguimientos duraderos, resumen estratégico y radar upstream opcional
cns chain status
cns followon list
cns digest --strategy
cns upstream status
```

Consulta cada subcomando, operación del tablero Meta-enjambre, verificación de sandbox y bandera MCP en la **[Referencia CLI completa (`docs/CLI_REFERENCE.md`)](../../docs/CLI_REFERENCE.md)**.

---

## Licencia Fair Source, Cómo se Construyó y Comunidad

### Licencia Fair Source (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge)

- **100% gratis para uso personal, académico, de investigación e interno de empresa:** Personas, startups y corporaciones pueden usar SwarmCNS libremente (`FSL-1.1-Apache-2.0`, `Copyright (c) 2026 Nova Spivack`) en repositorios personales o comerciales, con conversión automática a **`Apache-2.0`** tras 2 años ([LICENSE](../../LICENSE) · [Guía clara de licencias (`docs/LICENSING.md`)](../../docs/LICENSING.md)).
- **Componentes Edge bajo `Apache-2.0`:** Las CI Actions que interactúan con el repositorio (`actions/cns-proof-check/`), plugins de IDE (`plugins/`), habilidades y plantillas de CI (`examples/ci/`) se distribuyen bajo **`Apache-2.0`**. *(Las versiones históricas `<= v1.10.x` permanecen bajo `AGPL-3.0-only`; licencias comerciales OEM o alojadas disponibles en **[support@swarmcns.ai](mailto:support@swarmcns.ai)**.)*
- **Límites operativos:** SwarmCNS es un plano de control local nativo en Git: cada escritura de archivo es atómica ante fallos, los checkpoints multiarchivo son actualizaciones coordinadas de escritor único y el Panel local se enlaza estrictamente a loopback (`127.0.0.1` / `localhost` / `::1`) en modo solo lectura salvo que se pase `--writable` ([Arquitectura](../../docs/ARCHITECTURE.md) · [Modelo de Seguridad](../../SECURITY.md)).

### Cómo se construyó SwarmCNS y procedencia multi-agente

SwarmCNS nació tras escribir aproximadamente **15 millones de líneas de código con agentes** entre Cursor, Claude Code, Codex y Antigravity — y después usar el propio SwarmCNS para coordinar Meta-enjambres multi-IDE sobre su propio código. Creado y mantenido por **Nova Spivack**, SwarmCNS ha sido construido en colaboración por:

1. **Antigravity** — Constructor principal y orquestador de Meta-enjambres multi-agente desde SwarmCNS `v0.1` hasta `v2.10.1`, liderando la CLI nativa en Git, el servidor MCP, el Panel local, los módulos opcionales y la suite de verificación formal.
2. **Claude Code** — Codesarrollo multi-IDE, aportes al módulo opcional Theory & Reasoning y pruebas multisesión.
3. **Codex** — Pruebas de coordinación multi-IDE, refinamiento de la CLI y revisiones de código.
4. **Grok Build (antes Cursor)** — Pruebas de coordinación multi-IDE, integración de espacio de trabajo e iteración de interfaz.

### Contribuciones, Seguridad y Comunidad

- **Contribuir y reportar fallos de seguridad:** Los Pull Requests son bienvenidos bajo **[CONTRIBUTING.md](../../CONTRIBUTING.md)** y **[CLA.md](../../CLA.md)**; envía reportes de seguridad o soporte privado a **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](../../SECURITY.md)).
- **Apoya a SwarmCNS™:** SwarmCNS y SwarmCNS Hub son infraestructura abierta y gratuita. Apoya el desarrollo y el alojamiento mediante **[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** o una propina en **USDT (Ethereum / ERC-20)** a `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([QR y detalles](https://hub.swarmcns.ai/about#support)).
- **Estrella, registro y debate:** **[Dale estrella a este repo](https://github.com/swarmcns/swarmcns)** · **[Regístrate en updates.swarmcns.ai](https://updates.swarmcns.ai)** · **[Únete a GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions)**.
