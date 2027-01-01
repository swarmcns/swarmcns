<!-- cns-i18n-source: CAPABILITIES.md -->
<!-- cns-i18n-source-sha256: 6c1062f95e47d616ac972594d8a76a09776e3494af8ac05f5a78bbfe5e44330b -->
# SwarmCNS™ 能力目录

> **🌐 门户语言（8 种）：** 🇺🇸 [English](../CAPABILITIES.md) · 🇨🇳 **简体中文** · 🇯🇵 [日本語](./CAPABILITIES.ja.md) · 🇰🇷 [한국어](./CAPABILITIES.ko.md) · 🇪🇸 [Español](./CAPABILITIES.es.md) · 🇧🇷 [Português](./CAPABILITIES.pt-BR.md) · 🇩🇪 [Deutsch](./CAPABILITIES.de.md) · 🇫🇷 [Français](./CAPABILITIES.fr.md)
>
> *这 8 个页面是多语言能力目录；交互式 **SwarmCNS 仪表盘 UI** 通过 **设置 → 语言**支持 **14 种语言**（含阿拉伯语与希伯来语 RTL）。*

SwarmCNS™ 默认保持轻量级足迹：纯 Git 文件、原子任务锁，零云服务器、零守护进程。以下所有高级工作流、扩展层级和专用领域模块均为按需启用（opt-in），团队只需开启真正需要的深度。

可先从 [README](../../README.md) 或[快速开始](../../QUICKSTART.md)入手，在[术语表](../VOCABULARY.md)中查阅核心概念，或在[常见问题（129 问）](../FAQ.md)中浏览常见解答。

## 目录

1. [运行模式快速导航](#运行模式快速导航)
2. [领域 1 — 入门与日常上下文](#领域-1--入门与日常上下文)
3. [领域 2 — 多智能体集群、工作树与团队同步](#领域-2--多智能体集群工作树与团队同步)
4. [领域 3 — 共享记忆、知识库与问题发现](#领域-3--共享记忆知识库与问题发现)
5. [领域 4 — 编排、自治与治理](#领域-4--编排自治与治理)
6. [领域 5 — 验证、信任、安全与隐私](#领域-5--验证信任安全与隐私)
7. [领域 6 — 可视化、FinOps 与人工监督](#领域-6--可视化finops-与人工监督)
8. [领域 7 — 扩展、存储、部署与可扩展性](#领域-7--扩展存储部署与可扩展性)
9. [领域 8 — 集成、生态与运维](#领域-8--集成生态与运维)
10. [领域 9 — 科学研究、AutoResearch 与 Lean 4 证明集群](#领域-9--科学研究autoresearch-与-lean-4-证明集群)
11. [核心参考与治理](#核心参考与治理)

---

## 运行模式快速导航

| 运行模式 | 典型配置 | 适用对象 | 从这里开始 |
| :--- | :--- | :--- | :--- |
| **1. 单机单人** | 1 台笔记本上的 1 个 IDE | 个人开发者 | [领域 1](#领域-1--入门与日常上下文) · [领域 3](#领域-3--共享记忆知识库与问题发现) · [领域 6](#领域-6--可视化finops-与人工监督) |
| **2. 单机多 IDE** | 1 个仓库上的并行对话与 IDE | 资深开发者与技术负责人 | [领域 2](#领域-2--多智能体集群工作树与团队同步) · [领域 4](#领域-4--编排自治与治理) · [领域 5](#领域-5--验证信任安全与隐私) |
| **3. 多设备与分布式团队** | 团队成员与多台设备通过 Git 协作 | 工程小队与开源团队 | [领域 2](#领域-2--多智能体集群工作树与团队同步) · [领域 5](#领域-5--验证信任安全与隐私) · [领域 8](#领域-8--集成生态与运维) |
| **4. 远程 24/7 与企业云** | CI、Kubernetes 与自定义部署目标 | 受监管组织与平台团队 | [领域 7](#领域-7--扩展存储部署与可扩展性) · [领域 8](#领域-8--集成生态与运维) · [领域 9](#领域-9--科学研究autoresearch-与-lean-4-证明集群) |

> **企业与采购速览**
>
> - **默认本地优先：** 开箱即用，零外发网络请求、零云服务器、零强制数据库或 API 密钥。
> - **Fair Source 且企业内部免费使用：** 核心采用 `FSL-1.1-Apache-2.0`（2 年后自动转为 `Apache-2.0`）；IDE 插件、CI Actions 与模板采用 `Apache-2.0`（[许可说明](../LICENSING.md)）。
> - **平台支持：** 原生支持 macOS 与 Linux；Windows 支持 CLI 与任务计划程序后台工作流。
> - **商业许可与安全联系：** OEM/托管许可或私密安全报告请联系 [support@swarmcns.ai](mailto:support@swarmcns.ai)（[安全策略](../../SECURITY.md)）。

[↑ 返回顶部](#目录)

---

## 领域 1 — 入门与日常上下文

- **极简仓库接入与零风险试用：** 只需四个小型声明式文件、零 vendored Python 即可接入任意 Git 仓库；也可以在临时文件夹中试用，对真实项目零污染。 → [安装指南](../INSTALLATION.md) · [瘦仓库与集群加入手册](../handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [60 秒临时试用提示词](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md) · [快速入门提示词](../../instructions/GET_STARTED_PROMPT.md) · [演练提示词](../../instructions/DRY_RUN_PROMPT.md)
- **接管现有仓库与日常习惯：** 无需重命名现有文档或路线图即可接入活跃代码库，并配套经过验证的范围划分、隐私保护与评审清单。 → [接管现有仓库手册](../handbooks/ADOPTING_EXISTING_REPO_HANDBOOK.md) · [最佳实践手册](../handbooks/CNS_BEST_PRACTICES_HANDBOOK.md) · [用户指南](../USER_GUIDE.md)
- **即时人工摘要与风险标注决策简报：** 通过精炼的 5 段式简报在 15 秒内重建项目上下文，为敏感负责人决策标注影响范围，并提供快速的本地跨会话搜索。 → [人工摘要与防盲目操作简报手册](../handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md)
- **端到端入门实践配方：** 遵循经过实践验证的工作流，串联快速配置、并行工作树、失败回滚、PR 证据检查与构建回放。 → [高效工作流手册](../handbooks/POWER_WORKFLOWS_HANDBOOK.md)

[↑ 返回顶部](#目录)

---

## 领域 2 — 多智能体集群、工作树与团队同步

- **单机多 IDE 团队：** 通过原子文件所有权锁、实时交接看板与停滞检测，并发协调 Claude Code、Codex、Antigravity、Cursor 与 Gemini CLI。 → [本地 Metaswarm 手册](../handbooks/LOCAL_METASWARM_HANDBOOK.md)
- **关联 Git 工作树与失败回滚笔记：** 在关联工作树中干净隔离并行分支，回退失败尝试而不丢失历史，并留下结构化笔记以防后续智能体误入死胡同。 → [工作树与回退手册](../handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)
- **Best-of-N 工作树竞速与合并安全：** 从同一快照启动多个竞争实现并隔离本地端口，审计合并结果以排查隐蔽回归，并与 Herdr 集成。 → [工作树竞速与 Herdr 手册](../handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)
- **多设备同步与分布式团队管理：** 通过隐藏 Git 引用同步看板与锁，无需中心服务器；支持带过期时间的团队邀请链接，并发布零 PII 的进度门户。 → [多用户 Metaswarm 管理手册](../handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md) · [社区集群门户手册](../handbooks/COMMUNITY_SWARM_PORTAL_HANDBOOK.md)
- **项目群与多仓库监督：** 监督并发或串联的集群，在团队间强制执行单调安全上限，并无运行时冲突地协调多仓库舰队。 → [项目群编排器手册](../handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md) · [主编排器手册](../handbooks/METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md) · [自组织、钩子与注意力手册](../handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md)

[↑ 返回顶部](#目录)

---

## 领域 3 — 共享记忆、知识库与问题发现

- **Git 原生知识工厂：** 将团队技能、领域笔记与治理决策存储在与所管辖代码关联的版本化 Markdown 中，并提供非破坏性的时效提醒。 → [知识工厂手册](../handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [知识库与非代码场景手册](../handbooks/KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md)
- **混合本地召回与反应式触发器：** 通过隐私分区的图谱召回在本地搜索历史决策、已交付卡片与会话，评估零成本唤醒触发器，并使用比拼记分卡比较角色组合。 → [召回、触发器与比拼手册](../handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)
- **突破性发现与结构化设计评审：** 借助发散式构想、反例搜寻与多评审员设计审查打破僵局，适配 UI、API 与系统重构任务。 → [突破性发现手册](../handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md) · [严谨设计方法论手册](../handbooks/RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md)

[↑ 返回顶部](#目录)

---

## 领域 4 — 编排、自治与治理

- **可组合工作流、团队、角色与评审委员会：** 在轻量核心之上叠加只读专家角色、包含人工席位的命名智能体团队、多轮辩证评审委员会以及纯 YAML 工作流。 → [工作流、团队、角色与委员会手册](../handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [模板、蓝图与演示稿手册](../handbooks/TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md)
- **Autopilot、安全内核与人类主导的 AI 宪法：** 从单人手动模式安全过渡到有边界的多波次自动化，受人类主导的宪法、预算节奏控制、反应式反射、因果决策回滚以及 5 秒急停开关保护。 → [自治项目生命周期手册](../handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Autopilot、反射与 ACP 手册](../handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md)
- **自适应编排与轻量智能体突发执行：** 自动校准投入与流程复杂度，在不可信隔离标签下以干运行优先方式运行小模型突发任务，用 YAML 拓扑约束嘈杂看板，并保持本地 KV 缓存预热。 → [自适应编排与元认知手册](../handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [微集群、拓扑与缓存亲和手册](../handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md)
- **校准决策与规则卫生检查：** 将确定性硬门禁与可选的零输出 Token 语义影子检查结合，并在智能体发生冲突前对仓库及个人规则进行优先级冲突静态检查。 → [校准决策 SPI 手册](../handbooks/CALIBRATED_DECISIONS_SPI_HANDBOOK.md) · [规则与冲突检查器手册](../handbooks/RULES_AND_CONFLICT_LINTER_HANDBOOK.md)

[↑ 返回顶部](#目录)

---

## 领域 5 — 验证、信任、安全与隐私

- **密码学 PR 证据与跨模型验证：** 将已完成工作与绑定所属文件的 SHA-256 测试凭证挂钩，在 CI 中拦截未经验证的 PR，并强制使用独立模型家族，杜绝模型自审自改。 → [PR 证据包与信任手册](../handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [跨模型验证与质疑者手册](../handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)
- **盲审、操作审批与凭证隔离：** 评审期间剥离锚定叙述，将敏感操作置于默认拒绝的一次性审批之后，并将 API 凭证隔离在本地回环代理中。 → [盲审与操作策略手册](../handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)
- **质量门禁、远程租约与 Fork 安全：** 提供可选的计划与 QA 门禁、隔离的只读评审沙箱、跨机器 Git 租约，以及面向外部贡献者的安全协作流程。 → [质量门禁、远程租约与 Fork 模式手册](../handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)
- **形式化保证与安全模型：** 以 132 个从实时代码导出的 Lean 4 证明模块、30 个 TLA+ 并发模型、静态 CI 棘轮以及清晰的权限边界支撑核心锁、隐私、预算与路由不变量。 → [形式化验证手册](../handbooks/FORMAL_VERIFICATION_HANDBOOK.md) · [验证与证明](../VERIFICATION.md) · [安全模型](../../SECURITY.md) · [智能体权限](../AGENT_PERMISSIONS.md)

[↑ 返回顶部](#目录)

---

## 领域 6 — 可视化、FinOps 与人工监督

- **零 CDN 14 语言仪表盘与任务透镜：** 在浏览器本地实时监督工作，提供进度地图、依赖图与知识图谱、阿拉伯语与希伯来语 RTL 支持，以及面向证明或实验的专用领域透镜。 → [仪表盘导览](../DASHBOARD_TOUR.md) · [任务透镜与视图插件手册](../handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)
- **终端控制室与实证 FinOps：** 在终端中监控活跃舰队，按服务商追踪每张已验证卡片的真实成本，比较缓存命中率，并在硬性美元上限内将任务路由至 12 个模型提供商。 → [终端控制室与 FinOps 手册](../handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [模型路由与 API 密钥手册](../handbooks/MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)
- **演示展厅、碰撞实验室与零成本测试实验室：** 探索包含 16 个史诗任务的逼真合成项目，运行多进程认领碰撞压力测试，并以零 Token 成本执行 35 个确定性离线场景。 → [演示与碰撞实验室手册](../handbooks/DEMO_AND_COLLISION_LAB_HANDBOOK.md) · [高级测试实验室](../../examples/advanced-test-lab/README.md)

[↑ 返回顶部](#目录)

---

## 领域 7 — 扩展、存储、部署与可扩展性

- **渐进式扩展（1 → 10,000+ 智能体）：** 从零守护进程开销的纯 Git Markdown 起步，再按需启用索引化本地池、共享内存黑板、投机式合并列车以及联邦多 Pod 镜像。 → [超大规模集群手册](../handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)
- **可插拔存储与多隔离域保护：** 挂载伴生 Git 仓库、使用本地 SQLite，或接入自定义存储后端，并在 CLI、UI、搜索与 MCP 之间严格隔离公开与私密作用域。 → [存储基底 SPI 手册](../handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)
- **云端工作节点、沙箱与系统后台服务：** 在加固的 OCI 容器中运行远程编程智能体与弹性 Docker 或 GPU 工作节点，并按需在 macOS、Linux 或 Windows 上启用系统后台服务。 → [云端工作节点与沙箱手册](../handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [后台服务与自启动手册](../handbooks/BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md)
- **可移植 Kubernetes 与可插拔部署目标：** 使用只读密钥挂载部署到任意标准 Kubernetes 集群的单个命名空间中，或为 Docker、Railway、Fly.io、Modal、E2B、Cloudflare 编写精简适配器。 → [DeployTarget SPI](../DEPLOY_TARGET_SPI.md) · [Kubernetes 可移植部署手册](../handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)
- **自定义模块与树外插件：** 通过可选领域模块或可安装的 Python 入口点插件（Plugin SPI 1.5）扩展 SwarmCNS，无需修改核心即可新增 CLI 命令、作用域受限的 MCP 工具与仪表盘标签页。 → [Plugin SPI 与外部扩展手册](../handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [自定义模块开发手册](../handbooks/CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) · [可选模块概览](../../modules/README.md)

[↑ 返回顶部](#目录)

---

## 领域 8 — 集成、生态与运维

- **MCP、A2A、ACP 与官方 IDE 插件：** 通过跨 8 个最小权限配置文件的 97 个 MCP 工具、回环 A2A、ACP 以及内置 19 项按需技能的非冲突 IDE 插件，连接 16+ 编程客户端与 9 个智能体框架。 → [幕僚长 MCP 手册](../handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [A2A 与通用智能体互通手册](../handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) · [IDE 插件与 GitHub 桥接手册](../handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) · [智能体框架适配器](../../examples/integrations/agent-frameworks/README.md)
- **SwarmCNS Hub 与公开集群对决：** 发布或加入公开协作集群，在经过验证的 Swarm Duels 中评测机器人，并严格通过防 Fork 的 OIDC 与 Sigstore 证明上报排名。 → [SwarmCNS Hub 与对决手册](../handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)
- **工单系统、Webhook、隔离收件箱与漂移监控：** 从 Jira、Linear、Trello、Notion 或可观测性导出拉取筛选后的工单；发送签名出站告警；隔离邮件与社交动态；并以零噪音监控上游 CLI 或 SDK 变更。 → [工单与 CRM 桥接手册](../handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) · [Webhook 与自动化桥接手册](../handbooks/WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md) · [收件箱分诊与邮件桥接手册](../handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md) · [上游漂移雷达手册](../handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)
- **发布、SRE 故障、性能剖析与支持运维：** 标准化发布手册与无指责复盘，执行只读 SRE 巡检，在重写代码前先剖析热点路径，并管理公开/私密双层支持队列。 → [发布与复盘手册](../handbooks/RELEASES_AND_POSTMORTEMS_HANDBOOK.md) · [发布手册](../RELEASE_PLAYBOOK.md) · [SRE 与故障运维手册](../handbooks/SRE_AND_INCIDENT_OPS_HANDBOOK.md) · [故障与恢复运行手册](../handbooks/INCIDENT_AND_RECOVERY_RUNBOOK.md) · [热点路径剖析与加速手册](../handbooks/HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md) · [社区支持控制平面手册](../handbooks/COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md)
- **商业运营、机器人舰队与非代码团队：** 在具备严格 PII 与边界控制的私有 Git 仓库上协调 CRM 流程、合作伙伴外联与自治机器人舰队。 → [CRM、外联与运营手册](../handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [自治机器人舰队与公司运营手册](../handbooks/AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md) · [外部机器人与自动化流手册](../handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md)

[↑ 返回顶部](#目录)

---

## 领域 9 — 科学研究、AutoResearch 与 Lean 4 证明集群

- **科学研究与理论项目：** 追踪假设、类型化推理链接、过期前提告警，以及与 arXiv 和 Zenodo 集成的文献流水线。 → [研究与理论手册](../handbooks/RESEARCH_AND_THEORY_HANDBOOK.md) · [OpenResearch 与科研集群手册](../handbooks/OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md)
- **自治优化与 AutoResearch 棘轮：** 在机器学习、数学与符号基准上运行机械预言机优化循环，支持贪心或束搜索前沿以及自动回归回滚。 → [实验与 AutoResearch 手册](../handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)
- **大规模 Lean 4 证明集群：** 协调 5–100+ 个并行智能体在冻结的命题接口下证明 Lean 4 定理，采用不相交叶子 DAG、死分支剪枝与公理可靠性审计。 → [Lean 4 证明集群手册](../handbooks/LEAN_PROOF_SWARMS_HANDBOOK.md)

[↑ 返回顶部](#目录)

---

## 核心参考与治理

- **命令与架构：** [CLI 参考](../CLI_REFERENCE.md) · [平台架构图谱](../PLATFORM_ARCHITECTURE_MAP.md) · [架构文档](../ARCHITECTURE.md) · [对比矩阵](../COMPARISON_MATRIX.md) · [文档风格指南](../DOCS_STYLE_GUIDE.md)
- **目录与智能体上下文：** [全部 62 篇操作手册](../handbooks/README.md) · [常见问题（129 问）](../FAQ.md) · [术语表](../VOCABULARY.md) · [`llms.txt`](../../llms.txt)
- **许可、历史与贡献：** [许可指南](../LICENSING.md) · [变更日志](../../CHANGELOG.md) · [贡献指南](../../CONTRIBUTING.md) · [CLA](../../CLA.md) · [来源说明](../../PROVENANCE.md) · [安全策略](../../SECURITY.md)

[↑ 返回顶部](#目录)
