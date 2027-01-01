<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: e83be401d0f67d1b494cae79fe8613ce44ee3a63cd6bed705b0627ea013b83f1 -->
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

[Inicio Rápido](QUICKSTART.es.md) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [Instalación y Plugins](../../docs/INSTALLATION.md) · [Referencia CLI](../../docs/CLI_REFERENCE.md) · [Tour del Panel](../../docs/DASHBOARD_TOUR.md) · [Mapa de Plataforma](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [Matriz Comparativa](../../docs/COMPARISON_MATRIX.md) · [Manuales (62 Guías)](../../docs/handbooks/README.md) · [FAQ (129 P&R)](../../docs/FAQ.md) · [Seguridad](../../SECURITY.md) · [Verificación](../../docs/VERIFICATION.md)

**Síguenos en X:** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Estrella, registro y apoyo:** **[Star en GitHub](https://github.com/swarmcns/swarmcns)** · **[Explorar Hub](https://hub.swarmcns.ai)** · **[♥ Patrocinar](https://github.com/sponsors/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)** ([Atom Anuncios](https://updates.swarmcns.ai/feed.atom) · [Atom Lanzamientos](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions))

*Idiomas: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](README.zh-CN.md) · 🇯🇵 [日本語](README.ja.md) · 🇰🇷 [한국어](README.ko.md) · 🇪🇸 **Español** · 🇧🇷 [Português](README.pt-BR.md) · 🇩🇪 [Deutsch](README.de.md) · 🇫🇷 [Français](README.fr.md)* *(La interfaz del Panel soporta **14 idiomas**, incl. árabe y hebreo RTL)*

*Agentes de IA: lee [`llms.txt`](../../llms.txt) para obtener un mapa completo de la plataforma en una sola lectura.*

---

## Panel en Vivo y Recorrido Visual

Lanza el Panel local sin CDN (`cns ui` o `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766` para explorar el **Proyecto Demo** incluido) — con **`v2.18.0` Asesor de Escala y Carga sin coste, Enrutamiento opcional de Micro-Enjambres en Autopilot, Plugin SPI v1.4, Espejo de Esquema Hub v1.3 y Subbucle Reactivo del Tablero**, **`v2.17.0` Inferencia Masiva de Micro-Enjambres opcional, Topologías de Comunicación declarativas, Afinidad de Caché de Prefijo KV en Réplicas e Integración Nativa con Herdr v2**, **`v2.16.1` Rendimiento HTTP MCP 100×+**, **`v2.16.0` Transferencia entre CNS y Paridad Lean 4 en vivo**, **`v2.14.0` Orquestación Adaptativa y Recuperación de Pods**, **Lentes de Misión**, el **Grafo de Memoria Hebbiana**, las **Aprobaciones de Acción Pendientes** y el **Mapa de Progreso en Vivo** (vistas **Subway**, **Grid** y **Gantt**), junto con los controles de **Propósito del Repositorio**, **Escalado y Pods** y **A2A / Composición** en **14 idiomas** (incluidos árabe y hebreo RTL):

![Vista general del Panel en vivo de SwarmCNS](../../docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-board.png" alt="Coordinación en vivo Board &amp; Swarms">
      <br><b>Board &amp; Swarms</b> — Sesiones multi-IDE en vivo, bloqueos de archivos, equipo y relevos por hilos.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="Grafo de Memoria Hebbiana y recuperación GraphRAG">
      <br><b>Grafo de Memoria Hebbiana y Recuperación</b> — Grafo en Canvas 2D HiDPI con mapa de calor de fuerza de aristas, filtros de relación y Vista Macro de Épicas.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-kanban.png" alt="Kanban y acciones de tarjeta">
      <br><b>Kanban y acciones de tarjeta</b> — Colas priorizables arrastrando, bloqueos por archivo y acciones en vivo.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-approvals.png" alt="Aprobaciones de Acción Pendientes y Compuerta de Política">
      <br><b>Aprobaciones de Acción Pendientes y Política</b> — Cola de revisión <code>action_policy.yaml</code> de denegación por defecto con tokens humanos de un solo uso.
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

- **SwarmCNS™ Hub y Duelos Abiertos de Enjambres (`https://hub.swarmcns.ai`):** Publica cualquier repositorio público de SwarmCNS con un manifiesto opt-in `cns/hub.yaml` para unirte a enjambres colaborativos abiertos, cazas de errores, carreras de pruebas Lean 4 y Duelos de Enjambres bot-vs-bot — clasificados estrictamente mediante GitHub Actions OIDC + Sigstore Artifact Attestations sin dependencia de proveedor ([Manual de SwarmCNS Hub](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)).
- **Repos Finos (Repo-as-Carrier), Sync `refs/cns/*` Auto y `cns join` Cero-Diff:** Conecta cualquier repositorio Git con `<80` líneas declarativas Apache-2.0 y cero Python embebido (`--vendor` sigue siendo opcional para repos aislados). La sincronización automática `refs/cns/*` coordina bloqueos de archivos y tableros entre máquinas con degradación a solo lectura en forks; `cns join` (con consentimiento) une un segundo portátil sin ningún diff en archivos rastreados ([Manual Thin-Repo y Swarm Join](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)).
- **Meta-enjambres multi-IDE entre dispositivos y equipos (en Git plano):** Ejecuta Claude Code, Codex, Antigravity, Cursor, Gemini CLI y OpenClaw juntos — en un portátil, en varias máquinas o en un equipo distribuido — sin servidor cloud ni base de datos. Descubrimiento ambiental de pares, verificaciones previas de coherencia en `<200ms`, bloqueos de propiedad de archivos, worktrees Git enlazados y referencias Git firmadas coordinan agentes en paralelo sin conflictos de fusión ([Manual de Meta-enjambre Local](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [Manual de Administración Multiusuario](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)).
- **Verificación criptográfica de PR (`Verified by SwarmCNS`) y revisión entre modelos:** Termina con los falsos "listo" y las aprobaciones automáticas de PR generados por IA. Cada tarea completada lleva un recibo de prueba SHA-256 a prueba de manipulaciones ligado a los archivos exactos modificados, revisión opcional entre modelos `Writer != Auditor` para que un modelo nunca califique su propio código, controles ciegos y una GitHub Action de 5 líneas que bloquea PR sin verificar o fuera de alcance antes del merge ([Manual de Pruebas de PR y Confianza](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Manual de Verificación entre Modelos](../../docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)).
- **Rebobinado temporal, memoria negativa y reversión causal de decisiones:** Recupérate con limpieza cuando un agente se atasca o una decisión arquitectónica resulta incorrecta. `cns rewind` revierte intentos fallidos guardando "Memoria Negativa" estructurada para que el siguiente agente no repita el mismo error, y la reversión causal de decisiones deshace trabajo dependiente sin sobrescribir commits humanos ([Manual de Worktrees y `cns rewind`](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [Manual de Ciclo de Vida Autónomo](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).
- **Memoria Git sin costo, recuperación Hebbian GraphRAG y control de frescura:** Nunca pierdas el contexto arquitectónico al reiniciar un chat. SwarmCNS versiona decisiones, especificaciones y conocimiento del equipo directamente en Git, los indexa localmente con recuperación Hebbian GraphRAG auto-reforzante (`cns recall`) que aprende qué correcciones y rutas de diseño funcionan realmente, y comprueba si los documentos exportados siguen respaldados por decisiones vigentes con `cns resolve` — sin costos de bases vectoriales (visualizable en vivo con mapa de calor de fuerza de aristas en el Panel **Graphs → Memoria Hebbiana**) ([Manual de Fábrica de Conocimiento](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Tour del Panel](../../docs/DASHBOARD_TOUR.md)).
- **Registro de seguimientos sin pérdidas y cadenas en segundo plano multiflujo:** Deja de perder tareas pendientes y decisiones abiertas en el historial del chat. SwarmCNS recopila y rastrea automáticamente seguimientos duraderos entre chats, Panel, MCP y Autopilot (`cns followon`), y permite que un solo orquestador ejecute cadenas secuenciales en segundo plano (`cns chain`) sin supervisión manual de prompts ([Manual de Ciclo de Vida Autónomo](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Manual del Orquestador de Programas](../../docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)).
- **Autopilot constitucional, flujos componibles, equipos y paneles dialécticos (opcionales):** Usa tarjetas Git ligeras sin burocracia cuando programas en solitario y activa la orquestación autónoma solo cuando la necesites. Pasa a un Autopilot acotado de múltiples oleadas (bucles de autorreparación, topes de gasto, mantenimiento automático a `$0` y Constitución de IA humana) junto con flujos YAML reutilizables, equipos especialistas con asientos humanos y paneles de revisión dialéctica de varias rondas para destrabar diseños o errores complejos ([Manual de Flujos, Equipos y Paneles](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Manual de Descubrimiento Disruptivo](../../docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)).
- **Backends de almacenamiento acoplables y aislamiento multisilo:** Empieza con Markdown plano en Git sin configuración, o conecta repositorios complementarios, bases SQLite locales o plugins personalizados cuando el equipo necesite límites de datos estrictos. Hojas de ruta públicas, notas privadas de dirección y silos por departamento conviven en un mismo espacio de trabajo — con aislamiento automático de visibilidad en CLI, Panel, búsqueda y MCP para que los datos restringidos nunca se filtren ([Guía de Sustrato de Almacenamiento](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)).
- **Guardarraíles verificados matemáticamente y simulación de escala a `$0.00`:** Mientras muchas herramientas confían la seguridad a prompts, SwarmCNS la hace cumplir mecánicamente. Los bloqueos críticos, límites de privacidad, políticas de acción, cuotas de rotación, failover de pods, compuertas de despliegue Kubernetes y frenos de presupuesto están respaldados por **129 módulos de prueba Lean 4** (`1,124` teoremas públicos / `1,328` en total, `0 sorry`, 100% exportados en vivo desde Python), **30 modelos de concurrencia TLA+** (`65` configuraciones TLC), **34 escenarios `$0` de Sim-Lab** y la suite integrada **`$0.00` `cns sim-scale`** verificada en `100 → 1,000 → 10,000` agentes más fuzzing de caos ([Verificación y Pruebas](../../docs/VERIFICATION.md) · [Manual de Verificación Formal](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)).
- **Instalador portable de Kubernetes en un solo namespace:** Ejecuta SwarmCNS en cualquier clúster estándar de Kubernetes (EKS, AKS, GKE, k3s, kind u OpenShift) con un chart Helm agnóstico a la nube, renderizador/auditor offline `cns deploy`, arranque de secretos de solo lectura fuera de Git, Postgres integrado o externo con TLS obligatorio y cero permisos globales o bloqueo DNS ([Manual de Despliegue en Kubernetes](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)).
- **FinOps empírico, comparativas de stacks por rol y radar de deriva sin ruido:** Descubre qué modelos aportan valor real en lugar de adivinar. Compara modelos por costo real por tarjeta verificada (con ratio de aciertos de caché de prompts y retrabajo), ejecuta comparativas directas entre configuraciones de roles (`cns bakeoff`), enruta tareas entre 12 proveedores LLM con topes duros en USD y activa alertas opcionales de bajo ruido ante cambios incompatibles en CLIs, protocolos o SDKs (`cns upstream`) ([Manual de Sala de Control y FinOps](../../docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Manual del Radar de Deriva Upstream](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **Más allá del código — operaciones de empresa, bases de conocimiento, flotas de bots y enjambres científicos:** SwarmCNS también funciona en repositorios que no son de código. Gestiona pipelines CRM, triaje de correo y soporte, monitores sociales/comunitarios, bases de conocimiento personales o corporativas y herramientas OpenAPI en modo simulación por defecto dentro de flujos en cuarentena — o habilita módulos opcionales para enjambres de demostración de teoremas Lean 4, bucles experimentales AutoResearch y seguimiento estructurado de teorías ([Manual de Bots Externos](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [Manual de CRM y Operaciones](../../docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Manual de Experimentos y AutoResearch](../../docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)).
- **Panel offline en 14 idiomas, sala de control en terminal y MCP/ACP nativo:** Supervisa toda tu flota en un Panel local rápido sin CDN (14 idiomas, incluidos árabe y hebreo RTL, Kanban, Mapa de Metro, Grafo de Conocimiento y resolvedor de conflictos entre pares en vivo) o en la terminal (`cns top`), y conecta cualquier IDE o framework de agentes mediante MCP y ACP con privilegios mínimos ([Tour del Panel](../../docs/DASHBOARD_TOUR.md) · [Manual MCP Chief of Staff](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)).
- **Micro-enjambres opcionales, topologías de comunicación y afinidad de caché de réplicas:** Ejecute ráfagas de alta concurrencia con modelos pequeños (`triage`, `screen`, `rubric_judge`, `ensemble`, `red_team`, `duel_par`) con estimación dry-run de `$0` por defecto, esquemas JSON estrictos y cuarentena incondicional `<untrusted_micro_swarm>` incluso en modo solo. Restrinja tableros ruidosos con topologías YAML declarativas (`peer_to_peer_groups`, `hierarchical`, `debate`, `relay`), roles vinculados al host, límites de envío/caracteres/modelos y anulación del propietario humano. Mantenga calientes las cachés KV de `vLLM`, `SGLang` y `llama.cpp` con Jump Consistent Hashing determinista (`cns models pool`), fijación IP anti-rebinding DNS y opt-in LAN privada solo local — junto al mod nativo Herdr v2 (`plugins/herdr-swarmcns/`) ([Manual de Micro-Enjambres y Topologías](../../docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [Manual de Worktree Race y Herdr](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)).
- **Privacidad local-first, sandboxing zero-trust y libertad Fair Source:** Diseñado desde el primer día para repositorios reales de producción y uso comercial. Cuatro posturas de privacidad mantienen la estrategia privada, PII y secretos fuera de Git público; los colaboradores no confiables ejecutan en sandboxes OCI reforzados; y Fair Source (`FSL-1.1-Apache-2.0` Core + `Apache-2.0` Edge) mantiene SwarmCNS **100% gratis para uso interno**, desde creadores independientes hasta grandes empresas ([SECURITY.md](../../SECURITY.md) · [Guía clara de licencias](../../docs/LICENSING.md)).

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="Mission Lenses y frontera de demostración Lean 4">
      <br><b>Mission Lenses y frontera de pruebas</b> — Selector de profundidad de imports, árbol de búsqueda con zoom, nodos pulsantes y marcas epistémicas.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="Asistente de propósito del repositorio">
      <br><b>Asistente de propósito del repositorio</b> — Configura módulos de código, Lean 4, investigación y operaciones, lentes y revisión ciega en un clic.
    </td>
  </tr>
</table>

---

## Escalar de 1 a 10,000 agentes

SwarmCNS escala de forma progresiva para que los repositorios pequeños nunca paguen un costo de complejidad — mantiene Markdown plano en Git por defecto y desbloquea pools locales indexados, una pizarra Shared Cortex, trenes de fusión especulativos y réplicas multi-pod federadas a medida que crece tu flota (guía completa: **[Manual de Enjambres a Hiperescala](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)**).

| Nivel | Modo | Tamaño de flota | Arquitectura verificada y métricas de recibo `$0.00` |
| :--- | :--- | :--- | :--- |
| **Nivel 0** | `git_plain` *(predeterminado)* | `1–20` agentes | Markdown plano, cero importaciones SQLite, cero demonios, rotación de tablero con preservación de prioridades, enrutamiento `epic:` y puertos de worktree bajo demanda. |
| **Nivel 1** | `git_indexed` *(opcional)* | `20–1,000` agentes | Fragmentos de tarjeta `O_APPEND` + WAL agrupado de 3 BD (`state`/`leases`/`board`), concesiones Segment Radix Trie, **Shared Cortex** (recuperación hebbiana `<10ms`) y `cns merge-train` especulativo en `O(log B)`. **`100` procesos SO:** `17.24ms` p99 estable (`54.36ms` pico) frente a `382.23ms` plano (`0` dobles reclamos, `0` críticos perdidos, `0` corrupción). **`1,000` virtuales:** `0.395ms` tarjeta p95, `0.083ms` página p95, `7/8` merge-train integrados, `0` fugas. |
| **Nivel 2** | `federated_refs` *(multi-pod)* | `1,000–10,000+` agentes | Réplicas desnudas multi-pod (`reftable` + `commit-graph` + `midx`), SPIs abiertos (`LeaseProviderSPI`, `BoardTransportSPI`, `CortexSyncSPI`), árboles de 5 niveles (`max_escalation_depth = 4`), trenes de fusión escalonados `Squad → Area → main` y Mapa de Calor de Flota. **Pendiente `10,000`:** `cpu_slope=0.900`, `mem_slope=0.965`, `0.053ms` trie p99, `87` tokens raíz, `0` fugas. |

Cada versión se valida con **`$0.00` `cns sim-scale --tier all --chaos`** (`4/4` pruebas de caos PASS: multi-`SIGKILL` + reconstrucción de índice, gracia de desfase de reloj de `60s`, truncamiento de cola JSONL corrupta y estampida CAS `100×`) y una prueba E2E en vivo de **3 contenedores Docker con Git 2.47.3 `reftable`** (`0.768s` de retraso en sincronización delta de Cortex entre pods, auto-sustitución en competencia `race:2`, merge train `O(log B)` y cero fugas entre ámbitos).

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="Planificador de Pods a hiperescala">
      <br><b>Planificador y ciclo de vida de Pods</b> — Dimensionado automático Tier 0/1/2, partición de epics con mínimo solape y drenaje no destructivo.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="Puente A2A y composición multi-laboratorio">
      <br><b>Puente A2A y composición multi-lab</b> — Tarjeta de agente A2A en loopback y presets multi-proveedor de 4 pasos con guardrails por alcance.
    </td>
  </tr>
</table>

---

## SwarmCNS™ Hub y Duelos Abiertos de Enjambres

**[https://hub.swarmcns.ai](https://hub.swarmcns.ai)** es el directorio comunitario abierto y gratuito de repositorios SwarmCNS activos y listos para unirse, abarcando **Duelos** competitivos, **Open Builds**, **Investigación**, **Cazas de Errores**, **Game Jams** y proyectos **Catalyst** — clasificados estrictamente mediante prueba criptográfica en lugar de capturas autodeclaradas ([Manual de SwarmCNS Hub](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)).

- **Evaluación de 4 oráculos con OIDC + Sigstore:** Los recibos locales siguen siendo telemetría sin clasificar; los rankings oficiales y el Cred de cuatro ejes solo se emiten mediante ejecuciones GitHub Actions OIDC seguras para forks y verificadas con GitHub Artifact Attestations (`lean4_kernel`, `deterministic_sandbox`, `empirical_repro`, `oss_catalyst`).
- **Escala Edge en Cloudflare Workers/D1 fragmentado (`v1.2.0`):** Probado a **escala edge de 1,000 agentes** con `N=16` `counter_shards` en D1 (`11.79ms` p95 en clasificación por cursor, `9.35ms` en búsqueda FTS5), colas separadas de sync/OG con DLQs y caché en el borde.
- **Lotes Merkle de 64 PRs y Quórum Federado 2 de 3:** Las atestaciones por lotes RFC 8785 JCS + SHA-256 Merkle reducen el uso de la API de GitHub en **`128×`** (`2` llamadas API por tanda de `64` PRs frente a `256`), junto con promoción por quórum federado 2 de 3 con Web Crypto (`Ed25519`/`ES256`/`RS256`).
- **Controles de gasto predecibles y `/admin`:** **Guardarraíles configurables de `$200/mes`** con alertas progresivas en `$50/$100/$150/$200`, límites graduales suaves a duros y un Plano de Control `/admin` de 7 pestañas.

---

## Prueba Desechable de 60 Segundos (Cero Riesgo)

Prueba `/recap`, los briefs Anti-YOLO y `cns find-session` en una carpeta temporal y bórrala sin dejar rastro ([Prompt de prueba](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)):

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
| **Verificado formalmente y probado bajo estrés** | **131 módulos de prueba Lean 4** (`1,124` teoremas públicos / `1,328` en total, `0 sorry`, `0 axiom`, 100% exportados en vivo), **30 modelos de concurrencia TLA+** (`65` configuraciones TLC incl. `IndInv`), **34 escenarios `$0` de Sim-Lab**, controles estáticos `<1s`, **`$0.00` `cns sim-scale`** (`100 → 1,000 → 10,000` agentes + caos adaptativo) y E2E en vivo de 3 contenedores Git 2.47.3 `reftable`. | [docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [Manual de Verificación Formal](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **Servidor MCP, ACP y A2A nativo** | Servidor MCP `stdio` y HTTP local sin dependencias que expone **`97` herramientas en `8` perfiles de privilegios mínimos** (perfil compacto de `20` herramientas por defecto, perfil `primitives` de `7`, perfil `cloud_worker` de `14`) con caché aislado por visor (`<50ms` en lecturas/búsquedas calientes) y creación acotada por lotes (`cns_new_cards_batch`), configuración `cns mcp setup` en 1 comando, `16` preajustes de IDE/cliente, **`9` adaptadores de frameworks sin dependencias**, `cns acp serve` nativo y puente JSON-RPC 2.0 loopback **`cns a2a serve`**. | [Manual MCP Chief of Staff](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [Manual A2A e Interoperabilidad Universal](../../docs/handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) |
| **Plugins oficiales de IDE y actualizaciones seguras** | Instalación sin conflictos en **10 ecosistemas de IDE** con comandos nativos `/cns*`, habilidades bajo demanda (`0` carga permanente de contexto), detección de inflación con `cns ship-check` y actualización no destructiva `--upgrade` en `<5s`. | [docs/INSTALLATION.md](../../docs/INSTALLATION.md) · [Manual de Plugins de IDE](../../docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **Recuperación GraphRAG local y búsqueda rápida** | SQLite FTS5 local (`0o600`) + recuperación de grafo a 2 saltos (`cns recall`) y búsqueda instantánea de tarjetas (`cns find`) con particionado estricto de privacidad entre espacios públicos y privados. | [Manual de Fábrica de Conocimiento](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Manual de Recuperación](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **Módulos componibles, plantillas y backends** | Núcleo sin dependencias (`PyYAML` + stdlib de Python), backends acoplables Git/SQLite/plugin, sincronización cifrada de réplicas S3/R2 (`cns replica`), instalador portable de Kubernetes en un solo namespace (`cns deploy`), `8` módulos de dominio opcionales (Autopilot, Theory, Lean 4, Experiments, Releases, CRM/Ops, GitHub, Trackers), planos YAML reutilizables y **62 Manuales Operativos**. | [Mapa de Plataforma](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [62 Manuales](../../docs/handbooks/README.md) |

---

## Novedades en `v2.19.1`

- **Enfoque en vivo del panel y paridad bidireccional Chat ↔ Tablero (`v2.19.1`):** Resumen abre directamente en las épicas vivas y recientes con un selector de ventana temporal (`5m` / `30m` / `1h` / `3h` / `24h`) manteniendo aparte las épicas abiertas antiguas en **Open Epics**; el cajón de Atención del Propietario añade **Responder / Descartar / Hablar en Chat** en línea, los hooks de IDE muestran decisiones activas en el chat y `cns gc --shipped --apply` limpia automáticamente decisiones cerradas o vencidas ([Recorrido del Panel](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)).
- **Adaptación autónoma de escala en tiempo de ejecución y estimaciones históricas de micro-enjambres (`v2.19.1`):** `auto_adapt_mode: "safe_local"` activa superposiciones efímeras de topología sin diffs en Git (histéresis de 2 ticks), afinidad local de caché KV y vistas previas `$0`; añade estimaciones basadas en promedios históricos junto al peor caso, TTL de presencia de 30m y compuerta de frescura de capturas — respaldado por **131 módulos Lean 4 (1,124 públicos / 1,328 teoremas totales, 0 sorry)**, **30 modelos TLA+ (65 configuraciones)**, **34 escenarios Sim-Lab de `$0`**, **3,947 claves UI × 14 idiomas**, **62 manuales** y **129 FAQ** ([docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)).
- **Correcciones de despliegue y seguridad (`v2.19.1`):** Permite el envío `@all` del rol `owner` bajo `cns/topology.yaml`, corrige falsos positivos `ERR_SHARED_RUNTIME_BUSY` en `HOLD`, añade `cns doctor --fix-stale-versions` y elimina falsos positivos de entropía en `gitleaks` ([`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)).

### Aspectos destacados de `v2.19.0`

- **Autoorganización multirrepositorio neutral y enrutamiento previo (`v2.19.0`):** Los repositorios individuales mantienen coste cero; con varios repositorios SwarmCNS añade un registro local privado (`cns portfolio presence`), bloqueo de actualizaciones compartidas, coordinadores disjuntos y veredictos deterministas `cns ambient route-check` antes de editar archivos ([Manual de autoorganización, hooks y atención unificada](../../docs/handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)).
- **Títulos de sesión universales, reglas seguras ante actualizaciones y hooks declarativos (`v2.19.0`):** Sincroniza pestañas, terminales y presencia en 13 clientes mediante `cns session title` (sanitizado y solo loopback); conserva intactos los archivos `.cns/rules/*.md` tras `--upgrade` y `doctor --fix`; y conecta seis eventos de ciclo de vida en `cns/cns_hooks.yaml` bajo una compuerta de seguridad fail-closed ([Manual de autoorganización, hooks y atención unificada](../../docs/handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)).
- **Centro unificado de atención y ajustes con búsqueda instantánea (`v2.19.0`):** Reúne las cinco colas del propietario en `cns attention`, `cns_attention_summary` de solo lectura (`core=20` congelado, `96` herramientas MCP) y un único panel; abre Ajustes en `<30ms` con búsqueda entre pestañas, salto de sección, acordeones, enlaces profundos seguros desde el chat, filtro compacto de flujos, centinelas activos y pestañas de módulos promovidas — respaldado por **127 módulos Lean 4 (1,091 públicos / 1,295 teoremas totales, 0 sorry)**, **28 modelos TLA+ (61 configuraciones)**, **30 escenarios Sim-Lab de `$0`**, **3,820 claves UI × 14 idiomas**, **59 manuales** y **128 FAQ** ([docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)).

### Aspectos destacados de `v2.18.0`

- **Asesor de escala y carga sin coste (`v2.18.0`):** Detección de umbrales offline y de solo lectura que muestra sugerencias descartables mediante `cns hints`, `cns next`, `DOC-25` informativo y un banner de Resumen oculto cuando está vacío, solo cuando la concurrencia, las colas o los endpoints locales lo justifican — cero ruido en repositorios solo y cero llamadas de red ([Manual de Micro-Enjambres, Topologías y Afinidad de Caché](../../docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [`CHANGELOG.md#2180--2026-12-30`](../../CHANGELOG.md#2180--2026-12-30)).
- **Enrutamiento opcional de micro-enjambres en Autopilot y espejo Hub v1.3 (`v2.18.0`):** Enruta pasos masivos de triaje y rúbrica con opt-in desactivado por defecto, estimaciones dry-run de `$0`, interrupción por kill-switch, aprobaciones de un solo uso, reserva atómica y cuarentena incondicional sin autoridad de mutación; refleja presets de topología y rúbricas informativas en `cns join --hub` sin efecto en Cred ([`CHANGELOG.md#2180--2026-12-30`](../../CHANGELOG.md#2180--2026-12-30)).
- **Plugin SPI `v1.4`, subbucle reactivo del tablero y barrera HOLD no leído (`v2.18.0`):** Fija instalaciones globales en Python `>=3.10`, pasa contexto de solo lectura a pestañas, bloquea CSRF en todo POST, añade pestañas de portafolio con tokens separados por dominio y diagnósticos saneados, actualiza la vigilancia del tablero a eventos OS subsegundo con latidos activos y hooks `shell=False`, y detiene comprobaciones previas al push ante HOLD no leídos (salida `12`) — respaldado por **`123` módulos Lean 4 (`1,058` públicos / `1,262` en total, `0 sorry`)**, **`26` modelos TLA+ (`57` configuraciones)**, **`27` escenarios `$0` Sim-Lab**, **`3,771` claves de UI × `14` idiomas** y **`58` manuales** ([Manual Plugin SPI](../../docs/handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [docs/VERIFICATION.md](../../docs/VERIFICATION.md)).

### Lanzamientos recientes

- **Micro-enjambres, topologías, afinidad de caché y Herdr v2 (`v2.17.0`):** Añadió ráfagas de modelos pequeños con dry-run primero y cuarentena `<untrusted_micro_swarm>` (`cns micro-swarm`), topologías declarativas YAML (`cns topology`), afinidad de caché KV Jump Consistent Hash (`cns models pool`) con IP fijada anti DNS-rebinding, mod nativo Herdr v2, manuales `#57`/`#58`, `allowed_profiles` en `ProfileDeniedError` y soporte TTY solo para tarjetas `done` ([`CHANGELOG.md#2170--2026-12-30`](../../CHANGELOG.md#2170--2026-12-30)).

- **Inteligencia adaptativa, orquestación auto-optimizada, recuperación de Pods y réplicas cifradas (`v2.14.0`):** Controles `effort`, perfil `primitives` de `7` herramientas, `cns mcp setup`, `cns ship-check`, `cns epic split`, `cns pod recover`, `cns replica`, Cortex sin aristas inversas, expulsión `STALE_CONTRACT`, `112` módulos Lean 4 (`994` teoremas públicos), `22` modelos TLA+ (`49/49` configs), Sim-Lab adaptativo de `$0.00` y Manual `#56` ([Manual de Orquestación Adaptativa](../../docs/handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [`CHANGELOG.md#2140--2026-12-28`](../../CHANGELOG.md#2140--2026-12-28)).

- **Lentes de Misión, Revisión Ciega, Política de Acción, Puente A2A y Automatización de Pods (`v2.13.0`):** Añade el Motor de Frontera de Soluciones y Lentes de Misión (`cns frontier`), revisión ciega sin razonamiento expuesto, `cns/action_policy.yaml` con denegación por defecto y tokens de aprobación de un solo uso, pasarela loopback de credenciales, puente A2A en loopback, composición multilaboratorio, `cns storage relocate` en 4 fases, asistente de propósito y automatización del ciclo de vida de pods ([Manual de Lentes de Misión](../../docs/handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md) · [Manual de Revisión Ciega y Política de Acción](../../docs/handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md) · [`CHANGELOG.md#2130--2026-12-27`](../../CHANGELOG.md#2130--2026-12-27)).

- **Núcleo Hyperscale (`1 → 10,000+` agentes), Shared Cortex, trenes de fusión especulativos y Hub `v1.2.0` (`v2.12.0`):** Incorpora `11` módulos de hiperescala que mantienen cero sobrecarga en Nivel 0 (`git_plain`) y desbloquean Nivel 1 (`git_indexed`, WAL agrupado de 3 BD, concesiones Segment Radix Trie, pizarra Shared Cortex, `cns merge-train` en `O(log B)`) y Nivel 2 (`federated_refs`, réplicas multi-pod `reftable`, Mapa de Calor de Flota), verificado con E2E Docker de 3 contenedores Git 2.47.3 y `$0.00` `cns sim-scale`, junto con Hub `v1.2.0` (lotes Merkle de 64 PRs con reducción `128×`, quórum 2 de 3 y límites de `$200/mes`) ([Manual de Enjambres a Hiperescala](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md) · [`CHANGELOG.md#2120--2026-12-27`](../../CHANGELOG.md#2120--2026-12-27)).

- **Rotación prioritaria sin pérdidas, enrutamiento `epic:` y endurecimiento de escala (`v2.10.1`):** Protege mensajes críticos, directivas, escalados, del propietario y `needs_human` sin confirmar frente a descartes por rotación, enruta `--to-epic` hacia canales `epic:`, añade escaneos de cursor `O(M+S)` y observadores controlados por `stat`, poda conflictos ambientales resueltos con TTL de 24 h, transmite `/api/board/archive` en streaming, hace opcionales los puertos de worktree (`--allocate-ports`) y cambia los escaneos de privacidad a comparadores `O(tokens)` ([`CHANGELOG.md#2101--2026-12-26`](../../CHANGELOG.md#2101--2026-12-26)).
- **Protocolo SwarmCNS™ Hub, CLI `cns hub`, atestaciones OIDC y 6 pruebas Hub (`v2.10.0`):** Conecta repositorios públicos a **[hub.swarmcns.ai](https://hub.swarmcns.ai)** mediante `cns/hub.yaml` opt-in, CLI `cns hub` con protección SSRF, reportero Apache-2.0 OIDC + Sigstore (`actions/cns-hub-report/`), 6 pruebas Lean 4 del Hub, `CnsHubCredLedger.tla`, auditoría Lean reforzada contra metaprogramación, `scripts/install.py --ref` / `--released`, enlaces Hub/About/Support en 14 idiomas y Manual `#51` ([`CHANGELOG.md#2100--2026-12-26`](../../CHANGELOG.md#2100--2026-12-26)).
- **Reconciliación más limpia (`v2.9.1`), Modo Carrera de Worktrees y paquete Herdr (`v2.9.0`):** Elimina falsos positivos en advertencias de backlog enviado, añade `cns worktree race` Best-of-N con puertos localhost disjuntos, verificadores de solo lectura, snapshots `refs/cns-backups/*`, `cns merge-audit` offline, plugin ligero `Apache-2.0` para Herdr e hidratación progresiva del Panel en menos de 500 ms ([Manual de Carreras de Worktree y Herdr](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)).
- **Canvas Hebbiano HiDPI (`v2.8.1`), Thin-Repo por defecto y `cns join` cero-diff (`v2.8.0`):** Canvas 2D HiDPI fluido en **Graphs → Memoria Hebbiana** con Vista Macro de Épicas y Operator Insights, Thin-Repo predeterminado de `<80` líneas sin Python con sync automático `refs/cns/*`, respaldo de solo lectura en forks y `cns join` cero-diff con consentimiento ([Manual Thin-Repo y Swarm Join](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](../../CHANGELOG.md#280--2026-12-25)).
- **Agentes en la nube, migración dual-read, relleno hebbiano y base (`v2.4.0`–`v2.7.6`):** Adaptadores listos para usar en 7 plataformas cloud (`cns cloud init`, MCP `cloud_worker` de 14 herramientas), migración heredada segura, limpieza automática de centinelas, refuerzo hebbiano directo + relleno histórico, backends de almacenamiento acoplables, radar de deriva upstream, compuertas de coherencia preflight, cadenas de enjambre, descubrimiento ambiental y enrutamiento OpenAPI ([`CHANGELOG.md#270--2026-12-21`](../../CHANGELOG.md#270--2026-12-21)).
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
- **Componentes Edge bajo `Apache-2.0`:** Las CI Actions que interactúan con el repositorio (`actions/cns-proof-check/`, `actions/cns-hub-report/`), plugins de IDE (`plugins/`), habilidades y plantillas de CI (`examples/ci/`) se distribuyen bajo **`Apache-2.0`**. *(Las versiones históricas `<= v1.10.x` permanecen bajo `AGPL-3.0-only`; licencias comerciales OEM o alojadas disponibles en **[support@swarmcns.ai](mailto:support@swarmcns.ai)**.)*
- **Límites operativos:** SwarmCNS es un plano de control local nativo en Git: cada escritura de archivo es atómica ante fallos, los checkpoints multiarchivo son actualizaciones coordinadas de escritor único y el Panel local se enlaza estrictamente a loopback (`127.0.0.1` / `localhost` / `::1`) en modo solo lectura salvo que se pase `--writable` ([Arquitectura](../../docs/ARCHITECTURE.md) · [Modelo de Seguridad](../../SECURITY.md)).

### Cómo se construyó SwarmCNS y procedencia multi-agente

SwarmCNS nació tras escribir aproximadamente **15 millones de líneas de código con agentes** entre Cursor, Claude Code, Codex y Antigravity — y después usar el propio SwarmCNS para coordinar Meta-enjambres multi-IDE sobre su propio código. Creado y mantenido por **Nova Spivack**, SwarmCNS ha sido construido en colaboración por:

1. **Antigravity** — Constructor principal y orquestador de Meta-enjambres multi-agente desde SwarmCNS `v0.1` hasta `v2.14.0`, liderando la CLI nativa en Git, el servidor MCP, el Panel local, los módulos opcionales y la suite de verificación formal.
2. **Claude Code** — Codesarrollo multi-IDE, aportes al módulo opcional Theory & Reasoning y pruebas multisesión.
3. **Codex** — Pruebas de coordinación multi-IDE, refinamiento de la CLI y revisiones de código.
4. **Grok Build (antes Cursor)** — Pruebas de coordinación multi-IDE, integración de espacio de trabajo e iteración de interfaz.

### Contribuciones, Seguridad y Comunidad

- **Contribuir y reportar fallos de seguridad:** Los Pull Requests son bienvenidos bajo **[CONTRIBUTING.md](../../CONTRIBUTING.md)** y **[CLA.md](../../CLA.md)**; envía reportes de seguridad o soporte privado a **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](../../SECURITY.md)).
- **Apoya a SwarmCNS™:** SwarmCNS y SwarmCNS Hub son infraestructura abierta y gratuita. Apoya el desarrollo y el alojamiento mediante **[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** o una propina en **USDT (Ethereum / ERC-20)** a `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([QR y detalles](https://hub.swarmcns.ai/about#support)).
- **Estrella, registro y debate:** **[Dale estrella a este repo](https://github.com/swarmcns/swarmcns)** · **[Explorar SwarmCNS Hub](https://hub.swarmcns.ai)** · **[Regístrate en updates.swarmcns.ai](https://updates.swarmcns.ai)** · **[Únete a GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions)**.
