<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: 3034b838564abb03345be04980eade78396a8b41d533a6102a04510af6cfd314 -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — AI 编程智能体的中枢神经系统](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS)：Fair Source、Git 原生的 AI 智能体中枢神经系统

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/swarmcns)](https://pypi.org/project/swarmcns/)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)
[![Verified by SwarmCNS](https://github.com/swarmcns/swarmcns/actions/workflows/cns-pr-proof.yml/badge.svg)](https://github.com/swarmcns/swarmcns)
[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)

在任意 AI 智能体中说一句 *“card this in your CNS”* —— **SwarmCNS™ (`CNS`)**（`pip install swarmcns`，CLI：`cns` / `swarmcns`）使用纯 Git 文件将你已在付费使用的 AI 智能体和编程工具跨对话、跨 IDE、跨设备、跨团队连接起来——适用于软件工程、科学研究、商业运营、CRM 与知识管理。你的模型和 IDE 是**大脑**；SwarmCNS 是连接它们的**中枢神经系统**——赋予智能体共享**记忆**、实时**协同**、`$0` **安全护栏**以及按需启用的 **Autopilot 编排**，零云服务器、零数据库、零强制 API 密钥。

[快速开始](QUICKSTART.zh-CN.md) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [安装与插件](../../docs/INSTALLATION.md) · [CLI 参考](../../docs/CLI_REFERENCE.md) · [仪表盘导览](../../docs/DASHBOARD_TOUR.md) · [平台架构图谱](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [对比矩阵](../../docs/COMPARISON_MATRIX.md) · [操作手册（61 篇指南）](../../docs/handbooks/README.md) · [常见问题（128 问）](../../docs/FAQ.md) · [安全模型](../../SECURITY.md) · [验证报告](../../docs/VERIFICATION.md)

**在 X 上关注我们：** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Star、登记与支持：** **[GitHub Star](https://github.com/swarmcns/swarmcns)** · **[探索 Hub](https://hub.swarmcns.ai)** · **[♥ 赞助](https://github.com/sponsors/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)**（[公告 Atom](https://updates.swarmcns.ai/feed.atom) · [发布 Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions)）

*语言版本：🇺🇸 [English](../../README.md) · 🇨🇳 **简体中文** · 🇯🇵 [日本語](README.ja.md) · 🇰🇷 [한국어](README.ko.md) · 🇪🇸 [Español](README.es.md) · 🇧🇷 [Português](README.pt-BR.md) · 🇩🇪 [Deutsch](README.de.md) · 🇫🇷 [Français](README.fr.md)* *（仪表盘 UI 支持 **14 种语言**，含阿拉伯语与希伯来语 RTL）*

*AI 编程智能体：请阅读 [`llms.txt`](../../llms.txt) 获取完整的单次平台索引。*

---

## 实时仪表盘与视觉导览

启动本地、零 CDN 的仪表盘（`cns ui`，或运行 `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766` 体验内置**演示项目**）——全新 **`v2.18.0` 零成本规模与负载顾问、可选 Autopilot 微蜂群路由、Plugin SPI v1.4、Hub v1.3 架构镜像与响应式看板子循环**、**`v2.17.0` 可选微蜂群批量推理、声明式通信拓扑、稳定副本 KV 前缀缓存亲和性与原生 Herdr v2 集成**、**`v2.16.1` HTTP MCP 100×+ 性能提升**、**`v2.16.0` 跨 CNS 迁移与 100% 实时导出 Lean 4 一致性**、**`v2.14.0` 自适应编排与 Pod 恢复**、**任务透镜（Mission Lenses）**、**赫布记忆图**、**待审批操作**以及**实时进度图**（**地铁图**、**网格**与**甘特图**视图），并配合**仓库用途**、**扩缩容与 Pod** 以及 **A2A / 组合**控制项，完整覆盖 **14 种语言**（含阿拉伯语与希伯来语 RTL）：

![SwarmCNS 实时仪表盘概览](../../docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-board.png" alt="Board &amp; Swarms 实时协作">
      <br><b>Board &amp; Swarms</b> — 实时多 IDE 会话、文件锁定、团队花名册与线程化交接。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="赫布记忆图与 GraphRAG 召回">
      <br><b>赫布记忆图与召回</b> — 支持连边强度热力着色、关系筛选与史诗宏观视图的 HiDPI 2D Canvas 图谱。
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-kanban.png" alt="看板与卡片操作">
      <br><b>看板与卡片操作</b> — 拖拽调整队列优先级、文件作用域锁以及实时卡片操作。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-approvals.png" alt="待审批操作与策略门控">
      <br><b>待审批操作与策略门控</b> — 默认拒绝的 <code>action_policy.yaml</code> 审核队列与一次性人工审批令牌。
    </td>
  </tr>
</table>

在 **[仪表盘导览（`docs/DASHBOARD_TOUR.md`）](../../docs/DASHBOARD_TOUR.md)** 中查看 20 多张截图和多窗口操作演练。

---

## 为什么需要 SwarmCNS

Claude Code、Codex、Antigravity 和 Cursor 内置的智能体集群都是临时性的，被困在单一对话窗口中。如同生物的**中枢神经系统**，SwarmCNS 通过四层架构连接每一个智能体和工具——**共享记忆**（基于 Git 版本化的工作、决策与本地 GraphRAG 召回）、**实时神经**（跨 IDE 协同、文件锁与外部机器人接入）、**`$0` 安全反射**（人类拥有的规则、停滞断路器与 `<= 5s` 急停开关）以及**按需启用的编排**（按需使用的团队、专家评审组与 Autopilot）。

它们共同解决多智能体协作中的七大真实痛点：

- **上下文腐烂与会话失忆：** 重置对话会抹掉决策和历史——SwarmCNS 将决策、工作历史与本地 GraphRAG 召回直接保存在 Git 中，让新会话无需反复解释即可接续。
- **智能体碰撞与分支漂移：** 并行会话会悄悄覆盖彼此的文件——原子化卡片认领、文件归属锁与隔离的 Git 工作树在合并冲突发生前就阻止碰撞。
- **“虚假完成”声明：** 智能体不跑测试就宣布胜利——SwarmCNS 将已完成的工作绑定到防篡改的测试回执、盲测留出集检查以及可选的跨模型复审。
- **失控开销与静默死循环：** 无人值守的智能体不断重复错误修改并白白烧掉 token——重试断路器、花费上限与停滞看门狗会自动阻断浪费。
- **云端与供应商锁定：** 托管式工厂将你的状态困在 SaaS 订阅之后——SwarmCNS 在纯 Git 文件中本地运行，零云服务器、零数据库、零强制 API 密钥。
- **盲目的外部机器人：** 邮件、社交、CRM 与客服机器人缺乏共享上下文——SwarmCNS 将外部接入汇聚到隔离的分诊流中，实现清晰交接。
- **缺失人工护栏：** 自主工具必须有硬性停机线——SwarmCNS 强制执行人类拥有的 AI 宪法、严格的本地隐私边界以及 `<= 5s` 全局急停开关。

在 **[对比矩阵（`docs/COMPARISON_MATRIX.md`）](../../docs/COMPARISON_MATRIX.md)** 中将 SwarmCNS 与托管式工厂、执行框架和开发套件进行横向对比。

---

## 突破性能力

- **SwarmCNS™ Hub 与开放蜂群对决（`https://hub.swarmcns.ai`）：** 为任意公开 SwarmCNS 仓库添加自愿启用的 `cns/hub.yaml` 清单，即可加入开放协同蜂群、漏洞猎杀、Lean 4 证明竞速与机器人对决——排名完全基于 GitHub Actions OIDC + Sigstore 构件证明，零供应商锁定（[SwarmCNS Hub 手册](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)）。
- **仓库即载体（Thin Repo）、自动 `refs/cns/*` 同步与零改动 `cns join`：** 只需 `<80` 行 Apache-2.0 声明式配置、零内置 Python 即可接入任意 Git 仓库（离线/内置环境仍可通过 `--vendor` 启用）。跨机器自动 `refs/cns/*` 同步负责协调文件归属锁与实时看板，并在无写权限的 Fork 上优雅降级为只读；同意优先的 `cns join` 让第二台笔记本零跟踪文件改动即可加入蜂群（[Thin-Repo 与蜂群加入手册](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)）。
- **跨设备、跨团队的跨 IDE 超级蜂群（基于纯 Git）：** 将 Claude Code、Codex、Antigravity、Cursor、Gemini CLI 和 OpenClaw 协同运行——无论是单台笔记本、多台机器还是分布式团队——都无需云服务器或数据库。环境感知的节点发现、`<200ms` 预检一致性校验、文件归属锁、关联 Git 工作树与签名 Git 引用让并行智能体高效协作而不发生合并冲突（[本地超级蜂群手册](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [多用户管理手册](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)）。
- **密码学级 PR 验证（`Verified by SwarmCNS`）与跨模型复审：** 终结“虚假完成”和流于形式的 AI 拉取请求。每项已完成的任务都携带绑定到确切修改文件的防篡改 SHA-256 测试回执、可选的 `Writer != Auditor` 跨模型复审（让模型永不给自己打分）、盲测留出集校验，以及一个 5 行 GitHub Action，在合并前拦截未经验证或越界修改的 PR（[PR 证明与信任手册](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [跨模型验证手册](../../docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)）。
- **时间旅行回溯、负记忆与因果决策回滚：** 当智能体陷入僵局或架构选择被证明有误时干净恢复。`cns rewind` 会回滚失败尝试并保存结构化的“负记忆”，防止下一个智能体重复同样的错误；因果决策回滚则能安全撤销下游依赖工作而不会覆盖人类提交（[工作树与 `cns rewind` 手册](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [自主项目生命周期手册](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)）。
- **零成本 Git 记忆、Hebbian GraphRAG 召回与新鲜度校验：** 重置对话时不再丢失架构上下文。SwarmCNS 直接在 Git 中对决策、规格与团队经验进行版本控制，通过自强化的 Hebbian GraphRAG 召回（`cns recall`）在本地建立索引——学习哪些修复和设计路径在实践中真正奏效——并通过 `cns resolve` 验证导出的文档是否仍由最新决策支撑，零向量数据库费用（可在本地控制台 **Graphs → 赫布记忆图** 中以连边强度热力图实时可视化）（[知识工厂手册](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [控制台导览](../../docs/DASHBOARD_TOUR.md)）。
- **零遗漏后续台账与多流后台链：** 不再让后续任务和待定决策淹没在聊天记录里。SwarmCNS 会自动在对话、仪表盘、MCP 和 Autopilot 中捕获并追踪持久化的后续事项（`cns followon`），并让单一编排器运行顺序化的多流后台任务链（`cns chain`），无需人工反复催促（[自主项目生命周期手册](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [项目编排器手册](../../docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)）。
- **宪法级 Autopilot、可组合工作流、团队与辩证评审组（按需启用）：** 个人编码时使用零仪式感的轻量 Git 卡片，仅在需要时开启自主编排。平滑升级到受边界约束的多波次 Autopilot（自愈重试循环、花费上限、`$0` 自动维护与人类拥有的 AI 宪法），并可搭配纯 YAML 可复用工作流、含人类席位的专家团队以及多轮辩证评审组来打破高难度设计或调试僵局（[工作流、团队与评审组手册](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [突破性发现手册](../../docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)）。
- **可插拔存储后端与多隔离域安全：** 默认从零配置的纯 Git Markdown 起步，也可在团队需要严格数据边界时接入外部伴随仓库、本地 SQLite 数据库或自定义存储插件。公开路线图、创始人私有笔记和部门数据隔离域可在同一个工作区中共存——CLI、仪表盘、搜索和 MCP 全链路自动执行可见性隔离，确保受限数据绝不外泄（[存储基底指南](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)）。
- **数学验证护栏与 `$0.00` 规模仿真：** 多数智能体工具依赖提示词来维持安全，SwarmCNS 则通过机械机制强制保障安全。关键锁、隐私边界、动作策略、轮转配额、Pod 故障切换、Kubernetes 部署门控与预算停机均由 **129 个 Lean 4 证明模块**（`0 sorry`）、**30 个 TLA+ 并发模型**、**32 个 `$0` Sim-Lab 场景**以及内置的 **`$0.00` `cns sim-scale`** 套件（经 `100 → 1,000 → 10,000` 智能体与混沌模糊测试验证）提供支撑（[验证与证明](../../docs/VERIFICATION.md) · [形式化验证手册](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)）。
- **可移植单命名空间 Kubernetes 安装器：** 通过云中立 Helm Chart、离线 `cns deploy` 渲染与审计、Git 之外的只读密钥引导、内置或强制 TLS 的外部 Postgres，将 SwarmCNS 部署至任意标准 Kubernetes 集群（EKS、AKS、GKE、k3s、kind 或 OpenShift），零集群级权限、零 DNS 绑定（[Kubernetes 部署手册](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)）。
- **实证级 FinOps、角色栈擂台赛与零噪声上游漂移雷达：** 用数据而不是直觉判断哪个模型真正物有所值。按每张已验证卡片的真实成本对比模型（含提示词缓存命中率与返工追踪），开展面对面的角色栈擂台赛（`cns bakeoff`），在 12 家 LLM 供应商之间按硬性美元上限路由任务，并按需开启低噪声监控以感知 CLI、协议或 SDK 的破坏性变更（`cns upstream`）（[控制台与 FinOps 手册](../../docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [上游漂移雷达手册](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)）。
- **不止于编码——公司运营、知识库、机器人车队与科研集群：** SwarmCNS 同样适用于非代码仓库。在隔离流中运行 CRM 管道、邮件与客服分诊、社交/社区监控、个人或公司知识库，以及默认演练模式的 OpenAPI 工具——或启用可选模块来运行 Lean 4 定理证明集群、AutoResearch 实验棘轮与结构化理论追踪（[外部机器人手册](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [CRM 与商业运营手册](../../docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [实验与 AutoResearch 手册](../../docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)）。
- **14 语言离线仪表盘、终端控制台与原生 MCP/ACP：** 在高速、零 CDN 的本地仪表盘（支持 14 种语言，含阿拉伯语与希伯来语 RTL；提供看板、地铁图、知识图谱与实时节点冲突解决器）或终端控制台（`cns top`）中总览整个车队，并通过最小权限 MCP 与 ACP 连接任意 IDE 或智能体框架（[仪表盘导览](../../docs/DASHBOARD_TOUR.md) · [幕僚长 MCP 手册](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)）。
- **可选微蜂群、通信拓扑与副本缓存亲和性：** 默认以 `$0` 干跑估算运行小模型高并发批次（`triage`、`screen`、`rubric_judge`、`ensemble`、`red_team`、`duel_par`），配备严格 JSON Schema 校验以及即使在单人模式下也无条件启用的 `<untrusted_micro_swarm>` 隔离。通过声明式 YAML 拓扑（`peer_to_peer_groups`、`hierarchical`、`debate`、`relay`）强制绑定宿主角色、发送/字符/模型预算与人类所有者覆盖权；借助确定性 Jump Consistent Hashing（`cns models pool`）、防 DNS 重绑定 IP 锁定与仅限本地的私有 LAN 显式开启，保持 `vLLM`/`SGLang`/`llama.cpp` 的 KV 前缀缓存热度，并配合原生 Herdr v2 驾驶舱模组（`plugins/herdr-swarmcns/`）（[微蜂群与拓扑手册](../../docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [工作树竞赛与 Herdr 手册](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)）。
- **本地优先隐私、零信任沙盒与 Fair Source 自由：** 从第一天起就为真实生产与商业仓库打造。四种隐私姿态将私有策略、PII 与密钥牢牢挡在公开 Git 之外；不可信贡献者在加固的 OCI 沙盒中运行；Fair Source（`FSL-1.1-Apache-2.0` 核心 + `Apache-2.0` 边缘组件）让从独立开发者到大型企业的内部使用都 **100% 免费**（[SECURITY.md](../../SECURITY.md) · [通俗许可指南](../../docs/LICENSING.md)）。

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="任务透镜与 Lean 4 证明求解前沿">
      <br><b>任务透镜与证明求解前沿</b> — 导入深度滑块、可缩放证明搜索树、实时脉冲节点与认识论标记。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="仓库用途设置向导">
      <br><b>仓库用途设置向导</b> — 一键按需配置编码、Lean 4、理论研究与团队运营模块、透镜及盲审。
    </td>
  </tr>
</table>

---

## 从 1 到 10,000 个智能体的渐进扩展

SwarmCNS 采用渐进式扩展设计，确保小型仓库永远无需承担复杂性税负——默认保持纯 Git Markdown，仅在车队增长时按需解锁带索引本地池、共享皮层黑板（Shared Cortex）、投机式合并列车以及联邦多 Pod 镜像（完整指南：**[超大规模蜂群手册](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)**）。

| 层级 | 模式 | 车队规模 | 已验证架构与 `$0.00` 回执指标 |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *（默认）* | `1–20` 个智能体 | 纯 Markdown、零 SQLite 导入、零守护进程、优先级保护看板轮转、`epic:` 路由与懒加载工作树端口。 |
| **Tier 1** | `git_indexed` *（按需启用）* | `20–1,000` 个智能体 | `O_APPEND` 卡片分片 + 池化 3-DB WAL（`state`/`leases`/`board`）、分段基数树租约、**共享皮层**（`<10ms` 赫布召回）与投机式 `O(log B)` `cns merge-train`。**`100` 操作系统进程：** 稳态 p99 `17.24ms`（峰值 `54.36ms`），对比纯模式 `382.23ms`（`0` 双重认领、`0` 关键丢失、`0` 损坏）。**`1,000` 虚拟智能体：** 卡片 p95 `0.395ms`、分页 p95 `0.083ms`、`7/8` 合并列车着陆、`0` 泄漏。 |
| **Tier 2** | `federated_refs` *（多 Pod）* | `1,000–10,000+` 个智能体 | 多 Pod 裸镜像（`reftable` + `commit-graph` + `midx`）、开放 SPI（`LeaseProviderSPI`、`BoardTransportSPI`、`CortexSyncSPI`）、5 层树形架构（`max_escalation_depth = 4`）、分级 `Squad → Area → main` 合并列车与集群热力图。**`10,000` 斜率测试：** `cpu_slope=0.900`、`mem_slope=0.965`、基数树 p99 `0.053ms`、`87` 根令牌、`0` 泄漏。 |

每次发布都会通过 **`$0.00` `cns sim-scale --tier all --chaos`**（`4/4` 混沌检验全部通过：多重 `SIGKILL` + 索引重建、`60s` 时钟偏移宽限、损坏 JSONL 尾部截断以及 `100×` CAS 惊群）与在线 **3 容器 Git 2.47.3 `reftable` Docker 端到端测试**（跨 Pod 皮层增量同步延迟 `0.768s`、`race:2` 竞速自动替代、`O(log B)` 合并列车以及零跨作用域泄漏）。

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="超大规模 Pod 规划器与生命周期">
      <br><b>超大规模 Pod 规划器与生命周期</b> — 自动 Tier 0/1/2 拓扑 sizing、低重叠 Epic 划分与无损迁移/回退。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="A2A 协议桥与多实验室模型组合">
      <br><b>A2A 桥与多实验室模型组合</b> — 本地回环 A2A 代理卡与 4 步跨厂商模型预设及范围出口护栏。
    </td>
  </tr>
</table>

---

## SwarmCNS™ Hub 与开放蜂群对决

**[https://hub.swarmcns.ai](https://hub.swarmcns.ai)** 是免费、开放的社区实时可加入 SwarmCNS 仓库目录，涵盖竞技**对决**、**开放构建**、**研究**、**漏洞猎杀**、**游戏黑客松**与 **Catalyst** 项目——完全依据密码学证明而非自报截图进行排名（[SwarmCNS Hub 手册](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)）。

- **4 预言机 OIDC + Sigstore 裁判：** 本地回执仅作为未排名遥测；官方排名与四轴 Cred 仅由经 GitHub Artifact Attestations 校验的 Fork 安全 GitHub Actions OIDC 运行签发（`lean4_kernel`、`deterministic_sandbox`、`empirical_repro`、`oss_catalyst`）。
- **分片 Cloudflare Workers/D1 边缘扩展（`v1.2.0`）：** 通过 **1,000 智能体边缘规模**测试，配备 `N=16` 个 D1 `counter_shards`（键集排行榜 p95 `11.79ms`、FTS5 搜索 `9.35ms`）、带死信队列（DLQ）的分离同步/OG 队列与边缘缓存。
- **64-PR 批量 Merkle 轮次与 2-of-3 联邦法定人数：** RFC 8785 JCS + SHA-256 Merkle 批量证明将 GitHub API 调用量削减 **`128×`**（每 `64`-PR 轮次仅 `2` 次 API 调用，对比 `256` 次），配合 Web Crypto 2-of-3 联邦法定人数晋升（`Ed25519`/`ES256`/`RS256`）。
- **可控成本护栏与 `/admin`：** 可配置的 **`$200/月` 支出护栏**（`$50/$100/$150/$200` 渐进告警阈值）、先软后硬的速率防护以及 7 标签页 `/admin` 控制平面。

---

## 60 秒一次性仓库体验（零风险）

在临时目录中体验 `/recap`、Anti-YOLO 决策简报和 `cns find-session`，结束后直接删除目录即可（[体验提示词](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)）：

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

## 快速开始（60 秒）

环境要求：macOS 或 Linux，已安装 **Git** 与 **Python 3.10+**（`PyYAML`）。

```sh
# 1. 从 PyPI 安装 SwarmCNS CLI 与 MCP 服务器
pip install swarmcns

# 2. 轻量 Thin-Repo 初始化（<80 行，零内置 Python；离线环境可加 --vendor）
cns init --repo .

# 3. 创建史诗，再创建、认领、用真实测试验证并释放一张工作卡片
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "Core App"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Implement auth"
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/auth.py
cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q
cns release S1-01 --agent agent-1 --status done --note "Verified tests" --epic specs/EPIC_001_APP

# 4. 在第二台笔记本上：同意优先、零改动加入（自动 refs/cns/* 同步 + Fork 只读降级）
cns join
cns board tail

# 5. 打开实时本地仪表盘（仅监听回环地址 127.0.0.1）
cns ui
```

也可以直接将 **[入门提示词](../../instructions/GET_STARTED_PROMPT.md)** 粘贴到任意编程智能体中（或先用 **[演练提示词](../../instructions/DRY_RUN_PROMPT.md)** 在隔离副本中试用）。完整安装、IDE 插件与安全升级请参阅 **[QUICKSTART.zh-CN.md](QUICKSTART.zh-CN.md)** 与 **[docs/INSTALLATION.md](../../docs/INSTALLATION.md)**。

**兼容工具：** Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Cognition Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Block Goose · Sourcegraph Amp · VS Code / GitHub Copilot · Claude Desktop · Nous Research Hermes · LangGraph · CrewAI · Google ADK · OpenAI Agents SDK · PydanticAI · 以及任何 MCP 或 ACP 客户端。

---

## 使用 SwarmCNS 的五种方式

**默认轻量核心**——从简单的 Git 卡片起步，仅在项目真正需要时再开启跨模型复审、专家团队、工作流或 Autopilot：

- **独立开发者：** 将决策、工作历史、关联工作树与 `cns rewind` 负记忆保留在 Git 中，让单人会话跨对话重置永不丢上下文（[用户指南](../../docs/USER_GUIDE.md) · [工作树与 `cns rewind` 手册](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)）。
- **多 IDE 超级蜂群：** 用原子文件锁、实时交接板和零信任沙盒在同一个仓库上运行多个编程 IDE 与并行对话（[本地超级蜂群手册](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [安全模型](../../SECURITY.md)）。
- **团队、工作流与评审组（按需启用）：** 引入现成的智能体团队、只读专家人格、多轮辩证评审组以及纯 YAML 可复用工作流（[工作流、团队、人格与评审组手册](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md)）。
- **外部机器人中枢（不止于编码）：** 将邮件桥接、社交监控、CRM 管道和客服告警汇聚到隔离的分诊队列中，让机器人安全协作而无需直接写入仓库（[外部机器人手册](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [收件箱与邮件桥接手册](../../docs/handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)）。
- **按需 Autopilot 与 `$0` 自动维护：** 在人类拥有的 AI 宪法、预算上限和 `<= 5s` 急停开关保护下安全跨越自主等级 0–5——或先在 **[高级测试实验室](../../examples/advanced-test-lab/README.md)** 中以 `$0` 离线体验全部功能（[自主项目生命周期手册](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)）。

### 选择你的自主等级（0–5 级）

| 等级 | 模式 | 启动方式 | 核心护栏 |
| :--- | :--- | :--- | :--- |
| **0–1** | **个人 Git 记忆与引导队列** | `cns new` → `claim` → `verify` → `release` | 零仪式感、原子文件锁、SHA-256 测试回执 |
| **2** | **协同蜂群、团队与评审组** | `/swarm`, `/cns-flow`, `/cns-panel`, `cns teams` | 互不重叠的文件归属锁、只读复审人格、人工检查点 |
| **3–4** | **Autopilot 金丝雀与有界多波次** | `/cns-autopilot dry-run` → `start --once` | 隔离工作树、花费上限、跨模型验证、`<= 5s` 急停开关 |
| **5** | **反射驱动的持续 Autopilot** | `cns reflex eval` + `cns service install` | 人类拥有的 AI 宪法、决策回滚、硬性人工审批边界 |

---

## 平台能力一览

| 能力 | SwarmCNS 带来的价值 | 深入了解 |
| :--- | :--- | :--- |
| **形式化验证与压力测试** | **130 个 Lean 4 证明模块**（`1,116` 公开 / `1,320` 总定理，`0 sorry`，`0 axiom`）、**30 个 TLA+ 并发模型**（`65` 组配置）、**32 个 `$0` Sim-Lab 场景**、`<1s` 静态安全棘轮、**`$0.00` `cns sim-scale`**（`100 → 1,000 → 10,000` 智能体 + 自适应混沌），以及在线 3 容器 Git 2.47.3 `reftable` Docker 端到端测试。 | [docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [形式化验证手册](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **原生 MCP、ACP 与 A2A 服务器** | 零依赖的 `stdio` 与本地 HTTP MCP 服务器，暴露 **`8` 套最小权限配置下的 `97` 个工具**（`core=20` 保持不变）（精简 `20` 工具默认值、`7` 工具 `primitives` 精简配置、`14` 工具云工作节点配置），支持按访问者隔离的内存缓存（热读/搜索 `<50ms`）与有界批量建卡（`cns_new_cards_batch`）、1 命令 `cns mcp setup`、`16` 套 IDE/客户端预设、**`9` 个零依赖智能体框架适配器**、原生 `cns acp serve` 以及回环 **`cns a2a serve`** JSON-RPC 2.0 桥接器。 | [幕僚长 MCP 手册](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [A2A 与通用互操作手册](../../docs/handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) |
| **官方 IDE 插件与安全升级** | 在 **10 大 IDE 生态**中无冲突安装，内置原生 `/cns*` 斜杠命令、按需技能（`0` 常驻上下文膨胀）、`cns ship-check` 膨胀检测以及 `<5s` 非破坏性 `--upgrade`。 | [docs/INSTALLATION.md](../../docs/INSTALLATION.md) · [IDE 插件手册](../../docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **本地 GraphRAG 召回与高速搜索** | 本地 `0o600` 权限 SQLite FTS5 + 2 跳图召回（`cns recall`）与即时卡片检索（`cns find`），在公开与私有工作区之间执行严格的隐私分区。 | [知识工厂手册](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [召回手册](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **可组合模块、蓝图与存储后端** | 零依赖核心（`PyYAML` + Python 标准库）、可插拔 Git/SQLite/插件存储后端、加密 S3/R2 副本同步（`cns replica`）、可移植单命名空间 Kubernetes 安装器（`cns deploy`）、`8` 个可选领域模块（Autopilot、Theory、Lean 4、Experiments、Releases、CRM/Ops、GitHub、Trackers）、可复用 YAML 蓝图与 **60 篇操作手册**。 | [平台架构图谱](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [60 篇手册](../../docs/handbooks/README.md) |

---

## `v2.19.1` 更新亮点

- **实时聚焦仪表盘与双向聊天/看板决策同步（`v2.19.1`）：** 概览默认直接聚焦当前活跃与最近活动的史诗，提供紧凑的时间窗口选择器（`5m` / `30m` / `1h` / `3h` / `24h`），将未触碰的旧开放史诗保留在 **Open Epics** 中；所有者关注抽屉新增内联 **回复 / 丢弃 / 在聊天中讨论**，IDE `PreInvocation` 钩子自动在对话中推送待决事项，`cns gc --shipped --apply` 自动清理已发布和过期的决策（[仪表盘导览](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)）。
- **自主运行时规模自适应与微蜂群历史均值估算（`v2.19.1`）：** 默认 `auto_adapt_mode: "safe_local"` 自动启用零 Git 改动的临时本地拓扑覆盖（2 次心跳滞后防抖）、本地副本 KV 缓存亲和与 `$0` 微蜂群试运行预览；微蜂群估算同时展示历史均值与最坏上限，收紧在线状态 TTL 至 30 分钟，并新增发布截图新鲜度门控 — 由 **129 个 Lean 4 模块（1,107 条公开 / 1,311 条总定理，0 sorry）**、**30 个 TLA+ 模型（65 项配置）**、**32 个 `$0` Sim-Lab 场景**、**3,835 个界面键 × 14 种语言**、**60 本手册**与 **128 条 FAQ** 保障（[docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)）。
- **滚动发布与安全修复（`v2.19.1`）：** 允许 `owner` 角色在 `cns/topology.yaml` 下向 `@all` 广播，消除维护 `HOLD` 导致的 `ERR_SHARED_RUNTIME_BUSY` 误报，新增 `cns doctor --fix-stale-versions`，并消除 `gitleaks` 熵值误报（[`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)）。

### `v2.19.0` 亮点回顾

- **中立的多仓库自组织与操作前路由（`v2.19.0`）：** 单仓库保持零开销；多仓库环境自动维护私有本地注册表（`cns portfolio presence`），为共享运行时升级提供防并发文件锁保护，支持互不重叠的协调器槽位，并在修改文件前返回确定的 `cns ambient route-check` 路由结论（[多仓库自组织、规则、钩子与统一待办手册](../../docs/handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)）。
- **通用会话标题、升级安全的本地规则与声明式钩子（`v2.19.0`）：** 通过仅限回环并经过净化的 `cns session title` 在 13 款客户端同步标签标题与在线状态；自定义仓库规则可放入 `.cns/rules/*.md`（在 `--upgrade` 与 `doctor --fix` 期间原样保留）；`cns/cns_hooks.yaml` 在默认拒绝安全门下绑定六个生命周期事件（[多仓库自组织、规则、钩子与统一待办手册](../../docs/handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)）。
- **统一所有者关注中心与即时可搜索设置（`v2.19.0`）：** 将全部五类待办汇总至 `cns attention`、只读 `cns_attention_summary`（保持 `core=20` 冻结，共 `96` 个 MCP 工具）与单一仪表盘抽屉；设置弹窗在 `<30ms` 内即时打开并支持跨标签搜索、分节跳转、可折叠面板、安全聊天深链、精简消息流筛选、仅活跃哨兵与独立模块标签 — 由 **127 个 Lean 4 模块（1,091 条公开 / 1,295 条总定理，0 sorry）**、**28 个 TLA+ 模型（61 项配置）**、**30 个 `$0` Sim-Lab 场景**、**3,820 个界面键 × 14 种语言**、**59 本手册**与 **128 条 FAQ** 保障（[docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)）。

### `v2.18.0` 亮点回顾

- **零成本规模与负载顾问（`v2.18.0`）：** 离线只读阈值检测仅在并发智能体数、待办队列或本地推理端点超过阈值时，通过 `cns hints`、`cns next`、信息级 `DOC-25` 与默认隐藏的概览横幅给出可关闭的建议——单人仓库零噪音、零网络调用（[微蜂群、拓扑与缓存亲和性手册](../../docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [`CHANGELOG.md#2180--2026-12-30`](../../CHANGELOG.md#2180--2026-12-30)）。
- **可选 Autopilot 微蜂群路由与 Hub v1.3 架构镜像（`v2.18.0`）：** 默认关闭、`$0` dry-run 优先、支持急停抢占、单次审批令牌、原子预算预留与无条件隔离（零变更权限）；`cns join --hub` 镜像可选拓扑预设与仅作参考的评分细则（零 Cred 影响）（[`CHANGELOG.md#2180--2026-12-30`](../../CHANGELOG.md#2180--2026-12-30)）。
- **Plugin SPI `v1.4`、响应式看板子循环与未读 HOLD 屏障（`v2.18.0`）：** 全局安装固定 Python `>=3.10`，向仪表盘标签钩子传递只读上下文，强制锁定所有 POST CSRF，新增多仓库组合标签、域隔离令牌与脱敏诊断，升级看板监听至亚秒级 OS 文件事件（含实时心跳与 `shell=False` 钩子），并在存在未读 HOLD 指令时阻断推送前检查（退出码 `12`）——由 **`123` 个 Lean 4 模块（`1,058` 公开 / `1,262` 总定理，`0 sorry`）**、**`26` 个 TLA+ 模型（`57` 组配置）**、**`27` 个 `$0` Sim-Lab 场景**、**`3,771` 条 UI 词条 × `14` 种语言**与 **`58` 本手册**提供保障（[Plugin SPI 手册](../../docs/handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [docs/VERIFICATION.md](../../docs/VERIFICATION.md)）。

### 近期发布

- **可选微蜂群、声明式拓扑、副本缓存亲和性与原生 Herdr v2（`v2.17.0`）：** 新增 dry-run 优先的小模型批量推理与无条件 `<untrusted_micro_swarm>` 隔离（`cns micro-swarm`）、声明式 YAML 通信拓扑（`cns topology`）、Jump Consistent Hash KV 前缀缓存亲和性（`cns models pool`）及防 DNS 重绑定固定、原生 Herdr v2 驾驶舱 Mod、第 `#57`/`#58` 本手册、`ProfileDeniedError` 提示与单人 TTY 覆盖修复（[`CHANGELOG.md#2170--2026-12-30`](../../CHANGELOG.md#2170--2026-12-30)）。

- **自适应智能、自我优化编排、云端 Pod 自动恢复与加密副本同步（`v2.14.0`）：** 与模型无关的 `effort` 控制、`7` 工具 `primitives` 配置、`cns mcp setup`、`cns ship-check`、`cns epic split`、`cns pod recover`、`cns replica`、零回边 Cortex、`STALE_CONTRACT` 契约驱逐、`112` 个 Lean 4 模块（`994` 条公开定理）、`22` 个 TLA+ 模型（`49/49` 配置）、`$0.00` 自适应 Sim-Lab 与第 `#56` 篇手册（[自适应编排手册](../../docs/handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [`CHANGELOG.md#2140--2026-12-28`](../../CHANGELOG.md#2140--2026-12-28)）。

- **任务透镜、盲审、动作策略、A2A 桥接与 Pod 自动化（`v2.13.0`）：** 新增解前沿引擎与任务透镜（`cns frontier`）、剥离推理的盲审、带一次性审批令牌的默认拒绝 `cns/action_policy.yaml`、回环凭据网关、回环 A2A 桥接、跨实验室模型组合、四阶段 `cns storage relocate`、用途向导与 Pod 生命周期自动化（[任务透镜手册](../../docs/handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md) · [盲审与动作策略手册](../../docs/handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md) · [`CHANGELOG.md#2130--2026-12-27`](../../CHANGELOG.md#2130--2026-12-27)）。

- **超大规模核心（`1 → 10,000+` 智能体）、共享皮层、投机式合并列车与 Hub `v1.2.0`（`v2.12.0`）：** 交付 `11` 个超大规模模块，在保持 Tier 0（`git_plain`）零开销的同时解锁 Tier 1（`git_indexed`、池化 3-DB WAL、分段基数树租约、共享皮层黑板、`O(log B)` `cns merge-train`）与 Tier 2（`federated_refs`、多 Pod `reftable` 镜像、集群热力图），经在线 3 容器 Git 2.47.3 Docker E2E 与 `$0.00` `cns sim-scale` 验证，并配合 Hub `v1.2.0` 64-PR Merkle 轮次（API 调用削减 `128×`）、2-of-3 法定人数与 `$200/月` 支出护栏（[超大规模蜂群手册](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md) · [`CHANGELOG.md#2120--2026-12-27`](../../CHANGELOG.md#2120--2026-12-27)）。

- **零丢失高优先级看板轮转、史诗频道定向路由与规模化加固（`v2.10.1`）：** 保护未确认的关键、指令、升级、负责人及 `needs_human` 消息免受轮转丢弃，将 `--to-epic` 路由至 `epic:` 频道，新增 `O(M+S)` 指令游标扫描与状态门控监听，按 24 小时 TTL 清理已解决的环境冲突，流式分页 `/api/board/archive`，使工作树端口分配变为可选（`--allocate-ports`），并将隐私扫描切换为 `O(tokens)` 匹配器（[`CHANGELOG.md#2101--2026-12-26`](../../CHANGELOG.md#2101--2026-12-26)）。
- **SwarmCNS™ Hub 协议、`cns hub` CLI、OIDC 证明与 6 项 Hub 证明（`v2.10.0`）：** 通过自愿启用的 `cns/hub.yaml`、SSRF 固定的 `cns hub` CLI、Apache-2.0 OIDC + Sigstore 报告器（`actions/cns-hub-report/`）、6 项 Lean 4 Hub 证明、`CnsHubCredLedger.tla`、强化 Lean 元编程审计、精确标签 `scripts/install.py --ref` / `--released`、14 语言 Hub/About/Support 链接与手册 `#51` 连接 **[hub.swarmcns.ai](https://hub.swarmcns.ai)**（[`CHANGELOG.md#2100--2026-12-26`](../../CHANGELOG.md#2100--2026-12-26)）。
- **更干净的积压项对账（`v2.9.1`）、工作树竞赛模式与 Herdr 生态包（`v2.9.0`）：** 消除已交付积压项误报，新增带不重叠本地端口的 Best-of-N `cns worktree race`、只读验证器、`refs/cns-backups/*` 快照、离线 `cns merge-audit`、轻量 `Apache-2.0` Herdr 插件与 500ms 内渐进式仪表盘加载（[工作树竞赛与 Herdr 手册](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)）。
- **HiDPI 赫布画布（`v2.8.1`）、Thin-Repo 默认与零改动 `cns join`（`v2.8.0`）：** 流畅 HiDPI 2D Canvas **图表 → 赫布记忆图**（含史诗宏观视图与操作洞察）、`<80` 行零 Python Thin-Repo 默认配置（自动 `refs/cns/*` 同步、Fork 只读降级）与同意优先零改动 `cns join`（[Thin-Repo 与蜂群加入手册](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](../../CHANGELOG.md#280--2026-12-25)）。
- **云端智能体、双读迁移、赫布回填与基础演进（`v2.4.0`–`v2.7.6`）：** 覆盖 7 大云平台的一键适配器（`cns cloud init`、`14` 工具 `cloud_worker` MCP）、安全旧版迁移、自动哨兵清理、直接赫布强化与回填、可插拔存储后端、上游漂移雷达、预检一致性门控、蜂群任务链、环境发现与 OpenAPI 路由（[`CHANGELOG.md#270--2026-12-21`](../../CHANGELOG.md#270--2026-12-21)）。
- **获取更新：** 在 **[https://updates.swarmcns.ai](https://updates.swarmcns.ai)** 订阅发布公告与 Atom 订阅源，或在 **[CHANGELOG.md](../../CHANGELOG.md)** 中查看完整技术变更记录。

---

## 核心 CLI（6 条日常命令）

| 命令 | 用途 |
| :--- | :--- |
| `cns join` / `cns board tail` | 在新克隆仓库上零改动加入蜂群，并拉取最新远程公告板消息 |
| `cns ready --epic specs/EPIC_001_APP` | 列出依赖已全部满足的待办工作卡片 |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | 原子锁定卡片并声明归属文件路径 |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | 记录防篡改的 SHA-256 验证回执 |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | 释放锁并将工作标记为已完成 |
| `cns recall "auth token" --limit 8` / `cns digest --strategy` | 检索本地 GraphRAG 记忆或输出本地策略简报 |
| `cns chain status` / `cns followon list` / `cns doctor` | 检查后台任务链、后续台账或仓库健康状况 |

```sh
# 零改动加入克隆仓库、拉取最新公告板消息，再执行日常循环
cns join
cns board tail
cns ready --epic specs/EPIC_001_APP
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/app.py
cns release S1-01 --agent agent-1 --status done --note "Tests green" --epic specs/EPIC_001_APP
cns checkpoint --epic specs/EPIC_001_APP

# 多流任务链、持久后续台账、本地策略简报与可选上游雷达
cns chain status
cns followon list
cns digest --strategy
cns upstream status
```

在完整的 **[CLI 参考（`docs/CLI_REFERENCE.md`）](../../docs/CLI_REFERENCE.md)** 中查看所有子命令、超级蜂群协作板操作、沙盒校验与 MCP 服务器参数。

---

## Fair Source 许可证、构建历程与社区

### Fair Source 许可证（`FSL-1.1-Apache-2.0` 核心 + `Apache-2.0` 边缘组件）

- **个人、学术、科研与企业内部使用 100% 免费：** 个人、初创公司与大型企业均可在个人或商业仓库中自由使用 SwarmCNS（`FSL-1.1-Apache-2.0`，`Copyright (c) 2026 Nova Spivack`），并在 2 年后自动转换为 **`Apache-2.0`**（[LICENSE](../../LICENSE) · [通俗许可指南（`docs/LICENSING.md`）](../../docs/LICENSING.md)）。
- **`Apache-2.0` 边缘组件：** 直接操作仓库的 CI Actions（`actions/cns-proof-check/`）、IDE 插件（`plugins/`）、技能以及 CI 模板（`examples/ci/`）均采用 **`Apache-2.0`** 许可。*（历史版本 `<= v1.10.x` 保持 `AGPL-3.0-only`；商业 OEM/托管许可请联系 **[support@swarmcns.ai](mailto:support@swarmcns.ai)**。）*
- **运行边界：** SwarmCNS 是本地 Git 原生控制平面——单个文件写入具有崩溃原子性，多文件检查点采用协调的单写入者更新，本地仪表盘严格绑定回环地址（`127.0.0.1` / `localhost` / `::1`），且除非显式传入 `--writable`，否则始终以只读模式运行（[架构说明](../../docs/ARCHITECTURE.md) · [安全模型](../../SECURITY.md)）。

### SwarmCNS 如何构建与多智能体来源

SwarmCNS 诞生于跨 Cursor、Claude Code、Codex 和 Antigravity 编写约 **1500 万行智能体代码**的实战之中——随后使用 SwarmCNS 自身来协调针对其代码库的多 IDE 超级蜂群。该项目由 **Nova Spivack** 创建并维护，由以下工具协同构建：

1. **Antigravity** — 贯穿 SwarmCNS `v0.1` 至 `v2.14.0` 的主要构建者与多智能体超级蜂群编排器，主导了 Git 原生核心 CLI、MCP 服务器、本地仪表盘、可选模块与形式化验证套件。
2. **Claude Code** — 跨 IDE 协同开发、可选 Theory & Reasoning 模块贡献与多会话测试。
3. **Codex** — 跨 IDE 协同测试、CLI 打磨与代码审查。
4. **Grok Build（原 Cursor）** — 跨 IDE 协同测试、工作区集成与界面迭代。

### 贡献、安全与社区

- **贡献代码与报告安全问题：** 欢迎遵循 **[CONTRIBUTING.md](../../CONTRIBUTING.md)** 与 **[CLA.md](../../CLA.md)** 提交 Pull Request；安全问题或私密支持请发送邮件至 **[support@swarmcns.ai](mailto:support@swarmcns.ai)**（[SECURITY.md](../../SECURITY.md)）。
- **支持 SwarmCNS™：** SwarmCNS 与 SwarmCNS Hub 均为免费开放基础设施。欢迎通过 **[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** 或向 **USDT（Ethereum / ERC-20）** 地址 `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` 捐赠支持开发与托管（[二维码与详情](https://hub.swarmcns.ai/about#support)）。
- **Star、登记与交流：** **[给本仓库点 Star](https://github.com/swarmcns/swarmcns)** · **[探索 SwarmCNS Hub](https://hub.swarmcns.ai)** · **[在 updates.swarmcns.ai 登记](https://updates.swarmcns.ai)** · **[加入 GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions)**。
