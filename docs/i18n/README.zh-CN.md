<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: ba32068a6feb91cb8c12f95a819a9b2c2431e0fed2cb504ae1d7bb4b04cf9828 -->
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

[快速开始](QUICKSTART.zh-CN.md) · [安装与插件](../../docs/INSTALLATION.md) · [CLI 参考](../../docs/CLI_REFERENCE.md) · [仪表盘导览](../../docs/DASHBOARD_TOUR.md) · [平台架构图谱](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [对比矩阵](../../docs/COMPARISON_MATRIX.md) · [操作手册（51 篇指南）](../../docs/handbooks/README.md) · [常见问题（116 问）](../../docs/FAQ.md) · [安全模型](../../SECURITY.md) · [验证报告](../../docs/VERIFICATION.md)

**在 X 上关注我们：** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Star、登记与动态：** **[GitHub Star](https://github.com/swarmcns/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)**（[公告 Atom](https://updates.swarmcns.ai/feed.atom) · [发布 Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions)）

*语言版本：🇺🇸 [English](../../README.md) · 🇨🇳 **简体中文** · 🇯🇵 [日本語](README.ja.md) · 🇰🇷 [한국어](README.ko.md) · 🇪🇸 [Español](README.es.md) · 🇧🇷 [Português](README.pt-BR.md) · 🇩🇪 [Deutsch](README.de.md) · 🇫🇷 [Français](README.fr.md)* *（仪表盘 UI 支持 **15 种语言**，含阿拉伯语与希伯来语 RTL）*

*AI 编程智能体：请阅读 [`llms.txt`](../../llms.txt) 获取完整的单次平台索引。*

---

## 实时仪表盘与视觉导览

启动本地、零 CDN 的仪表盘（`cns ui`，或运行 `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766` 体验内置**演示项目**）：

![SwarmCNS 实时仪表盘概览](../../docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-kanban.png" alt="看板与卡片操作">
      <br><b>看板与卡片操作</b> — 拖拽调整队列优先级、文件作用域锁以及实时卡片操作。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-board.png" alt="跨 IDE 超级蜂群协作板与在线状态">
      <br><b>跨 IDE 超级蜂群协作板与在线状态</b> — 实时多 IDE 会话、资源预留与串行交接线程。
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-autopilot.png" alt="按需启用的 Autopilot 与急停开关">
      <br><b>按需启用的 Autopilot 与急停开关</b> — 有界自主波次、预算分级与 <code>&lt;= 5s</code> 全局急停。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="知识图谱与 GraphRAG 召回">
      <br><b>知识图谱与 GraphRAG 召回</b> — 将决策、文档与代码串联起来的交互式图谱。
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

- **仓库即载体（Thin Repo）、自动 `refs/cns/*` 同步与零改动 `cns join`：** 只需 `<80` 行 Apache-2.0 声明式配置、零内置 Python 即可接入任意 Git 仓库（离线/内置环境仍可通过 `--vendor` 启用）。跨机器自动 `refs/cns/*` 同步负责协调文件归属锁与实时看板，并在无写权限的 Fork 上优雅降级为只读；同意优先的 `cns join` 让第二台笔记本零跟踪文件改动即可加入蜂群（[Thin-Repo 与蜂群加入手册](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)）。
- **跨设备、跨团队的跨 IDE 超级蜂群（基于纯 Git）：** 将 Claude Code、Codex、Antigravity、Cursor、Gemini CLI 和 OpenClaw 协同运行——无论是单台笔记本、多台机器还是分布式团队——都无需云服务器或数据库。环境感知的节点发现、`<200ms` 预检一致性校验、文件归属锁、关联 Git 工作树与签名 Git 引用让并行智能体高效协作而不发生合并冲突（[本地超级蜂群手册](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [多用户管理手册](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)）。
- **密码学级 PR 验证（`Verified by SwarmCNS`）与跨模型复审：** 终结“虚假完成”和流于形式的 AI 拉取请求。每项已完成的任务都携带绑定到确切修改文件的防篡改 SHA-256 测试回执、可选的 `Writer != Auditor` 跨模型复审（让模型永不给自己打分）、盲测留出集校验，以及一个 5 行 GitHub Action，在合并前拦截未经验证或越界修改的 PR（[PR 证明与信任手册](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [跨模型验证手册](../../docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)）。
- **时间旅行回溯、负记忆与因果决策回滚：** 当智能体陷入僵局或架构选择被证明有误时干净恢复。`cns rewind` 会回滚失败尝试并保存结构化的“负记忆”，防止下一个智能体重复同样的错误；因果决策回滚则能安全撤销下游依赖工作而不会覆盖人类提交（[工作树与 `cns rewind` 手册](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [自主项目生命周期手册](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)）。
- **零成本 Git 记忆、Hebbian GraphRAG 召回与新鲜度校验：** 重置对话时不再丢失架构上下文。SwarmCNS 直接在 Git 中对决策、规格与团队经验进行版本控制，通过自强化的 Hebbian GraphRAG 召回（`cns recall`）在本地建立索引——学习哪些修复和设计路径在实践中真正奏效——并通过 `cns resolve` 验证导出的文档是否仍由最新决策支撑，零向量数据库费用（可在本地控制台 **Graphs → 赫布记忆图** 中以连边强度热力图实时可视化）（[知识工厂手册](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [控制台导览](../../docs/DASHBOARD_TOUR.md)）。
- **零遗漏后续台账与多流后台链：** 不再让后续任务和待定决策淹没在聊天记录里。SwarmCNS 会自动在对话、仪表盘、MCP 和 Autopilot 中捕获并追踪持久化的后续事项（`cns followon`），并让单一编排器运行顺序化的多流后台任务链（`cns chain`），无需人工反复催促（[自主项目生命周期手册](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [项目编排器手册](../../docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)）。
- **宪法级 Autopilot、可组合工作流、团队与辩证评审组（按需启用）：** 个人编码时使用零仪式感的轻量 Git 卡片，仅在需要时开启自主编排。平滑升级到受边界约束的多波次 Autopilot（自愈重试循环、花费上限、`$0` 自动维护与人类拥有的 AI 宪法），并可搭配纯 YAML 可复用工作流、含人类席位的专家团队以及多轮辩证评审组来打破高难度设计或调试僵局（[工作流、团队与评审组手册](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [突破性发现手册](../../docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)）。
- **可插拔存储后端与多隔离域安全：** 默认从零配置的纯 Git Markdown 起步，也可在团队需要严格数据边界时接入外部伴随仓库、本地 SQLite 数据库或自定义存储插件。公开路线图、创始人私有笔记和部门数据隔离域可在同一个工作区中共存——CLI、仪表盘、搜索和 MCP 全链路自动执行可见性隔离，确保受限数据绝不外泄（[存储基底指南](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)）。
- **数学验证护栏与 `$0` 压力测试仿真实验室：** 多数智能体工具依赖提示词来维持安全，SwarmCNS 则通过机械机制强制保障安全。关键锁、隐私边界与预算停机均由机器检验的 Lean 4 证明、TLA+ 并发模型以及内置的 `$0` 数字孪生仿真实验室提供支撑——经过 20–50 个并发智能体压力测试，实现零认领丢失、零状态损坏以及 `<= 5s` 全局急停开关（[验证与证明](../../docs/VERIFICATION.md) · [形式化验证手册](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)）。
- **实证级 FinOps、角色栈擂台赛与零噪声上游漂移雷达：** 用数据而不是直觉判断哪个模型真正物有所值。按每张已验证卡片的真实成本对比模型（含提示词缓存命中率与返工追踪），开展面对面的角色栈擂台赛（`cns bakeoff`），在 12 家 LLM 供应商之间按硬性美元上限路由任务，并按需开启低噪声监控以感知 CLI、协议或 SDK 的破坏性变更（`cns upstream`）（[控制台与 FinOps 手册](../../docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [上游漂移雷达手册](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)）。
- **不止于编码——公司运营、知识库、机器人车队与科研集群：** SwarmCNS 同样适用于非代码仓库。在隔离流中运行 CRM 管道、邮件与客服分诊、社交/社区监控、个人或公司知识库，以及默认演练模式的 OpenAPI 工具——或启用可选模块来运行 Lean 4 定理证明集群、AutoResearch 实验棘轮与结构化理论追踪（[外部机器人手册](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [CRM 与商业运营手册](../../docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [实验与 AutoResearch 手册](../../docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)）。
- **14 语言离线仪表盘、终端控制台与原生 MCP/ACP：** 在高速、零 CDN 的本地仪表盘（支持 14 种语言，含阿拉伯语与希伯来语 RTL；提供看板、地铁图、知识图谱与实时节点冲突解决器）或终端控制台（`cns top`）中总览整个车队，并通过最小权限 MCP 与 ACP 连接任意 IDE 或智能体框架（[仪表盘导览](../../docs/DASHBOARD_TOUR.md) · [幕僚长 MCP 手册](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)）。
- **本地优先隐私、零信任沙盒与 Fair Source 自由：** 从第一天起就为真实生产与商业仓库打造。四种隐私姿态将私有策略、PII 与密钥牢牢挡在公开 Git 之外；不可信贡献者在加固的 OCI 沙盒中运行；Fair Source（`FSL-1.1-Apache-2.0` 核心 + `Apache-2.0` 边缘组件）让从独立开发者到大型企业的内部使用都 **100% 免费**（[SECURITY.md](../../SECURITY.md) · [通俗许可指南](../../docs/LICENSING.md)）。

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
| **形式化验证与压力测试** | **95 个 Lean 4 证明模块**（`795` 条公开 / `975` 条总定理，`0 sorry`，`0 axiom`）、**15 个 TLA+ 并发模型**（`30` 组配置）、`<1s` 静态安全棘轮、内置 `$0` 数字孪生仿真实验室（`cns sim-lab`），以及 20–50 个智能体的规模压测——零认领丢失、零状态损坏。 | [docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [形式化验证手册](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **原生 MCP 与 ACP 服务器** | 零依赖的 `stdio` 与本地 HTTP MCP 服务器，暴露 **`7` 套最小权限配置下的 `90` 个工具**（精简 `20` 工具默认值，新增受限 `14` 工具云工作节点配置）、`16` 套 IDE/客户端预设、智能体框架接入配方及原生 `cns acp serve`。 | [幕僚长 MCP 手册](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [MCP 配置](../../docs/CLI_REFERENCE.md#least-privilege-mcp-profiles--tool-tiers) |
| **官方 IDE 插件与安全升级** | 在 **10 大 IDE 生态**中无冲突安装，内置原生 `/cns*` 斜杠命令、按需技能（`0` 常驻上下文膨胀），以及 `<5s` 非破坏性 `--upgrade`。 | [docs/INSTALLATION.md](../../docs/INSTALLATION.md) · [IDE 插件手册](../../docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **本地 GraphRAG 召回与高速搜索** | 本地 `0o600` 权限 SQLite FTS5 + 2 跳图召回（`cns recall`）与即时卡片检索（`cns find`），在公开与私有工作区之间执行严格的隐私分区。 | [知识工厂手册](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [召回手册](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **可组合模块、蓝图与存储后端** | 零依赖核心（`PyYAML` + Python 标准库）、可插拔 Git/SQLite/插件存储后端、`8` 个可选领域模块（Autopilot、Theory、Lean 4、Experiments、Releases、CRM/Ops、GitHub、Trackers）、可复用 YAML 蓝图与 **51 篇操作手册**。 | [平台架构图谱](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [51 篇手册](../../docs/handbooks/README.md) |

---

## `v2.10.1` 更新亮点

- **零丢失高优先级看板轮转、史诗频道定向路由与规模化加固（`v2.10.1`）：** 保护未确认的关键、指令、升级、负责人及 `needs_human` 消息免受闲聊轮转和远程同步丢弃；将 `--to-epic` 的多智能体/离线消息路由至 `epic:<EPIC_ID>` 而非 `@all`；新增 `O(M+S)` 指令游标扫描与基于文件状态门控的看板监听；按可配置的 24 小时归档 TTL 清理已解决的环境冲突；将经过隐私过滤的 `/api/board/archive` 切换为反向流式分页；通过可选的 `--allocate-ports` 解除 `6,143` 个工作树的端口上限（保持竞速模式端口不变）；并将庞大的私有 ID 正则表达式替换为 `O(tokens)` 的 `frozenset` 匹配器——对小型纯 Git 仓库保持零开销（[`CHANGELOG.md#2101--2026-12-26`](../../CHANGELOG.md#2101--2026-12-26)）。

- **SwarmCNS™ Hub 协议、`cns hub` CLI、OIDC 证明与 6 项新形式化证明（`v2.10.0`）：** 通过自愿启用的 `cns/hub.yaml`、SSRF 固定 HTTPS 的 `cns hub` CLI、Apache-2.0 两阶段 OIDC + Sigstore 构建来源证明报告器（`actions/cns-hub-report/`）、6 个全新 Lean 4 门控证明（`#90`–`#95` → `95` 个模块 / `795` 公开 / `975` 总定理）、`CnsHubCredLedger.tla`（`#15`）、强化的上游 Lean 4 元编程审计（`modules/lean/lean_audit.py`）、精确标签安装（`scripts/install.py --ref` / `--released`）、14 语言仪表盘 **Hub ↗**、**About ↗** 与 **♥ Support ↗** 链接以及第 51 篇手册，将任意公开仓库接入 **[hub.swarmcns.ai](https://hub.swarmcns.ai)**（[SwarmCNS Hub 手册](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md) · [`CHANGELOG.md#2100--2026-12-26`](../../CHANGELOG.md#2100--2026-12-26)）。

- **消除 `DOC-12` 误报并修复 `--moved-to` 提示格式（`v2.9.1`）：** 过滤仓库通用标签、常规 QA/迁移词条及明确标注为继续延后的引用，并确保所有 `DOC-12` 修复命令均输出有效的 `--moved-to <EPIC_ID>/<CARD_ID>` 语法（[`CHANGELOG.md#291--2026-12-26`](../../CHANGELOG.md#291--2026-12-26)）。

- **工作树竞赛模式、合并审计与 Herdr 生态包（`v2.9.0`）：** 从不可变分叉提交并行启动多个隔离候选工作树，分配不重叠的本地端口范围、只读验证签出与 `refs/cns-backups/*` 安全快照，按验证回执排序并通过原子 CAS 合并落盘；同时提供离线 `cns merge-audit`、轻量 `Apache-2.0` Herdr 插件与隐私过滤的 `herdr-dagr` JSON 导出（[工作树竞赛与 Herdr 手册](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)）。
- **500ms 内渐进式仪表盘、竞赛视图与赫布画布优化：** 在线 `cns ui` 采用轻量应用壳与不可变静态资源缓存、精简概览首屏载荷、带标签页骨架屏的后台加载、更快的 FinOps 归因、14 语言**工作树竞赛与端口**面板、系统/深色/浅色模式下的 `light-dark()` 色彩解析、宏观控制与可弹出**图例**（[仪表盘导览](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)）。

- **高速 HiDPI Canvas 赫布记忆图与 `DOC-05` 静默化（`v2.8.1`）：** **图表 → 赫布记忆图**升级为流畅的 HiDPI 2D Canvas，提供三套透镜、连线上限、5 关系筛选、史诗宏观视图、3 大洞察面板以及历史已完成史诗的静默 `INFO` 提示（[仪表盘导览](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#281--2026-12-25`](../../CHANGELOG.md#281--2026-12-25)）。

- **Thin-Repo 默认模式、自动 `refs/cns/*` 同步与零差异 `cns join`（`v2.8.0`）：** `cns init` 仅写入 4 个声明式文件（`<80` 行、零内嵌 Python，`--vendor` 保持可选），开启带分叉只读降级的跨机同步，并引入基于同意的 `cns join` 与 `cns board tail`（[Thin-Repo 与蜂群加入手册](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](../../CHANGELOG.md#280--2026-12-25)）。

### 近期发布

- **自动一次性历史赫布回填与 `cns recall --backfill-hebbian`（`v2.7.6`）：** 升级现有仓库后自动为已完成史诗补种带真实完成时间戳与严格 `PRIV-06` / 多作用域隔离的结构引用轨迹，并改进快速开始史诗初始化与 `cns new` 阶段自动推断（[召回手册](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#276--2026-12-25`](../../CHANGELOG.md#276--2026-12-25)）。

- **`cns release --status done` 直接赫布引用强化与可选 `cns claim --recall`（`v2.7.5`）：** 完成卡片时直接强化已验证结构引用（无需此前 15 分钟 `cns recall`，排除 `owns_paths` 噪声并保持 `PRIV-06` 隔离与防回音室上限），并支持可选 `cns claim --recall`（`recall.on_claim: true` 或 MCP `cns_claim(recall=True)`）（[召回手册](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#275--2026-12-25`](../../CHANGELOG.md#275--2026-12-25)）。

- **控制台新增交互式赫布记忆图（`v2.7.4`）：** 在 **Graphs → 赫布记忆图** 中直观探索本地 GraphRAG 记忆网络，按 90 天半衰期实时赫布热度（`1.0× 冷态` → `2.0× 髓鞘化`）着色并按有效权重调节线宽，提供**语义 + 热点**、**仅热点路径**与**全量 + 代码重叠**视角、无副作用召回高亮、溯源环及 14 语言 RTL 支持（[控制台导览](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#274--2026-12-25`](../../CHANGELOG.md#274--2026-12-25)）。

- **全局 IDE 配置 `DOC-24` 精准范围体检、供应链提示与 CI 稳定性（`v2.7.3`）：** `cns doctor` 将用户主目录 IDE MCP 检查（`DOC-24`）精准限定为 SwarmCNS 条目与 `cns_mcp_*` 令牌，安装文档补充第三方技能排行榜风险提示，并消除高负载与跨日 CI 抖动（[`CHANGELOG.md#273--2026-12-22`](../../CHANGELOG.md#273--2026-12-22)）。

- **自动哨兵清理、记忆搜索、看板保护与 Next Batch 交互（`v2.7.2`）：** 自动清理已完成哨兵、`<10ms` 响应、更名**记忆**并全界面提供“打开卡片/规范/决策”、5 分组可展开 **Next Batch** 队列、看板优先级保护以及 14 语言 FinOps 计费说明（[`CHANGELOG.md#272--2026-12-21`](../../CHANGELOG.md#272--2026-12-21)）。

- **安全旧版迁移、双读插件与功能等价性验证（`v2.7.1`）：** 统一 `_cns/`/`_eos/` 目录解析、迁移跳过历史证据目录、旧账本预检（`DOC-20`）与迁移前后等价性校验（[`CHANGELOG.md#271--2026-12-21`](../../CHANGELOG.md#271--2026-12-21)）。

- **覆盖 7 大平台的通用云端与远程智能体（`v2.7.0`）：** 一条命令生成 7 平台适配器（`cns cloud init`），支持最小权限 `cloud_worker` MCP 配置（`14` 工具、共 `88`）、`DOC-24` 密钥体检、无冲突云端 PR 与 `$0` 云端仿真套件（[云工作节点与沙箱手册](../../docs/handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [`CHANGELOG.md#270--2026-12-21`](../../CHANGELOG.md#270--2026-12-21)）。

- **FinOps 订阅计费模式与校验打磨（`v2.6.3`）：** 支持 `api` 与 `subscription`（标注为 `API-equiv est.`）计费视图切换、自引用校验回执排除以及父仓库设置即时刷新（[`CHANGELOG.md#263--2026-12-20`](../../CHANGELOG.md#263--2026-12-20)）。

- **快速热启动缓存、精准 FinOps 与 MCP 指南（`v2.6.2`）：** 新增单遍快照索引、私有 `0o600` 磁盘缓存、二级视图 `ETag`/`304` 缓存、提示缓存分母自动修复、兄弟仓库会话隔离、`--since-days` 筛选、未归因开销明细以及更新后的 [`docs/AGENT_PERMISSIONS.md`](../../docs/AGENT_PERMISSIONS.md) 工具数量（[`CHANGELOG.md#262--2026-12-20`](../../CHANGELOG.md#262--2026-12-20)）。
- **Doctor 安全检查与设置缓存（`v2.6.1`）：** 新增只读 `cns doctor` 检查以在推送或发布前警告未合并的本地 Git 分支（`DOC-22`）及 IDE MCP 配置中未展开的 `~/` 路径（`DOC-23`），为仪表盘设置新增按查看者隔离的状态键控缓存，并刷新 Sim-Lab 模板与公开入口卫生检查（[`CHANGELOG.md#261--2026-12-20`](../../CHANGELOG.md#261--2026-12-20)）。

- **可插拔存储后端、多隔离域安全与来源新鲜度（`v2.6.0`）：** 默认保留零配置的纯 Git，也可在全流程挂载伴随 Git 仓库、本地 SQLite 数据库或自定义插件——具备隔离可见性、分片搜索、`cns resolve` 新鲜度验证、内置 `$0` 4 隔离域 Sim-Lab、自动 MCP 工作区发现以及 3.5×–8× 热路径加速（[存储基底指南](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md) · [`CHANGELOG.md#260--2026-12-19`](../../CHANGELOG.md#260--2026-12-19)）。

- **隐私、信任与审计加固（`v2.5.2`）：** 全卡片链接的故障关闭隐私校验、真实的 blob 级 Git 钩子、`age` 私钥脱敏以及受信任的 `ssh-keygen` 解析（[`CHANGELOG.md#252--2026-12-18`](../../CHANGELOG.md#252--2026-12-18)）。
- **OpenCode 钩子、提示词缓存分析与后台仪表盘服务（`v2.5.1`）：** 原生 OpenCode 生命周期插件、FinOps 提示词缓存命中率、按需 IDE 成本自动导入以及可选的常驻本地仪表盘服务（[`CHANGELOG.md#251--2026-12-17`](../../CHANGELOG.md#251--2026-12-17)）。
- **按需上游漂移雷达（`v2.5.0`）：** 对破坏性 CLI、协议与 SDK 变更进行低噪声监控，配套分阶段 Draft PR 维护与每周真实 SDK 金丝雀检查（[`CHANGELOG.md#250--2026-12-16`](../../CHANGELOG.md#250--2026-12-16) · [上游漂移雷达手册](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)）。
- **预检一致性门控、轻量上手与框架配方（`v2.4.0`–`v2.4.1`）：** 快速跨项目预检（`cns preflight`）、轻量默认配置、重叠警告、来源新鲜度印章、本地 Devcontainer QA，以及 LangGraph、CrewAI、Google ADK 和 OpenAI Agents SDK 接入配方（[`CHANGELOG.md#240--2026-12-16`](../../CHANGELOG.md#240--2026-12-16)）。
- **蜂群任务链、持久后续事项与自强化 GraphRAG（`v2.3.0`–`v2.3.3`）：** 多流后台任务链（`cns chain`）、零遗漏后续事项追踪（`cns followon`）、统一分诊批次（`cns next`）、草稿与已审工作笔记分离，以及经效用验证的 GraphRAG 召回（[`CHANGELOG.md#230--2026-12-14`](../../CHANGELOG.md#230--2026-12-14)）。
- **环境感知多对话发现、OpenAPI 桥接与 `$0` 自动维护（`v2.2.0`–`v2.2.4`）：** 自动跨对话重叠协商（`cns ambient`）、默认演练的 OpenAPI 工具路由（`cns openapi`）、安全自动清理（`cns housekeep`）以及远程 Git 租约（[`CHANGELOG.md#223--2026-12-14`](../../CHANGELOG.md#223--2026-12-14)）。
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

1. **Antigravity** — 贯穿 SwarmCNS `v0.1` 至 `v2.10.1` 的主要构建者与多智能体超级蜂群编排器，主导了 Git 原生核心 CLI、MCP 服务器、本地仪表盘、可选模块与形式化验证套件。
2. **Claude Code** — 跨 IDE 协同开发、可选 Theory & Reasoning 模块贡献与多会话测试。
3. **Codex** — 跨 IDE 协同测试、CLI 打磨与代码审查。
4. **Grok Build（原 Cursor）** — 跨 IDE 协同测试、工作区集成与界面迭代。

### 贡献、安全与社区

- **贡献代码与报告安全问题：** 欢迎遵循 **[CONTRIBUTING.md](../../CONTRIBUTING.md)** 与 **[CLA.md](../../CLA.md)** 提交 Pull Request；安全问题或私密支持请发送邮件至 **[support@swarmcns.ai](mailto:support@swarmcns.ai)**（[SECURITY.md](../../SECURITY.md)）。
- **支持 SwarmCNS™：** SwarmCNS 与 SwarmCNS Hub 均为免费开放基础设施。欢迎通过 **[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** 或向 **USDT（Ethereum / ERC-20）** 地址 `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90` 捐赠支持开发与托管（[二维码与详情](https://hub.swarmcns.ai/about#support)）。
- **Star、登记与交流：** **[给本仓库点 Star](https://github.com/swarmcns/swarmcns)** · **[在 updates.swarmcns.ai 登记](https://updates.swarmcns.ai)** · **[加入 GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions)**。
