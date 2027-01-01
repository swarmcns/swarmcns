<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: 372a0792e2cd8ba75daa47a36fb9a7ff40a816caf4099cb46acd82b850b5714f -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — AI 코딩 에이전트를 위한 중추신경계](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): AI 코딩 에이전트를 위한 Git 네이티브 제어 평면

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)

**SwarmCNS™는 AI 코딩 에이전트가 채팅 초기화로 컨텍스트를 잃거나 서로의 작업을 덮어쓰는 일을 막아 줍니다. 노트북 한 대의 개인 개발자부터 기업 내 수천 개의 상시 가동 에이전트까지 모두 지원합니다.** 코딩은 AI 도구가 맡고, SwarmCNS는 공유 메모리, 파일 잠금, 검증된 테스트 증거, 사람이 통제하는 가드레일을 일반 Git 파일로 조율합니다. 클라우드 서버도, 데이터베이스도 필요 없으며 개인·상업적 용도 모두 무료입니다.

```sh
pip install swarmcns
cns init --repo .
cns ui
```

[빠른 시작](../../QUICKSTART.md) · [**기능 디렉터리**](../../docs/CAPABILITIES.md) · [대시보드 투어](../../docs/DASHBOARD_TOUR.md) · [비교표](../../docs/COMPARISON_MATRIX.md) · [보안 모델](../../SECURITY.md) · [전체 62개 가이드](../../docs/handbooks/README.md)

*언어: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](./README.zh-CN.md) · 🇯🇵 [日本語](./README.ja.md) · 🇰🇷 **한국어** · 🇪🇸 [Español](./README.es.md) · 🇧🇷 [Português](./README.pt-BR.md) · 🇩🇪 [Deutsch](./README.de.md) · 🇫🇷 [Français](./README.fr.md)* *(대시보드 UI는 아랍어·히브리어 RTL을 포함한 **14개 언어** 지원 · AI 에이전트는 [`llms.txt`](../../llms.txt)를 읽으세요)*

---

![SwarmCNS 로컬 실시간 대시보드 개요](../../docs/images/dashboard-overview.png)
*진행 중인 작업, 즉시 컨텍스트 요약, 의존성 맵, 소유자 승인을 추적하는 제로 CDN 로컬 대시보드(`cns ui`) — 자세한 내용은 [대시보드 투어](../../docs/DASHBOARD_TOUR.md)에서 확인하세요.*

---

## 팀과 기업이 SwarmCNS를 도입하는 이유

AI 벤더를 바꾸거나, SaaS 데이터베이스를 띄우거나, 엔지니어링 조직을 단일 플랫폼에 묶을 필요가 없습니다. 개발자 1명이 60초 만에 시작하고, 똑같은 일반 Git 파일로 전사 규모 제어 평면까지 확장할 수 있습니다.

| 운영 모드 | 구성 | 대상 | 작동 방식 |
| :--- | :--- | :--- | :--- |
| **1. 단독 로컬** | 노트북 1대, IDE 1개 | 개인 개발자 | 결정 사항, 진행 중 작업, 즉시 요약을 Git에 보관해 채팅이 초기화되어도 프로젝트 맥락을 잃지 않습니다([빠른 시작](../../QUICKSTART.md)). |
| **2. 단일 기기 다중 IDE** | 저장소 1개에 병렬 IDE·채팅 실행 | 파워 개발자·테크 리드 | Claude Code, Codex, Cursor, Antigravity 간 메모리와 원자적 파일 잠금을 공유해 병렬 세션 충돌을 방지합니다([로컬 Metaswarm](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md)). |
| **3. 다중 기기·분산 팀** | Git을 통한 팀원 협업 | 엔지니어링 스쿼드·OSS 팀 | 중앙 서버 없이 숨겨진 Git ref로 공유 상태를 동기화하며, Fork 안전한 읽기 전용 폴백과 검증된 PR 검사를 제공합니다([멀티유저 관리](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)). |
| **4. 원격 24/7·엔터프라이즈 클라우드** | CI, Kubernetes 및 커스텀 타깃 | 규제 준수 조직·플랫폼 팀 | 플러그형 DeployTarget SPI를 통해 단일 네임스페이스 Kubernetes 또는 내부 클라우드에서 상시 가동 에이전트를 실행합니다([DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [Kubernetes 가이드](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)). |

- **복잡성 부담 없이 1~10,000+ 에이전트로 확장:** 기본값은 일반 Git Markdown입니다. 규모가 커질 때만 인덱싱 풀, 머지 트레인, 연합형 멀티포드 미러를 선택적으로 켭니다.
- **벤더 종속 제로:** 8개의 최소 권한 프로필로 구성된 97개 MCP 도구, 네이티브 ACP, 루프백 A2A로 연결되며 19개 온디맨드 IDE 스킬과 Plugin SPI 1.5를 지원합니다.
- **프롬프트 기대가 아닌 형식 검증된 안전성:** 핵심 잠금, 프라이버시, 페일오버 규칙은 **132개 Lean 4 증명 모듈**(공개 `1,131` / 전체 `1,335` 정리, `0 sorry`), **30개 TLA+ 모델**(`65` 구성), **`<= 5s` 전역 킬 스위치**로 뒷받침됩니다([검증 보고서](../../docs/VERIFICATION.md)).
- **완전한 인간 통제와 기업 내부 무료 사용:** Fair Source(`FSL-1.1-Apache-2.0`, 2년 후 `Apache-2.0` 자동 전환; 엣지 플러그인과 CI Actions는 `Apache-2.0`)이며, 기본값으로 외부 클라우드 호출이 전혀 없고 승인 게이트는 사람이 소유합니다([라이선스](../../docs/LICENSING.md)).

*지원 도구: Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Goose · Amp · VS Code / Copilot · Hermes · LangGraph · CrewAI · Google ADK · PydanticAI · 기타 모든 MCP, ACP, A2A 클라이언트.*

---

## 빠른 시작 (60초)

**Git**과 **Python 3.10+**(`PyYAML`)만 있으면 됩니다. 한 번 설치하고, 가벼운 Thin Repo(선언적 파일 4개, 내장 Python 없음)를 초기화한 뒤 로컬 루프백 대시보드를 엽니다:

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

연결한 뒤에는 아무 AI 에이전트에 *"card this in your CNS"*라고 말하거나 `/recap`을 실행해 15초 안에 컨텍스트를 다시 불러오세요. [시작하기 프롬프트](../../instructions/GET_STARTED_PROMPT.md)를 그대로 붙여넣거나 [드라이 런 프롬프트](../../instructions/DRY_RUN_PROMPT.md)로 사본에서 테스트할 수도 있습니다. 에어갭 벤더 설치, IDE 플러그인, 안전한 업그레이드는 [설치 가이드](../../docs/INSTALLATION.md)를 참조하세요.

<details>
<summary><b>60초 일회용 체험 (위험 제로 — 흔적 없이 삭제 가능)</b></summary>

임시 폴더 안에서 기록, 즉시 `/recap`, 위험 표시가 포함된 의사결정 요약을 체험하거나([전체 에이전트 프롬프트](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)), `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766`으로 내장된 합성 **Demo Project**를 둘러볼 수 있습니다.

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

## 라이브 대시보드와 시각 투어

제로 CDN, 14개 언어 지원 로컬 대시보드는 루프백(`127.0.0.1`)에만 엄격히 바인딩되며 `--writable`을 넘기지 않는 한 읽기 전용으로 동작합니다. Kanban, Board & Swarms, 소유자 주의 항목, FinOps, 오케스트레이션, 라이트 모드는 [대시보드 투어](../../docs/DASHBOARD_TOUR.md)에서 확인하세요.

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-recap-drawer.png" alt="즉시 휴먼 요약 드로어">
      <br><b>즉시 휴먼 요약 드로어</b> — 목표, 핵심 결정, 미해결 질문, 다음 행동을 포함한 전체 맥락을 15초 안에 불러옵니다.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-dag.png" alt="의존성 맵과 크리티컬 패스">
      <br><b>의존성 맵 &amp; 크리티컬 패스</b> — 활성 에픽 포커스, 크리티컬 패스 강조, 실시간 미니맵을 갖춘 확대/축소 가능 작업 그래프입니다.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge-graph.png" alt="다중 스케일 지식 그래프">
      <br><b>지식 그래프 (거시 / 중시 / 미시)</b> — 사양, 결정, 카드, 검증 증거를 다중 스케일로 연결합니다.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="메모리 그래프와 로컬 리콜">
      <br><b>메모리 그래프 &amp; 로컬 리콜</b> — 연결된 프로젝트 지식, 관계 필터, 운영 인사이트를 실시간으로 보여 줍니다.
    </td>
  </tr>
</table>

<details>
<summary><b>추가 화면: 미션 렌즈, 설정 마법사, 스케일링 플래너, A2A 브리지</b></summary>

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="미션 렌즈와 증명 프런티어">
      <br><b>미션 렌즈 &amp; 증명 프런티어</b> — Lean 4 증명 트리, 실험 추이, 검증 표시를 추적합니다.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="저장소 목적 설정 마법사">
      <br><b>저장소 목적 설정 마법사</b> — 코딩, Lean 4, 연구, 운영 모듈을 한 번의 클릭으로 맞춥니다.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="스케일링 및 하이퍼스케일 포드 플래너">
      <br><b>스케일링 &amp; 포드 플래너</b> — Tier 0/1/2 토폴로지 규모를 산정하고 안전한 드레인·병합 제어로 에픽을 분할합니다.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="A2A 브리지 및 멀티랩 모델">
      <br><b>A2A 브리지 &amp; 멀티랩 모델</b> — 범위 가드레일이 적용된 루프백 에이전트 브리지와 멀티랩 모델 프리셋을 제공합니다.
    </td>
  </tr>
</table>

</details>

---

## 더 이상 깨지지 않는 것들

- **컨텍스트 초기화로 진행 상황이 사라지지 않음:** 결정, 활성 작업, 로컬 그래프 리콜이 Git에 저장되어 새 세션마다 처음부터 다시 설명하지 않고 몇 초 만에 전체 맥락을 복구합니다.
- **병렬 편집이 충돌하지 않음:** 원자적 카드 잠금, 선언된 파일 소유권, 연결된 Git worktree가 동시 실행되는 IDE와 에이전트의 덮어쓰기를 막습니다.
- **허위 완료 주장이 리뷰를 통과하지 못함:** 완료된 작업에는 소유 파일에 연결된 SHA-256 테스트 영수증이 첨부되며, 선택적 블라인드·크로스 모델 검증을 지원합니다([PR 증명 핸드북](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md)).
- **폭주 루프가 예산을 태우지 못함:** 정지 워치독, 재시도 차단기, 엄격한 USD 상한, `<= 5s` 전역 킬 스위치가 낭비가 퍼지기 전에 즉시 멈춥니다.
- **벤더 종속이 사라짐:** 일반 Git 파일, 개방형 SPI, 선택형 [워크플로, 팀, 페르소나, 리뷰 패널](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md)은 모든 AI 공급자와 IDE 간에 이식됩니다.

---

## 확장성, 형식 안전성, SwarmCNS Hub

SwarmCNS는 기본적으로 일반 Git Markdown을 유지해 작은 저장소가 추가 오버헤드를 부담하지 않도록 하며, 에이전트 규모가 커질 때만 인덱싱 스토리지와 멀티포드 연합을 활성화합니다([하이퍼스케일 스웜 핸드북](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)).

| 티어 | 모드 | 플리트 규모 | 아키텍처 |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *(기본값)* | `1–20` 에이전트 | 일반 Markdown, SQLite 임포트 없음, 데몬 없음, 원자적 잠금, 우선순위 보존 보드. |
| **Tier 1** | `git_indexed` *(선택)* | `20–1,000` 에이전트 | 샤딩된 카드, 풀링된 WAL 데이터베이스, 고속 트라이 리스, 공유 블랙보드 리콜, 추측성 머지 트레인. |
| **Tier 2** | `federated_refs` *(멀티포드)* | `1,000–10,000+` 에이전트 | 멀티포드 베어 Git 미러, 플러그형 리스/보드/동기화 SPI, 계층형 머지 트레인, 플리트 히트맵. |

핵심 안전성 및 라우팅 불변 조건은 **132개 Lean 4 증명 모듈**(공개 `1,131` / 전체 `1,335` 정리, `0 sorry`, Python에서 실시간 내보내기), **30개 TLA+ 동시성 모델**(`65` 구성), **35개 `$0` Sim-Lab 시나리오**, **3,947 UI 키 × 14개 로케일**, **62개 운영 핸드북**, **129개 FAQ**로 검증됩니다([검증 및 증명](../../docs/VERIFICATION.md)). *참고: 자동화 CI는 변경 시마다 Python-Lean 일치성, 정적 안전성 래칫, 시뮬레이션 테스트를 강제합니다. 전체 `lake` Lean 컴파일에는 Lean 4 툴체인이 필요합니다.*

**[SwarmCNS Hub](https://hub.swarmcns.ai)**에서 공개 협업 스웜과 OIDC/Sigstore 검증 Swarm Duels에 참여하세요([Hub 핸드북](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)). 모든 모듈, 배포 타깃, 62개 가이드는 **[기능 디렉터리](../../docs/CAPABILITIES.md)**에서 찾아볼 수 있습니다.

---

## 핵심 CLI (매일 쓰는 6개 명령)

| 명령 | 용도 |
| :--- | :--- |
| `cns join` | 복제된 저장소에 동의 기반, 제로 diff로 참여하고 숨겨진 Git ref 동기화 자동 설정 |
| `cns ready --epic specs/EPIC_001_APP` | 의존성이 모두 충족된 작업 카드 목록 조회 |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | 카드를 원자적으로 잠그고 소유 파일 경로 선언 |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | 실제 테스트 결과로 SHA-256 검증 영수증 기록 |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | 잠금을 해제하고 작업을 완료 처리 |
| `cns recap` | 간결한 5섹션 휴먼 컨텍스트 요약을 15초 안에 출력 |

모든 하위 명령, Metaswarm 보드 작업, 샌드박스 검사, MCP 서버 플래그는 [CLI 레퍼런스](../../docs/CLI_REFERENCE.md)를 확인하세요.

---

## `v2.20.0`의 새로운 기능

- **이식형 Kubernetes 및 플러그형 `DeployTarget` SPI (`v2.20.0`):** 장애 시 차단(fail-closed) 보안 게이트가 적용된 Helm/OCI로 단일 네임스페이스 `cns-mcp` 및 보조 서비스를 배포하거나, 의존성 제로 `DeployTarget` SPI로 모든 클라우드·온프레미스 환경을 연결하세요([DeployTarget SPI](../../docs/DEPLOY_TARGET_SPI.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).
- **사람 중심 `/recap`, 무모한 승인 방지 의사결정 브리프 및 대시보드 UX v2:** 5개 섹션 `/recap`으로 15초 이내에 전체 컨텍스트를 복원하고, 8개 영향 반경 리스크 플래그, `<50ms` 교차 세션 검색(`cns find-session`), 고정 포커스 바, `<200ms` SWR 개요, 포트폴리오 자동 탐색 및 12장의 최신 대시보드 스크린샷을 제공합니다([대시보드 투어](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).
- **보정된 Decisions SPI v1.5, 멀티 IDE 안전성 및 550만 파일 초거대 성능:** 도메인 중립 폐쇄형 `DecisionsEngine`, 강화된 멀티 IDE 자기 신뢰 및 자동 진단, 가지치기된 SQLite/FTS5 트리 인덱스(`<300ms` `tools/list`), 그리고 새로운 [기능 디렉터리](../../docs/CAPABILITIES.md)를 제공합니다([`CHANGELOG.md#2200--2027-01-01`](../../CHANGELOG.md#2200--2027-01-01)).

전체 릴리스 내역은 [CHANGELOG.md](../../CHANGELOG.md)에서 읽거나 [updates.swarmcns.ai](https://updates.swarmcns.ai)에서 구독할 수 있습니다.

---

## Fair Source 라이선스, 개발 배경 및 커뮤니티

### 엔터프라이즈 & Fair Source 라이선스

- **개인, 학술, 연구, 기업 내부 사용 무료:** 코어는 **`FSL-1.1-Apache-2.0`**(`Copyright (c) 2026 Nova Spivack`)으로 배포되며 2년 후 자동으로 **`Apache-2.0`**으로 전환됩니다([LICENSE](../../LICENSE) · [라이선스 가이드](../../docs/LICENSING.md)).
- **`Apache-2.0` 엣지 구성 요소:** CI Actions, IDE 플러그인, 스킬, 워크플로 템플릿은 허용적인 **`Apache-2.0`**으로 제공됩니다. `<= v1.10.x` 과거 릴리스는 `AGPL-3.0-only`로 유지됩니다.
- **플랫폼 지원 및 상업 문의:** macOS 및 Linux 네이티브 지원(Windows는 CLI 및 작업 스케줄러 서비스 지원). 상업 OEM/호스팅 라이선스 또는 비공개 보안 제보는 **[support@swarmcns.ai](mailto:support@swarmcns.ai)**로 연락하세요([SECURITY.md](../../SECURITY.md)).

### SwarmCNS 개발 배경 및 멀티 에이전트 출처

**Nova Spivack**이 만들고 유지 관리하는 SwarmCNS는 약 1,500만 줄의 에이전트 코드를 조율하는 과정에서 탄생했으며, 지금은 자체 코드베이스도 다중 IDE Metaswarm으로 운영합니다:

1. **Antigravity** — `v0.1`부터 `v2.20.0`까지의 주 빌더이자 멀티 에이전트 Metaswarm 오케스트레이터.
2. **Claude Code** — 크로스 IDE 공동 개발, 선택형 Theory 모듈 기여, 다중 세션 테스트.
3. **Codex** — 크로스 IDE 협업 테스트, CLI 개선, 코드 리뷰.
4. **Grok Build (formerly Cursor)** — 크로스 IDE 협업 테스트, 워크스페이스 통합, UI 개선.

### 커뮤니티 및 스폰서

[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)

- **참여 및 팔로우:** [GitHub 스타](https://github.com/swarmcns/swarmcns) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [GitHub Discussions](https://github.com/swarmcns/swarmcns/discussions) · [공지 Atom](https://updates.swarmcns.ai/feed.atom) · [릴리스 Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [기여하기](../../CONTRIBUTING.md) · [CLA](../../CLA.md)
- **선택형 프로젝트 후원:** [GitHub Sponsors](https://github.com/sponsors/swarmcns) · 선택형 USDT (ERC-20) 팁: `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90`([상세 정보](https://hub.swarmcns.ai/about#support))

*AI 코딩 에이전트: 전체 단일 샷 플랫폼 맵은 [`llms.txt`](../../llms.txt)를 읽으세요.*
