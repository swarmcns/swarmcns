<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: 372a0792e2cd8ba75daa47a36fb9a7ff40a816caf4099cb46acd82b850b5714f -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — El sistema nervioso central para agentes de programación con IA](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): Plano de control nativo de Git para agentes de programación con IA

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)

**SwarmCNS™ evita que los agentes de programación con IA pierdan el contexto al reiniciar un chat o sobrescriban el trabajo de los demás, desde un desarrollador en su portátil hasta miles de agentes activos las 24 horas en una empresa.** Tus herramientas de IA escriben el código; SwarmCNS las coordina en archivos Git planos con memoria compartida, bloqueos de archivos, pruebas verificadas y controles humanos: sin servidor en la nube, sin base de datos y gratis para uso personal y comercial.

```sh
pip install swarmcns
cns init --repo .
cns ui
```

[Inicio rápido](../../QUICKSTART.md) · [**Directorio de capacidades**](../../docs/CAPABILITIES.md) · [Recorrido por el panel](../../docs/DASHBOARD_TOUR.md) · [Comparativa](../../docs/COMPARISON_MATRIX.md) · [Seguridad](../../SECURITY.md) · [Las 62 guías](../../docs/handbooks/README.md)

*Idiomas: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](./README.zh-CN.md) · 🇯🇵 [日本語](./README.ja.md) · 🇰🇷 [한국어](./README.ko.md) · 🇪🇸 **Español** · 🇧🇷 [Português](./README.pt-BR.md) · 🇩🇪 [Deutsch](./README.de.md) · 🇫🇷 [Français](./README.fr.md)* *(La interfaz del panel admite **14 idiomas**, incluidos árabe y hebreo RTL · Agentes de IA: leed [`llms.txt`](../../llms.txt))*

---

![Vista general del panel local en vivo de SwarmCNS](../../docs/images/dashboard-overview.png)
*Panel local sin CDN (`cns ui`) para seguir el trabajo activo, obtener resúmenes instantáneos de contexto, mapas de dependencias y aprobaciones del propietario — consulta el [Recorrido por el panel](../../docs/DASHBOARD_TOUR.md).*

---

## Por qué equipos y empresas adoptan SwarmCNS

Adopta SwarmCNS sin cambiar de proveedor de IA, levantar una base de datos SaaS ni atar tu organización de ingeniería a una sola plataforma. Empieza con un desarrollador en 60 segundos y escala hasta un plano de control empresarial usando los mismos archivos Git planos.

| Modo operativo | Configuración | Para quién es | Cómo funciona |
| :--- | :--- | :--- | :--- |
| **1. Local individual** | 1 IDE en 1 portátil | Desarrolladores individuales | Guarda decisiones, tareas activas y resúmenes instantáneos en Git para que los reinicios de chat nunca borren el contexto ([Inicio rápido](../../QUICKSTART.md)). |
| **2. Varios IDE en un dispositivo** | IDE y chats en paralelo sobre 1 repo | Desarrolladores avanzados y líderes técnicos | Comparte memoria y bloqueos atómicos de archivos entre Claude Code, Codex, Cursor y Antigravity para que las sesiones paralelas no choquen ([Metaswarm local](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md)). |
| **3. Varios dispositivos y equipos distribuidos** | Compañeros y portátiles vía Git | Equipos de ingeniería y proyectos OSS | Sincroniza el estado compartido mediante referencias ocultas de Git sin servidor central, con respaldo de solo lectura seguro para forks y controles de PR verificados ([Administración multiusuario](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)). |
| **4. Remoto 24/7 y nube empresarial** | CI, Kubernetes y destinos personalizados | Organizaciones reguladas y equipos de plataforma | Ejecuta agentes siempre activos en Kubernetes de un solo espacio de nombres o en cualquier nube interna mediante el DeployTarget SPI conectable ([DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [Guía de Kubernetes](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)). |

- **Escala de 1 a más de 10 000 agentes sin complejidad añadida:** Markdown en Git plano por defecto; grupos indexados, trenes de fusión y réplicas federadas multipod solo cuando tu flota crece.
- **Sin dependencia de proveedores:** Conéctate mediante 97 herramientas MCP en 8 perfiles de mínimo privilegio, ACP nativo y A2A local con 19 habilidades bajo demanda para IDE y Plugin SPI 1.5.
- **Seguridad verificada formalmente, no solo prompts:** Las reglas clave de bloqueo, privacidad y conmutación por error están respaldadas por **132 módulos de prueba en Lean 4** (`1,131` teoremas públicos / `1,335` en total, `0 sorry`), **30 modelos TLA+** (`65` configuraciones) y un **interruptor de parada global en `<= 5s`** ([Verificación](../../docs/VERIFICATION.md)).
- **Control humano total y gratis para uso empresarial interno:** Fair Source (`FSL-1.1-Apache-2.0`, se convierte automáticamente a `Apache-2.0` tras 2 años; los plugins de borde y las CI Actions son `Apache-2.0`), cero llamadas externas en la nube por defecto y puertas de aprobación controladas por humanos ([Licencia](../../docs/LICENSING.md)).

*Compatible con: Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Goose · Amp · VS Code / Copilot · Hermes · LangGraph · CrewAI · Google ADK · PydanticAI · y cualquier cliente MCP, ACP o A2A.*

---

## Inicio rápido (60 segundos)

Requiere **Git** y **Python 3.10+** (`PyYAML`). Instala una sola vez, inicializa un Thin Repo ligero (cuatro archivos declarativos, sin Python integrado) y abre el panel local en loopback:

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

Una vez conectado, dile a cualquier agente de IA *"card this in your CNS"* o ejecuta `/recap` para recargar el contexto en menos de 15 segundos; también puedes pegar el [prompt de inicio](../../instructions/GET_STARTED_PROMPT.md) (o probar en una copia con el [prompt de ensayo](../../instructions/DRY_RUN_PROMPT.md)). Para instalaciones aisladas con archivos locales, plugins de IDE y actualizaciones seguras, consulta la [Guía de instalación](../../docs/INSTALLATION.md).

<details>
<summary><b>Prueba desechable de 60 segundos (sin riesgo — se elimina sin dejar rastro)</b></summary>

Prueba la captura, `/recap` instantáneo y los resúmenes de decisión marcados por riesgo dentro de una carpeta temporal ([prompt completo para agentes](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)), o explora el **Demo Project** sintético incluido con `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766`.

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

## Panel en vivo y recorrido visual

El panel local sin CDN y en 14 idiomas escucha estrictamente en loopback (`127.0.0.1`) y funciona en modo de solo lectura salvo que se indique `--writable`. Explora Kanban, Board & Swarms, Atención del propietario, FinOps, Orquestación y el modo claro en el [Recorrido por el panel](../../docs/DASHBOARD_TOUR.md).

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-recap-drawer.png" alt="Panel desplegable de resumen humano instantáneo">
      <br><b>Resumen humano instantáneo</b> — Recarga el contexto completo en menos de 15 segundos con objetivos, decisiones clave, preguntas abiertas y siguientes pasos.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-dag.png" alt="Mapa de dependencias y ruta crítica">
      <br><b>Mapa de dependencias y ruta crítica</b> — Grafo de trabajo con zoom, enfoque en la épica activa, resaltado de ruta crítica y minimapa en vivo.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge-graph.png" alt="Grafo de conocimiento multiescala">
      <br><b>Grafo de conocimiento (Macro / Meso / Micro)</b> — Zoom multiescala que conecta especificaciones, decisiones, tarjetas y evidencia de verificación.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="Grafo de memoria y recuperación local">
      <br><b>Grafo de memoria y recuperación local</b> — Vista en vivo del conocimiento conectado del proyecto, filtros de relación e información operativa.
    </td>
  </tr>
</table>

<details>
<summary><b>Más vistas: lentes de misión, asistente de configuración, planificador de escala y puente A2A</b></summary>

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="Lentes de misión y frontera de pruebas">
      <br><b>Lentes de misión y frontera de pruebas</b> — Sigue árboles de prueba en Lean 4, progresión de experimentos y marcas de verificación.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="Asistente de configuración por propósito del repositorio">
      <br><b>Asistente de propósito del repositorio</b> — Ajusta módulos de programación, Lean 4, investigación y operaciones en un solo clic.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="Planificador de escalado y pods a hiperescala">
      <br><b>Planificador de escala y pods</b> — Dimensiona topologías Tier 0/1/2 y divide épicas con controles limpios de drenaje y colapso.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="Puente A2A y modelos de múltiples laboratorios">
      <br><b>Puente A2A y modelos multilaboratorio</b> — Puente local entre agentes y perfiles de modelos entre proveedores con límites de alcance.
    </td>
  </tr>
</table>

</details>

---

## Qué deja de romperse

- **Los reinicios de contexto ya no borran el progreso:** Las decisiones, tareas activas y la recuperación del grafo local viven en Git, de modo que cada nueva sesión recarga el contexto completo en segundos en lugar de empezar desde cero.
- **Las ediciones en paralelo dejan de chocar:** Los bloqueos atómicos de tarjetas, la propiedad declarada de archivos y los árboles de trabajo Git vinculados impiden que IDE y agentes concurrentes se sobrescriban.
- **Los falsos «terminado» no pasan la revisión:** El trabajo finalizado incluye recibos de prueba SHA-256 vinculados a los archivos asignados, respaldados por auditorías ciegas y verificaciones entre modelos opcionales ([Manual de pruebas de PR](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md)).
- **Los bucles descontrolados dejan de quemar presupuesto:** Vigías de bloqueo, disyuntores de reintento, límites estrictos en USD y un interruptor de parada global en `<= 5s` frenan el gasto innecesario antes de que se propague.
- **Desaparece la dependencia de un proveedor:** Los archivos Git planos, los SPI abiertos y los [flujos de trabajo, equipos, perfiles y paneles de revisión](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) opcionales son portátiles entre cualquier proveedor de IA e IDE.

---

## Escala, seguridad formal y SwarmCNS Hub

SwarmCNS mantiene Markdown en Git plano por defecto para que los repositorios pequeños no paguen sobrecostes, y activa almacenamiento indexado y federación multipod solo cuando tu flota lo necesita ([Manual de enjambres a hiperescala](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)).

| Nivel | Modo | Tamaño de flota | Arquitectura |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *(por defecto)* | `1–20` agentes | Markdown plano, sin importaciones de SQLite, sin demonios, bloqueos atómicos y tableros que preservan prioridades. |
| **Tier 1** | `git_indexed` *(opcional)* | `20–1,000` agentes | Tarjetas fragmentadas, bases WAL agrupadas, concesiones rápidas con trie, memoria de pizarra compartida y trenes de fusión especulativos. |
| **Tier 2** | `federated_refs` *(multipod)* | `1,000–10,000+` agentes | Réplicas Git desnudas multipod, SPI conectables de concesión/tablero/sincronización, trenes de fusión escalonados y mapas de calor de flota. |

Las invariantes centrales de seguridad y enrutamiento están verificadas por **132 módulos de prueba en Lean 4** (`1,131` teoremas públicos / `1,335` en total, `0 sorry`, exportados en vivo desde Python), **30 modelos de concurrencia TLA+** (`65` configuraciones), **35 escenarios Sim-Lab de `$0`**, **3,947 claves de interfaz × 14 idiomas**, **62 manuales operativos** y **129 preguntas frecuentes** ([Verificación y pruebas](../../docs/VERIFICATION.md)). *Nota: la integración continua automatizada comprueba en cada cambio la paridad Python-Lean, las reglas estáticas de seguridad y las simulaciones; la compilación completa de Lean con `lake` requiere una cadena de herramientas Lean 4.*

Únete a enjambres colaborativos públicos y Swarm Duels verificados con OIDC/Sigstore en **[SwarmCNS Hub](https://hub.swarmcns.ai)** ([Manual del Hub](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)). Explora todos los módulos, destinos de despliegue y las 62 guías en el **[Directorio de capacidades](../../docs/CAPABILITIES.md)**.

---

## CLI esencial (6 comandos diarios)

| Comando | Propósito |
| :--- | :--- |
| `cns join` | Unirse con consentimiento y sin cambios a un repositorio clonado, con sincronización automática de referencias ocultas de Git |
| `cns ready --epic specs/EPIC_001_APP` | Listar las tarjetas de trabajo cuyas dependencias están satisfechas |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | Bloquear atómicamente una tarjeta y declarar los archivos asignados |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | Registrar un recibo de verificación SHA-256 a partir de pruebas reales |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | Liberar el bloqueo y marcar la tarea como completada |
| `cns recap` | Mostrar un resumen conciso de contexto en 5 secciones en menos de 15 segundos |

Consulta todos los subcomandos, operaciones del tablero Metaswarm, comprobaciones de sandbox y opciones del servidor MCP en la [Referencia de CLI](../../docs/CLI_REFERENCE.md).

---

## Novedades en `v2.20.0`

- **Kubernetes portátil y `DeployTarget` SPI conectable (`v2.20.0`):** Despliega `cns-mcp` y servicios complementarios en un solo espacio de nombres mediante Helm/OCI con compuertas de seguridad de cierre ante fallos, o conecta cualquier nube o entorno local mediante la `DeployTarget` SPI sin dependencias ([DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).
- **`/recap` legible para humanos, informes de decisión anti-YOLO y panel UX v2:** Recupera el contexto completo en menos de 15 segundos con `/recap` de 5 secciones, 8 indicadores de riesgo de radio de impacto, búsqueda entre sesiones en `<50ms` (`cns find-session`), barra de enfoque persistente, vista general SWR en `<200ms`, detección automática de portafolio y 12 nuevas capturas del panel ([Recorrido por el panel](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).
- **Decisions SPI v1.5 calibrado, seguridad multi-IDE y rendimiento a hiperescala (5,5M archivos):** `DecisionsEngine` cerrado y neutral al dominio, autocomprobación de confianza y autodiagnóstico multi-IDE reforzados, índice de árbol SQLite/FTS5 podado (`tools/list` `<300ms`) y el nuevo [Directorio de capacidades](../../docs/CAPABILITIES.md) ([`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).

Lee el historial completo de versiones en [CHANGELOG.md](../../CHANGELOG.md) o suscríbete en [updates.swarmcns.ai](https://updates.swarmcns.ai).

---

## Licencia Fair Source, cómo se construyó y comunidad

### Licencia empresarial y Fair Source

- **Gratis para uso personal, académico, de investigación y empresarial interno:** El núcleo se distribuye bajo **`FSL-1.1-Apache-2.0`** (`Copyright (c) 2026 Nova Spivack`) y se convierte automáticamente en **`Apache-2.0`** después de 2 años ([LICENSE](../../LICENSE) · [Guía de licencias](../../docs/LICENSING.md)).
- **Componentes de borde bajo `Apache-2.0`:** Las CI Actions, plugins de IDE, habilidades y plantillas de flujos de trabajo cuentan con licencia permisiva **`Apache-2.0`**. Las versiones históricas `<= v1.10.x` siguen siendo `AGPL-3.0-only`.
- **Soporte de plataformas y consultas comerciales:** Nativo en macOS y Linux (Windows compatible con CLI y servicios del Programador de tareas). Para licencias comerciales OEM/alojadas o informes privados de seguridad, escribe a **[support@swarmcns.ai](mailto:support@swarmcns.ai)** ([SECURITY.md](../../SECURITY.md)).

### Cómo se construyó SwarmCNS y procedencia multiagente

Creado y mantenido por **Nova Spivack**, SwarmCNS nació al coordinar cerca de 15 millones de líneas de código generado por agentes, y ahora coordina Metaswarms multi-IDE sobre su propio repositorio:

1. **Antigravity** — Constructor principal y orquestador Metaswarm multiagente desde `v0.1` hasta `v2.20.0`.
2. **Claude Code** — Codesarrollo multi-IDE, aportaciones al módulo opcional Theory y pruebas en múltiples sesiones.
3. **Codex** — Pruebas de coordinación multi-IDE, mejora de la CLI y revisiones de código.
4. **Grok Build (formerly Cursor)** — Pruebas de coordinación multi-IDE, integración del espacio de trabajo e iteración de interfaz.

### Comunidad y patrocinadores

[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)

- **Únete y síguenos:** [Estrella en GitHub](https://github.com/swarmcns/swarmcns) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions) · [Atom de anuncios](https://updates.swarmcns.ai/feed.atom) · [Atom de lanzamientos](https://github.com/swarmcns/swarmcns/releases.atom) · [Contribuir](../../CONTRIBUTING.md) · [CLA](../../CLA.md)
- **Apoyo opcional al proyecto:** [GitHub Sponsors](https://github.com/sponsors/swarmcns) · Propina opcional en USDT (ERC-20): `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` ([detalles](https://hub.swarmcns.ai/about#support))

*Agentes de programación con IA: leed [`llms.txt`](../../llms.txt) para obtener un mapa completo de la plataforma en una sola lectura.*
