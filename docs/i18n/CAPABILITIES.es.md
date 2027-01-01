<!-- cns-i18n-source: CAPABILITIES.md -->
<!-- cns-i18n-source-sha256: 6c1062f95e47d616ac972594d8a76a09776e3494af8ac05f5a78bbfe5e44330b -->
# Directorio de Capacidades de SwarmCNS™

> **🌐 Idiomas de portada (8):** 🇺🇸 [English](../CAPABILITIES.md) · 🇨🇳 [简体中文](./CAPABILITIES.zh-CN.md) · 🇯🇵 [日本語](./CAPABILITIES.ja.md) · 🇰🇷 [한국어](./CAPABILITIES.ko.md) · 🇪🇸 **Español** · 🇧🇷 [Português](./CAPABILITIES.pt-BR.md) · 🇩🇪 [Deutsch](./CAPABILITIES.de.md) · 🇫🇷 [Français](./CAPABILITIES.fr.md)
>
> *Estas 8 páginas son el directorio multilingüe de capacidades; la interfaz interactiva del **Panel de SwarmCNS** admite **14 idiomas** (incl. árabe y hebreo RTL) en **Ajustes → Idioma**.*

SwarmCNS™ mantiene una huella predeterminada ligera: archivos Git planos, bloqueos atómicos de tareas y cero servidores en la nube o demonios. Cada flujo avanzado, nivel de escala y módulo de dominio especializado es estrictamente opcional, de modo que los equipos solo activan la profundidad que necesitan.

Comienza con el [README](../../README.md) o la [Guía de Inicio Rápido](../../QUICKSTART.md), consulta los términos clave en el [Vocabulario](../VOCABULARY.md) o explora las respuestas más habituales en las [FAQ (129 P&R)](../FAQ.md).

## Tabla de Contenidos

1. [Enrutador Rápido de Modos de Operación](#enrutador-rápido-de-modos-de-operación)
2. [Dominio 1 — Primeros Pasos y Contexto Diario](#dominio-1--primeros-pasos-y-contexto-diario)
3. [Dominio 2 — Enjambres Multiagente, Worktrees y Sincronización de Equipo](#dominio-2--enjambres-multiagente-worktrees-y-sincronización-de-equipo)
4. [Dominio 3 — Memoria Compartida, Conocimiento y Descubrimiento](#dominio-3--memoria-compartida-conocimiento-y-descubrimiento)
5. [Dominio 4 — Orquestación, Autonomía y Gobernanza](#dominio-4--orquestación-autonomía-y-gobernanza)
6. [Dominio 5 — Verificación, Confianza, Seguridad y Privacidad](#dominio-5--verificación-confianza-seguridad-y-privacidad)
7. [Dominio 6 — Visibilidad, FinOps y Supervisión Humana](#dominio-6--visibilidad-finops-y-supervisión-humana)
8. [Dominio 7 — Escala, Almacenamiento, Despliegue y Extensibilidad](#dominio-7--escala-almacenamiento-despliegue-y-extensibilidad)
9. [Dominio 8 — Integraciones, Ecosistema y Operaciones](#dominio-8--integraciones-ecosistema-y-operaciones)
10. [Dominio 9 — Investigación Científica, AutoResearch y Enjambres Lean 4](#dominio-9--investigación-científica-autoresearch-y-enjambres-lean-4)
11. [Referencia Central y Gobernanza](#referencia-central-y-gobernanza)

---

## Enrutador Rápido de Modos de Operación

| Modo de operación | Configuración típica | Para quién es | Empieza aquí |
| :--- | :--- | :--- | :--- |
| **1. Local individual** | 1 IDE en 1 portátil | Desarrolladores individuales | [Dominio 1](#dominio-1--primeros-pasos-y-contexto-diario) · [Dominio 3](#dominio-3--memoria-compartida-conocimiento-y-descubrimiento) · [Dominio 6](#dominio-6--visibilidad-finops-y-supervisión-humana) |
| **2. Multi-IDE en un dispositivo** | Chats e IDEs paralelos en 1 repo | Desarrolladores avanzados y líderes técnicos | [Dominio 2](#dominio-2--enjambres-multiagente-worktrees-y-sincronización-de-equipo) · [Dominio 4](#dominio-4--orquestación-autonomía-y-gobernanza) · [Dominio 5](#dominio-5--verificación-confianza-seguridad-y-privacidad) |
| **3. Multidispositivo y equipos distribuidos** | Compañeros y portátiles vía Git | Escuadrones de ingeniería y equipos OSS | [Dominio 2](#dominio-2--enjambres-multiagente-worktrees-y-sincronización-de-equipo) · [Dominio 5](#dominio-5--verificación-confianza-seguridad-y-privacidad) · [Dominio 8](#dominio-8--integraciones-ecosistema-y-operaciones) |
| **4. Remoto 24/7 y nube empresarial** | CI, Kubernetes y destinos propios | Organizaciones reguladas y equipos de plataforma | [Dominio 7](#dominio-7--escala-almacenamiento-despliegue-y-extensibilidad) · [Dominio 8](#dominio-8--integraciones-ecosistema-y-operaciones) · [Dominio 9](#dominio-9--investigación-científica-autoresearch-y-enjambres-lean-4) |

> **Resumen Empresarial y de Compras**
>
> - **Local-first por defecto:** cero llamadas salientes a la red, cero servidores en la nube y cero bases de datos o claves API obligatorias al instalar.
> - **Fair Source y gratuito para uso empresarial interno:** el núcleo es `FSL-1.1-Apache-2.0` (se convierte automáticamente a `Apache-2.0` tras 2 años); los plugins de IDE, CI Actions y plantillas son `Apache-2.0` ([Licencias](../LICENSING.md)).
> - **Soporte de plataformas:** nativo en macOS y Linux; Windows es compatible con flujos CLI y tareas en segundo plano del Programador de tareas.
> - **Contacto comercial y de seguridad:** escribe a [support@swarmcns.ai](mailto:support@swarmcns.ai) para licencias OEM/alojadas o reportes privados de seguridad ([Seguridad](../../SECURITY.md)).

[↑ Volver arriba](#tabla-de-contenidos)

---

## Dominio 1 — Primeros Pasos y Contexto Diario

- **Configuración Mínima y Prueba sin Riesgo:** conecta cualquier repositorio Git con cuatro pequeños archivos declarativos y cero Python copiado, o prueba en una carpeta desechable sin dejar rastro en tus proyectos reales. → [Guía de Instalación](../INSTALLATION.md) · [Manual de Thin-Repo y Unión a Enjambre](../handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [Prueba Desechable de 60 s](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md) · [Prompt de Inicio](../../instructions/GET_STARTED_PROMPT.md) · [Prompt de Simulación](../../instructions/DRY_RUN_PROMPT.md)
- **Adopción de Repositorios Existentes y Hábitos Diarios:** incorpora bases de código activas sin renombrar documentos ni hojas de ruta existentes, respaldado por listas de verificación de alcance, privacidad y revisión. → [Manual de Adopción de Repos Existentes](../handbooks/ADOPTING_EXISTING_REPO_HANDBOOK.md) · [Manual de Buenas Prácticas](../handbooks/CNS_BEST_PRACTICES_HANDBOOK.md) · [Guía de Usuario](../USER_GUIDE.md)
- **Resumen Humano Instantáneo e Informes con Alertas de Riesgo:** recarga el contexto del proyecto en menos de 15 segundos con un resumen conciso de 5 secciones, indicadores de impacto para decisiones sensibles y búsqueda local rápida entre sesiones. → [Manual de Human Recap e Informes Anti-YOLO](../handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md)
- **Recetas Iniciales de Extremo a Extremo:** sigue flujos curados que combinan configuración rápida, worktrees paralelos, reversión de fallos, pruebas de PR y repetición de compilaciones. → [Manual de Flujos Avanzados](../handbooks/POWER_WORKFLOWS_HANDBOOK.md)

[↑ Volver arriba](#tabla-de-contenidos)

---

## Dominio 2 — Enjambres Multiagente, Worktrees y Sincronización de Equipo

- **Equipos Multi-IDE en Una Máquina:** coordina Claude Code, Codex, Antigravity, Cursor y Gemini CLI en paralelo con bloqueos atómicos de propiedad de archivos, tableros de relevo en vivo y detección de bloqueos. → [Manual de Metaswarm Local](../handbooks/LOCAL_METASWARM_HANDBOOK.md)
- **Worktrees Git Vinculados y Notas de Reversión:** aísla ramas paralelas limpiamente en worktrees vinculados, revierte intentos fallidos sin perder historial y deja notas estructuradas para que futuros agentes eviten callejones sin salida. → [Manual de Worktrees y Rewind](../handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)
- **Carreras Best-of-N en Worktrees y Seguridad de Fusión:** lanza implementaciones candidatas competidoras desde una misma instantánea con puertos locales aislados, audita las fusiones en busca de regresiones ocultas e intégrate con Herdr. → [Manual de Carreras de Worktrees y Herdr](../handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)
- **Sincronización Multidispositivo y Administración Distribuida:** sincroniza tableros y bloqueos sobre referencias ocultas de Git sin servidor central, invita a compañeros con enlaces que expiran y publica portales de progreso sin PII. → [Manual de Administración Metaswarm Multiusuario](../handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md) · [Manual del Portal de Enjambre Comunitario](../handbooks/COMMUNITY_SWARM_PORTAL_HANDBOOK.md)
- **Supervisión de Programas y Múltiples Repositorios:** supervisa enjambres concurrentes o encadenados, impone límites de seguridad monotónicos entre equipos y coordina flotas de varios repositorios sin colisiones de ejecución. → [Manual del Orquestador de Programas](../handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md) · [Manual del Orquestador Maestro](../handbooks/METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md) · [Manual de Autoorganización, Hooks y Atención](../handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md)

[↑ Volver arriba](#tabla-de-contenidos)

---

## Dominio 3 — Memoria Compartida, Conocimiento y Descubrimiento

- **Fábrica de Conocimiento Nativa en Git:** guarda habilidades del equipo, notas de dominio y decisiones de gobernanza en Markdown versionado vinculado al código que rigen, con recordatorios no destructivos de actualización. → [Manual de Fábrica de Conocimiento](../handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [Manual de Base de Conocimiento y No-Código](../handbooks/KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md)
- **Recuperación Local Híbrida y Disparadores Reactivos:** busca localmente decisiones pasadas, tarjetas entregadas y sesiones con recuperación en grafo segmentada por privacidad, evalúa disparadores sin costo y compara combinaciones de roles con tarjetas de evaluación. → [Manual de Recall, Disparadores y Bake-Offs](../handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)
- **Descubrimiento Innovador y Revisiones Estructuradas de Diseño:** rompe bloqueos mediante generación divergente de ideas, búsqueda de contraejemplos y revisiones de diseño con múltiples críticos para UI, APIs o rediseños de sistema. → [Manual de Descubrimiento Innovador](../handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md) · [Manual de Metodología de Diseño Rigurosa](../handbooks/RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md)

[↑ Volver arriba](#tabla-de-contenidos)

---

## Dominio 4 — Orquestación, Autonomía y Gobernanza

- **Flujos Componibles, Equipos, Personas y Paneles de Revisión:** añade personas especialistas de solo lectura, equipos de agentes con asientos humanos, paneles dialécticos de varias rondas y flujos YAML puros sobre el núcleo ligero. → [Manual de Flujos, Equipos, Personas y Paneles](../handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [Manual de Plantillas, Blueprints y Presentaciones](../handbooks/TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md)
- **Autopilot, Núcleo de Seguridad y Constitución IA Propiedad del Humano:** evoluciona de forma segura del modo manual individual a la automatización acotada en oleadas, protegida por una constitución humana, ritmo de presupuesto, reflejos reactivos, reversión causal de decisiones y un interruptor de parada de 5 segundos. → [Manual del Ciclo de Vida Autónomo](../handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Manual de Autopilot, Reflex y ACP](../handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md)
- **Orquestación Adaptativa y Ráfagas Ligeras de Agentes:** calibra automáticamente el esfuerzo y la ceremonia, ejecuta ráfagas de modelos pequeños con simulación previa bajo etiquetas de cuarentena, restringe tableros ruidosos con topologías YAML y mantiene calientes las cachés KV locales. → [Manual de Orquestación Adaptativa y Metacognición](../handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [Manual de Microenjambres, Topología y Afinidad de Caché](../handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md)
- **Decisiones Calibradas e Higiene de Reglas:** combina compuertas deterministas estrictas con verificaciones semánticas opcionales de cero tokens de salida en modo sombra, y analiza conflictos de precedencia entre reglas personales y del repositorio. → [Manual de Calibrated Decisions SPI](../handbooks/CALIBRATED_DECISIONS_SPI_HANDBOOK.md) · [Manual de Reglas y Linter de Conflictos](../handbooks/RULES_AND_CONFLICT_LINTER_HANDBOOK.md)

[↑ Volver arriba](#tabla-de-contenidos)

---

## Dominio 5 — Verificación, Confianza, Seguridad y Privacidad

- **Pruebas Criptográficas de PR y Verificación Entre Modelos:** vincula el trabajo completado a recibos de prueba SHA-256 asociados a los archivos propios, bloquea PRs no verificados en CI y exige familias de modelos independientes para que un modelo nunca califique sus propias ediciones. → [Manual de Paquetes de Prueba de PR y Confianza](../handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [Manual de Verificación Entre Modelos y Escéptico](../handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)
- **Revisión a Ciegas, Aprobación de Acciones y Aislamiento de Credenciales:** elimina el sesgo narrativo durante las revisiones, protege acciones sensibles detrás de aprobaciones de un solo uso denegadas por defecto y aísla las credenciales API en un proxy loopback. → [Manual de Revisión a Ciegas y Política de Acciones](../handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)
- **Compuertas de Calidad, Concesiones Remotas y Seguridad de Forks:** incorpora compuertas opcionales de plan y QA, entornos aislados de solo lectura para revisores, concesiones Git entre máquinas y flujos seguros para colaboradores externos. → [Manual de Compuertas de Calidad, Concesiones Remotas y Modo Fork](../handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)
- **Aseguramiento Formal y Modelo de Seguridad:** respalda los invariantes clave de bloqueos, privacidad, presupuesto y enrutamiento con 132 módulos de prueba en Lean 4 exportados desde el código real, 30 modelos de concurrencia en TLA+, controles estáticos en CI y límites de permisos claros. → [Manual de Verificación Formal](../handbooks/FORMAL_VERIFICATION_HANDBOOK.md) · [Verificación y Pruebas](../VERIFICATION.md) · [Modelo de Seguridad](../../SECURITY.md) · [Permisos de Agentes](../AGENT_PERMISSIONS.md)

[↑ Volver arriba](#tabla-de-contenidos)

---

## Dominio 6 — Visibilidad, FinOps y Supervisión Humana

- **Panel en 14 Idiomas sin CDN y Lentes de Misión:** supervisa el trabajo localmente en el navegador con mapas de progreso en vivo, grafos de dependencias y conocimiento, soporte RTL en árabe y hebreo, y lentes específicas para pruebas o experimentos. → [Tour del Panel](../DASHBOARD_TOUR.md) · [Manual de Lentes de Misión y Plugins de Vista](../handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)
- **Sala de Control en Terminal y FinOps Empírico:** monitorea flotas activas en la terminal, rastrea el costo real por tarjeta verificada entre proveedores, compara tasas de acierto de caché y enruta tareas a 12 proveedores de modelos con topes estrictos en USD. → [Manual de Sala de Control en Terminal y FinOps](../handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [Manual de Enrutamiento de Modelos y Claves API](../handbooks/MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)
- **Demostración Interactiva, Laboratorio de Colisiones y Pruebas sin Costo:** explora un proyecto sintético realista de 16 épicas, ejecuta pruebas de estrés de colisión de reclamos multiproceso y ejercita 35 escenarios deterministas sin conexión a costo cero en tokens. → [Manual de Demo y Laboratorio de Colisiones](../handbooks/DEMO_AND_COLLISION_LAB_HANDBOOK.md) · [Laboratorio Avanzado de Pruebas](../../examples/advanced-test-lab/README.md)

[↑ Volver arriba](#tabla-de-contenidos)

---

## Dominio 7 — Escala, Almacenamiento, Despliegue y Extensibilidad

- **Escalado Progresivo (1 → 10,000+ Agentes):** empieza con Markdown en Git sin sobrecarga de demonios y luego activa opcionalmente grupos locales indexados, pizarras de memoria compartida, trenes de fusión especulativos y espejos federados multipod. → [Manual de Enjambres a Hiperescala](../handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)
- **Almacenamiento Conectable y Aislamiento Multisilo:** monta repositorios Git complementarios, usa SQLite local o conecta backends personalizados manteniendo los ámbitos públicos y privados estrictamente aislados en CLI, UI, búsqueda y MCP. → [Manual de Storage Substrate SPI](../handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)
- **Workers en la Nube, Sandboxes y Servicios de Fondo del SO:** ejecuta agentes de programación remotos y workers elásticos en Docker o GPU dentro de contenedores OCI reforzados, y habilita servicios de fondo opcionales para macOS, Linux o Windows. → [Manual de Cloud Workers y Sandbox](../handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [Manual de Servicios en Segundo Plano y Autoarranque](../handbooks/BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md)
- **Kubernetes Portátil y Destinos de Despliegue Conectables:** despliega en cualquier clúster Kubernetes estándar dentro de un único espacio de nombres con montajes de secretos de solo lectura, o escribe un adaptador compacto para Docker, Railway, Fly.io, Modal, E2B o Cloudflare. → [DeployTarget SPI](../DEPLOY_TARGET_SPI.md) · [Manual de Despliegue Portátil en Kubernetes](../handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)
- **Módulos Personalizados y Plugins Externos:** extiende SwarmCNS con módulos de dominio opcionales o plugins instalables de Python mediante entry points (Plugin SPI 1.5), añadiendo comandos CLI, herramientas MCP con alcance y pestañas en el Panel sin tocar el núcleo. → [Manual de Plugin SPI y Extensiones Externas](../handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [Manual de Desarrollo de Módulos Personalizados](../handbooks/CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) · [Resumen de Módulos Opcionales](../../modules/README.md)

[↑ Volver arriba](#tabla-de-contenidos)

---

## Dominio 8 — Integraciones, Ecosistema y Operaciones

- **MCP, A2A, ACP y Plugins Oficiales de IDE:** conecta más de 16 clientes de código y 9 frameworks de agentes mediante 97 herramientas MCP en 8 perfiles de mínimo privilegio, A2A loopback, ACP y plugins de IDE sin conflictos con 19 habilidades bajo demanda. → [Manual de MCP para Jefe de Gabinete](../handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [Manual de A2A e Interoperabilidad Universal](../handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) · [Manual de Plugins de IDE y Puente GitHub](../handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) · [Adaptadores de Frameworks de Agentes](../../examples/integrations/agent-frameworks/README.md)
- **SwarmCNS Hub y Duelos Abiertos de Enjambres:** publica o únete a enjambres colaborativos públicos, evalúa bots en Swarm Duels verificados y reporta clasificaciones únicamente mediante OIDC seguro para forks y atestaciones Sigstore. → [Manual de SwarmCNS Hub y Duelos](../handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)
- **Trackers, Webhooks, Recepción en Cuarentena y Monitoreo de Deriva:** importa tickets filtrados de Jira, Linear, Trello, Notion o herramientas de observabilidad; envía alertas salientes firmadas; pon en cuarentena correos y redes sociales; y vigila cambios en CLIs o SDKs externos sin ruido. → [Manual de Puente de Trackers y CRM](../handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) · [Manual de Webhooks y Puentes de Automatización](../handbooks/WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md) · [Manual de Clasificación de Bandeja y Puente de Correo](../handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md) · [Manual del Radar de Deriva Upstream](../handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)
- **Lanzamientos, Incidentes SRE, Perfilado y Soporte:** estandariza guías de lanzamiento y postmortems sin culpas, ejecuta barridos SRE de solo lectura, perfila rutas críticas antes de reescribir código y gestiona colas de soporte de dos niveles (pública y privada). → [Manual de Lanzamientos y Postmortems](../handbooks/RELEASES_AND_POSTMORTEMS_HANDBOOK.md) · [Playbook de Lanzamiento](../RELEASE_PLAYBOOK.md) · [Manual de SRE y Operaciones de Incidentes](../handbooks/SRE_AND_INCIDENT_OPS_HANDBOOK.md) · [Runbook de Incidentes y Recuperación](../handbooks/INCIDENT_AND_RECOVERY_RUNBOOK.md) · [Manual de Perfilado y Aceleración de Rutas Críticas](../handbooks/HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md) · [Manual del Plano de Control de Soporte Comunitario](../handbooks/COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md)
- **Operaciones de Negocio, Flotas de Bots y Equipos No Técnicos:** coordina canalizaciones CRM, contacto con socios y flotas autónomas de bots sobre repositorios Git privados con controles estrictos de PII y fronteras. → [Manual de CRM, Outreach y Operaciones](../handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [Manual de Flota Autónoma de Bots y Operaciones](../handbooks/AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md) · [Manual de Bots Externos y Flujos Automatizados](../handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md)

[↑ Volver arriba](#tabla-de-contenidos)

---

## Dominio 9 — Investigación Científica, AutoResearch y Enjambres Lean 4

- **Investigación Científica y Programas Teóricos:** rastrea hipótesis, enlaces de razonamiento tipados, alertas por premisas obsoletas y flujos de literatura integrados con arXiv y Zenodo. → [Manual de Investigación y Teoría](../handbooks/RESEARCH_AND_THEORY_HANDBOOK.md) · [Manual de OpenResearch y Enjambres Científicos](../handbooks/OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md)
- **Optimización Autónoma y Trinquete AutoResearch:** ejecuta ciclos de optimización con oráculos mecánicos en benchmarks de ML, matemáticas y sistemas simbólicos con fronteras greedy o beam y reversión automática ante regresiones. → [Manual de Experimentos y AutoResearch](../handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)
- **Enjambres de Demostración Lean 4 a Gran Escala:** coordina de 5 a 100+ agentes en paralelo demostrando teoremas en Lean 4 frente a interfaces de enunciados congeladas, con DAGs de hojas disjuntas, poda de ramas muertas y auditoría de solidez de axiomas. → [Manual de Enjambres de Demostración Lean 4](../handbooks/LEAN_PROOF_SWARMS_HANDBOOK.md)

[↑ Volver arriba](#tabla-de-contenidos)

---

## Referencia Central y Gobernanza

- **Comandos y Arquitectura:** [Referencia CLI](../CLI_REFERENCE.md) · [Mapa de Arquitectura de la Plataforma](../PLATFORM_ARCHITECTURE_MAP.md) · [Arquitectura](../ARCHITECTURE.md) · [Matriz Comparativa](../COMPARISON_MATRIX.md) · [Guía de Estilo de Documentación](../DOCS_STYLE_GUIDE.md)
- **Catálogos y Contexto para Agentes:** [Los 62 Manuales Operativos](../handbooks/README.md) · [FAQ (129 P&R)](../FAQ.md) · [Vocabulario](../VOCABULARY.md) · [`llms.txt`](../../llms.txt)
- **Licencias, Historial y Contribuciones:** [Guía de Licencias](../LICENSING.md) · [Registro de Cambios](../../CHANGELOG.md) · [Contribuir](../../CONTRIBUTING.md) · [CLA](../../CLA.md) · [Procedencia](../../PROVENANCE.md) · [Seguridad](../../SECURITY.md)

[↑ Volver arriba](#tabla-de-contenidos)
