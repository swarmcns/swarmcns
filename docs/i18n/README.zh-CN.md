<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: 372a0792e2cd8ba75daa47a36fb9a7ff40a816caf4099cb46acd82b850b5714f -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — AI 编程智能体的中枢神经系统](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS)：Git 原生的 AI 编程智能体控制平面

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)

**SwarmCNS™ 让 AI 编程智能体不再在对话重置时丢失上下文，也不再互相覆盖代码——从笔记本上的单人开发者，到企业内成千上万个全天候运行的智能体皆可适用。** 你的 AI 工具负责编写代码；SwarmCNS 通过纯 Git 文件提供共享记忆、文件锁、可验证的测试凭证和人工掌控的安全护栏——零云服务器、零数据库，个人与商业用途均可免费使用。

```sh
pip install swarmcns
cns init --repo .
cns ui
```

[快速开始](../../QUICKSTART.md) · [**能力总览**](../../docs/CAPABILITIES.md) · [仪表盘导览](../../docs/DASHBOARD_TOUR.md) · [方案对比](../../docs/COMPARISON_MATRIX.md) · [安全模型](../../SECURITY.md) · [全部 62 篇指南](../../docs/handbooks/README.md)

*语言：🇺🇸 [English](../../README.md) · 🇨🇳 **简体中文** · 🇯🇵 [日本語](./README.ja.md) · 🇰🇷 [한국어](./README.ko.md) · 🇪🇸 [Español](./README.es.md) · 🇧🇷 [Português](./README.pt-BR.md) · 🇩🇪 [Deutsch](./README.de.md) · 🇫🇷 [Français](./README.fr.md)* *（仪表盘 UI 支持 **14 种语言**，含阿拉伯语与希伯来语 RTL · AI 智能体请阅读 [`llms.txt`](../../llms.txt)）*

---

![SwarmCNS 本地实时仪表盘总览](../../docs/images/dashboard-overview.png)
*零 CDN 的本地仪表盘（`cns ui`），用于追踪活跃工作、即时上下文回顾、依赖图谱与负责人审批——详见[仪表盘导览](../../docs/DASHBOARD_TOUR.md)。*

---

## 为什么团队与企业选择 SwarmCNS

无需更换 AI 供应商，无需搭建 SaaS 数据库，也无需将工程组织绑定在单一平台上。一名开发者 60 秒即可上手，并使用同一套纯 Git 文件平滑扩展为企业级控制平面。

| 运行模式 | 部署方式 | 适用人群 | 工作方式 |
| :--- | :--- | :--- | :--- |
| **1. 单机本地** | 1 台笔记本、1 个 IDE | 个人开发者 | 将决策、活跃任务与即时回顾保存在 Git 中，对话重置也不丢失项目上下文（[快速开始](../../QUICKSTART.md)）。 |
| **2. 单机多 IDE** | 1 个仓库并行多个 IDE 与对话 | 资深开发者与技术负责人 | 在 Claude Code、Codex、Cursor 与 Antigravity 之间共享记忆和原子文件锁，杜绝并行会话冲突（[本地 Metaswarm](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md)）。 |
| **3. 多设备与分布式团队** | 多成员与多设备通过 Git 协作 | 研发小组与开源团队 | 通过隐藏 Git 引用同步共享状态，零中心服务器，支持 Fork 安全的只读回退与可验证 PR 检查（[多用户管理](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)）。 |
| **4. 远程 24/7 与企业云** | CI、Kubernetes 与自定义目标 | 合规敏感组织与平台团队 | 通过可插拔的 DeployTarget SPI 在单命名空间 Kubernetes 或任意内网云中持续运行智能体（[DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [Kubernetes 指南](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)）。 |

- **从 1 到 10,000+ 智能体平滑扩展，零复杂度税：** 默认使用纯 Git Markdown；仅在集群规模增长时按需启用索引池、合并列车与多节点联邦镜像。
- **零供应商锁定：** 通过 8 套最小权限配置下的 97 个 MCP 工具、原生 ACP 与回环 A2A 接入，附带 19 项按需 IDE 技能与 Plugin SPI 1.5。
- **经过形式化验证的安全性，而非寄望提示词：** 核心锁定、隐私与故障切换规则由 **132 个 Lean 4 证明模块**（`1,131` 条公开定理 / 共 `1,335` 条，`0 sorry`）、**30 个 TLA+ 模型**（`65` 套配置）以及 **`<= 5s` 全局急停开关**保驾护航（[验证报告](../../docs/VERIFICATION.md)）。
- **完全人工掌控，企业内部免费使用：** 采用 Fair Source 许可（`FSL-1.1-Apache-2.0`，2 年后自动转为 `Apache-2.0`；边缘插件与 CI Actions 为 `Apache-2.0`），默认零外发云端调用，并保留人工审批关口（[许可说明](../../docs/LICENSING.md)）。

*兼容工具：Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Goose · Amp · VS Code / Copilot · Hermes · LangGraph · CrewAI · Google ADK · PydanticAI · 以及任何支持 MCP、ACP 或 A2A 的客户端。*

---

## 快速开始（60 秒）

环境要求：**Git** 与 **Python 3.10+**（`PyYAML`）。一次安装，初始化轻量的 Thin Repo（仅四个声明式文件，零内嵌 Python 脚本），然后打开本地回环仪表盘：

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

连接完成后，只需对任意 AI 智能体说 *"card this in your CNS"*，或运行 `/recap` 在 15 秒内重载上下文——也可以直接粘贴[上手提示词](../../instructions/GET_STARTED_PROMPT.md)（或先用[演练提示词](../../instructions/DRY_RUN_PROMPT.md)在副本上测试）。如需离线内置安装、IDE 插件及安全升级方案，请参阅[安装指南](../../docs/INSTALLATION.md)。

<details>
<summary><b>60 秒临时体验（零风险——用完即删，不留痕迹）</b></summary>

在临时目录中体验记录、即时 `/recap` 以及风险标注的决策简报（[完整智能体提示词](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)），或运行 `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766` 探索内置的合成 **Demo Project**。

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

## 实时仪表盘与视觉导览

零 CDN、支持 14 种语言的本地仪表盘严格绑定回环地址（`127.0.0.1`），除非传入 `--writable`，否则默认以只读模式运行。前往[仪表盘导览](../../docs/DASHBOARD_TOUR.md)探索看板、消息板与集群、负责人待办、FinOps、编排视图及浅色模式。

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-recap-drawer.png" alt="即时人工回顾抽屉">
      <br><b>即时人工回顾抽屉</b> — 在 15 秒内重载完整上下文，涵盖目标、关键决策、待决问题与下一步行动。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-dag.png" alt="依赖图谱与关键路径">
      <br><b>依赖图谱与关键路径</b> — 支持缩放的工作流图，内置当前焦点聚合、关键路径高亮与实时缩略图。
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge-graph.png" alt="多尺度知识图谱">
      <br><b>知识图谱（宏观 / 中观 / 微观）</b> — 多尺度缩放视图，串联规范、决策、任务卡与验证凭证。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="记忆图谱与本地召回">
      <br><b>记忆图谱与本地召回</b> — 实时展示相互关联的项目知识、关系筛选器与运维洞察。
    </td>
  </tr>
</table>

<details>
<summary><b>更多视图：任务透镜、初始化向导、扩展规划器与 A2A 桥接</b></summary>

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="任务透镜与证明前沿">
      <br><b>任务透镜与证明前沿</b> — 追踪 Lean 4 证明树、实验爬坡与验证标记。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="仓库用途初始化向导">
      <br><b>仓库用途初始化向导</b> — 一键定制编程、Lean 4、研究与运维模块。
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="扩展与超大规模节点规划器">
      <br><b>扩展与节点规划器</b> — 规划 Tier 0/1/2 拓扑结构，并优雅地排空与合并分片任务。
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="A2A 桥接与多实验室模型">
      <br><b>A2A 桥接与多实验室模型</b> — 本地回环智能体桥接与带作用域护栏的跨实验室模型预设。
    </td>
  </tr>
</table>

</details>

---

## 哪些常见问题从此不再发生

- **对话重置不再清空进度：** 决策、活跃任务与本地图谱召回均保存在 Git 中，每个新会话都能在数秒内重载完整上下文，不必从头再来。
- **并行编辑不再互相覆盖：** 原子任务锁、显式文件所有权声明与关联 Git 工作树，彻底避免并行 IDE 与智能体覆写彼此的改动。
- **“假完工”不再蒙混过关：** 已完成工作必须附带绑定至所属文件的 SHA-256 测试凭证，并可选配盲审与跨模型复核（[PR 证明手册](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md)）。
- **失控循环不再烧光预算：** 停滞看门狗、重试熔断器、硬性美元上限与 `<= 5s` 全局急停开关会在浪费扩散前及时止损。
- **彻底告别供应商锁定：** 纯 Git 文件、开放 SPI 以及按需启用的[工作流、团队、角色与评审委员会](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md)可在所有 AI 供应商与 IDE 之间自由迁移。

---

## 规模扩展、形式化安全与 SwarmCNS Hub

SwarmCNS 默认坚持纯 Git Markdown，让小型仓库无需承担任何额外开销；仅在智能体规模增长时按需解锁索引存储与多节点联邦（[超大规模集群手册](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)）。

| 层级 | 模式 | 集群规模 | 架构 |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *（默认）* | `1–20` 智能体 | 纯 Markdown、零 SQLite 依赖、零后台守护进程、原子文件锁与保留优先级的消息板。 |
| **Tier 1** | `git_indexed` *（可选）* | `20–1,000` 智能体 | 分片任务卡、池化 WAL 数据库、高速前缀树租约、共享黑板召回与推测式合并列车。 |
| **Tier 2** | `federated_refs` *（多节点）* | `1,000–10,000+` 智能体 | 多节点裸 Git 镜像、可插拔租约/消息板/同步 SPI、分层合并列车与集群热力图。 |

核心安全性与路由不变量已由 **132 个 Lean 4 证明模块**（`1,131` 条公开定理 / 共 `1,335` 条，`0 sorry`，直接从 Python 实时导出）、**30 个 TLA+ 并发模型**（`65` 套配置）、**35 个 `$0` Sim-Lab 仿真场景**、**3,947 个 UI 词条 × 14 种语言**、**62 篇运维手册**及 **129 篇常见问题**提供验证（[验证与证明](../../docs/VERIFICATION.md)）。*注：自动化 CI 在每次变更时均强制检查 Python 到 Lean 的一致性、静态安全棘轮与仿真测试；完整的 `lake` Lean 编译需要本地安装 Lean 4 工具链。*

前往 **[SwarmCNS Hub](https://hub.swarmcns.ai)** 参与公开协作集群与基于 OIDC/Sigstore 验证的 Swarm Duels（[Hub 手册](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)）。在**[能力总览](../../docs/CAPABILITIES.md)**中浏览全部模块、部署目标与 62 篇指南。

---

## 核心 CLI（6 条日常命令）

| 命令 | 用途 |
| :--- | :--- |
| `cns join` | 经同意后零差异加入已克隆仓库，并自动同步隐藏 Git 引用 |
| `cns ready --epic specs/EPIC_001_APP` | 列出所有前置依赖已满足的待办任务卡 |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | 原子锁定任务卡并声明所负责的文件路径 |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | 运行真实测试并记录 SHA-256 验证凭证 |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | 释放锁并将任务标记为已完成 |
| `cns recap` | 在 15 秒内输出精炼的 5 段式人工上下文回顾 |

如需查看全部子命令、Metaswarm 消息板操作、沙箱检查与 MCP 服务参数，请参阅 [CLI 参考](../../docs/CLI_REFERENCE.md)。

---

## `v2.20.0` 更新亮点

- **可移植 Kubernetes 与可插拔 `DeployTarget` SPI（`v2.20.0`）：** 通过 Helm/OCI 与故障闭锁安全门禁部署单命名空间 `cns-mcp` 及配套服务，或借助零依赖 `DeployTarget` SPI 接入任意云端或本地环境（[DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)）。
- **人类可读 `/recap`、防盲目决策简报与仪表盘 UX v2：** 借助 5 段式 `/recap` 在 15 秒内重载完整上下文，提供 8 项影响半径风险标记、`<50ms` 跨会话搜索（`cns find-session`）、常驻焦点栏、`<200ms` SWR 总览、项目组合自动发现以及 12 张全新仪表盘截图（[仪表盘导览](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)）。
- **校准决策 SPI v1.5、多 IDE 安全与 550 万文件超大规模性能：** 领域中立的封闭式 `DecisionsEngine`、加固的多 IDE 自信任与自动诊断、裁剪后的 SQLite/FTS5 文件树索引（`tools/list` `<300ms`）以及全新[功能目录](../../docs/CAPABILITIES.md)（[`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)）。

查看完整更新历史请访问 [CHANGELOG.md](../../CHANGELOG.md)，或订阅 [updates.swarmcns.ai](https://updates.swarmcns.ai)。

---

## Fair Source 许可、构建历程与社区

### 企业与 Fair Source 许可

- **个人、学术、研究与企业内部使用免费：** 核心组件采用 **`FSL-1.1-Apache-2.0`** 许可（`Copyright (c) 2026 Nova Spivack`），2 年后自动转换为 **`Apache-2.0`**（[LICENSE](../../LICENSE) · [许可指南](../../docs/LICENSING.md)）。
- **`Apache-2.0` 边缘组件：** CI Actions、IDE 插件、技能与工作流模板均采用宽松的 **`Apache-2.0`** 许可。`<= v1.10.x` 的历史版本继续沿用 `AGPL-3.0-only`。
- **平台支持与商业咨询：** 原生支持 macOS 与 Linux（Windows 支持 CLI 与任务计划程序服务）。如需商业 OEM/托管授权或提交私密安全漏洞报告，请联系 **[support@swarmcns.ai](mailto:support@swarmcns.ai)**（[SECURITY.md](../../SECURITY.md)）。

### SwarmCNS 的构建历程与多智能体来源

SwarmCNS 由 **Nova Spivack** 创建并维护，诞生于协同管理约 1,500 万行智能体代码的实践之中——如今它也用多 IDE Metaswarm 管理自身代码库的演进：

1. **Antigravity** — 跨越 `v0.1` 至 `v2.20.0` 的核心构建者与多智能体 Metaswarm 编排器。
2. **Claude Code** — 跨 IDE 协同开发、可选 Theory 模块贡献与多会话测试。
3. **Codex** — 跨 IDE 协作测试、CLI 打磨与代码评审。
4. **Grok Build (formerly Cursor)** — 跨 IDE 协作测试、工作区集成与 UI 迭代。

### 社区与赞助

[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)

- **加入与关注：** [GitHub Star](https://github.com/swarmcns/swarmcns) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions) · [公告 Atom](https://updates.swarmcns.ai/feed.atom) · [发布 Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [参与贡献](../../CONTRIBUTING.md) · [CLA](../../CLA.md)
- **自愿支持项目：** [GitHub Sponsors](https://github.com/sponsors/swarmcns) · 可选 USDT (ERC-20) 打赏：`0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90`（[详情](https://hub.swarmcns.ai/about#support)）

*AI 编程智能体：请阅读 [`llms.txt`](../../llms.txt) 获取完整的单次平台地图。*
