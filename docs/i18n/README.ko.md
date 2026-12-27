<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: f0197988d4a335bf241c06219f27a822a63c9e181df1af3d3fb3dabb922885ae -->
<!-- mcp-name: ai.swarmcns/swarmcns -->
![SwarmCNS (CNS) — AI 코딩 에이전트를 위한 중앙 신경계](../../docs/images/swarmcns-cover.png)

# SwarmCNS™ (CNS): Fair Source, Git 네이티브 AI 에이전트 중앙 신경계

[![CI](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml/badge.svg)](https://github.com/swarmcns/swarmcns/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/swarmcns/swarmcns)](https://github.com/swarmcns/swarmcns/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/swarmcns)](https://pypi.org/project/swarmcns/)
[![License: Fair Source (FSL-1.1-Apache-2.0)](https://img.shields.io/badge/License-FSL--1.1--Apache--2.0-blue.svg)](../../LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg)](../../requirements.txt)
[![GitHub stars](https://img.shields.io/github/stars/swarmcns/swarmcns?style=flat)](https://github.com/swarmcns/swarmcns/stargazers)
[![Verified by SwarmCNS](https://github.com/swarmcns/swarmcns/actions/workflows/cns-pr-proof.yml/badge.svg)](https://github.com/swarmcns/swarmcns)
[![Follow @swarmcns on X](https://img.shields.io/badge/X-@swarmcns-000000?logo=x&logoColor=white)](https://x.com/swarmcns)
[![Follow @novaspivack on X](https://img.shields.io/badge/X-@novaspivack-000000?logo=x&logoColor=white)](https://x.com/novaspivack)

어느 AI 에이전트에서든 *"card this in your CNS"*라고 말해 보세요 — **SwarmCNS™ (`CNS`)**(`pip install swarmcns`, CLI: `cns` / `swarmcns`)는 이미 비용을 지불해 사용 중인 AI 에이전트와 코딩 도구를 채팅, IDE, 기기, 팀 너머로 순수 Git 파일 안에서 연결합니다. 소프트웨어 엔지니어링, 과학 연구, 비즈니스 운영, CRM, 지식 관리 전반에 활용할 수 있습니다. 모델과 IDE가 **두뇌**라면, SwarmCNS는 이를 잇는 **중앙 신경계**로서 클라우드 서버, 데이터베이스, 필수 API 키 없이도 공유 **기억**, 실시간 **조율**, `$0` **안전 가드레일**, 선택형 **Autopilot 오케스트레이션**을 제공합니다.

[빠른 시작](QUICKSTART.ko.md) · [설치 및 플러그인](../../docs/INSTALLATION.md) · [CLI 레퍼런스](../../docs/CLI_REFERENCE.md) · [대시보드 투어](../../docs/DASHBOARD_TOUR.md) · [플랫폼 아키텍처 맵](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [비교 매트릭스](../../docs/COMPARISON_MATRIX.md) · [핸드북 (52개 가이드)](../../docs/handbooks/README.md) · [FAQ (116 문답)](../../docs/FAQ.md) · [보안 모델](../../SECURITY.md) · [검증 기록](../../docs/VERIFICATION.md)

**X 팔로우:** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Star·등록·구독:** **[GitHub Star](https://github.com/swarmcns/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)** ([공지 Atom](https://updates.swarmcns.ai/feed.atom) · [릴리스 Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions))

*언어: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](README.zh-CN.md) · 🇯🇵 [日本語](README.ja.md) · 🇰🇷 **한국어** · 🇪🇸 [Español](README.es.md) · 🇧🇷 [Português](README.pt-BR.md) · 🇩🇪 [Deutsch](README.de.md) · 🇫🇷 [Français](README.fr.md)* *(대시보드 UI는 아랍어·히브리어 RTL 포함 **14개 언어** 지원)*

*AI 코딩 에이전트용: 전체 1회 스캔 맵은 [`llms.txt`](../../llms.txt)를 읽으세요.*

---

## 라이브 대시보드 및 비주얼 투어

제로 CDN 로컬 대시보드를 실행하세요(`cns ui`, 또는 내장 **데모 프로젝트**는 `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766`):

![SwarmCNS 라이브 대시보드 개요](../../docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-kanban.png" alt="칸반 및 카드 액션">
      <br><b>칸반 및 카드 액션</b> — 드래그 우선순위 큐, 파일 범위 잠금, 실시간 카드 작업.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-board.png" alt="크로스 IDE 메타스웜 보드 및 프레즌스">
      <br><b>크로스 IDE 메타스웜 보드 및 프레즌스</b> — 실시간 멀티 IDE 세션, 예약 잠금, 스레드형 핸드오프.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-autopilot.png" alt="선택형 Autopilot 및 킬 스위치">
      <br><b>선택형 Autopilot 및 킬 스위치</b> — 경계가 정해진 자율 웨이브, 예산 구간, <code>&lt;= 5s</code> 전역 중지.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="지식 그래프 및 GraphRAG 리콜">
      <br><b>지식 그래프 및 GraphRAG 리콜</b> — 의사결정·문서·코드를 연결하는 대화형 그래프.
    </td>
  </tr>
</table>

20장 이상의 스크린샷과 멀티 윈도우 워크스루는 **[대시보드 투어(`docs/DASHBOARD_TOUR.md`)](../../docs/DASHBOARD_TOUR.md)**에서 확인하세요.

---

## SwarmCNS가 필요한 이유

Claude Code, Codex, Antigravity, Cursor 내부의 기본 에이전트 스웜은 일회성이며 단일 채팅창 안에 갇혀 있습니다. 생물의 **중앙 신경계**처럼 SwarmCNS는 4개 계층으로 모든 에이전트와 도구를 연결합니다 — **공유 기억**(Git 버전 관리 작업, 의사결정, 로컬 GraphRAG 리콜), **실시간 신경**(크로스 IDE 조율, 파일 잠금, 외부 봇 수신), **`$0` 안전 반사**(사람 소유의 규칙, 정체 차단기, `<= 5s` 킬 스위치), 그리고 **선택형 오케스트레이션**(필요할 때만 켜는 팀, 패널, Autopilot).

이들은 멀티 에이전트 작업의 7가지 현실적인 고충을 해결합니다:

- **컨텍스트 부패와 세션 망각:** 채팅이 초기화되면 결정과 이력이 사라집니다 — SwarmCNS는 의사결정, 작업 기록, 로컬 GraphRAG 리콜을 Git에 저장해 새 세션에서도 처음부터 다시 설명할 필요가 없습니다.
- **에이전트 충돌과 브랜치 드리프트:** 병렬 세션이 서로의 파일을 조용히 덮어씁니다 — 원자적 카드 점유, 파일 소유권 잠금, 격리된 Git 워크트리가 병합 충돌 전에 충돌을 차단합니다.
- **"가짜 완료" 주장:** 에이전트가 테스트도 실행하지 않고 완료를 선언합니다 — SwarmCNS는 완료된 작업을 위변조 방지 테스트 영수증, 블라인드 홀드아웃 검사, 선택형 교차 모델 리뷰와 묶습니다.
- **비용 폭주와 조용한 루프:** 무인 에이전트가 망가진 수정을 반복하며 토큰을 소모합니다 — 재시도 차단기, 지출 상한, 정체 감시기가 낭비를 자동으로 멈춥니다.
- **클라우드 및 벤더 종속:** 호스티드 팩토리는 상태를 SaaS 구독 뒤에 가둡니다 — SwarmCNS는 클라우드 서버, DB, 필수 API 키 없이 순수 Git 파일에서 로컬로 동작합니다.
- **맥락 없는 외부 봇:** 이메일, 소셜, CRM, 지원 봇이 공유 컨텍스트 없이 움직입니다 — SwarmCNS는 외부 유입을 격리된 트리아지 스트림으로 모아 깔끔하게 인계합니다.
- **부족한 인간 가드레일:** 자율 도구에는 단호한 제동 장치가 필요합니다 — SwarmCNS는 사람 소유의 AI 헌법, 엄격한 로컬 프라이버시 경계, `<= 5s` 전역 킬 스위치를 강제합니다.

호스티드 팩토리, 하니스, 프레임워크와의 나란한 비교는 **[비교 매트릭스(`docs/COMPARISON_MATRIX.md`)](../../docs/COMPARISON_MATRIX.md)**에서 확인할 수 있습니다.

---

## 핵심 혁신 기능

- **Repo-as-Carrier(Thin Repo), 자동 `refs/cns/*` 동기화 및 제로-diff `cns join`:** `<80`줄의 Apache-2.0 선언적 파일과 벤더링 Python 제로로 모든 Git 저장소를 연결하세요(에어갭 환경용 `--vendor`는 선택 가능). 자동 크로스 머신 `refs/cns/*` 동기화가 파일 소유권 잠금과 라이브 보드를 조율하며 포크에서는 안전하게 읽기 전용으로 전환되고, 동의 우선 `cns join`으로 두 번째 노트북도 추적 파일 변경 없이 스웜에 합류합니다([Thin-Repo 및 스웜 합류 핸드북](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)).
- **기기와 팀을 넘나드는 크로스 IDE 메타스웜 (순수 Git 기반):** 클라우드 서버나 데이터베이스 없이 노트북 한 대, 여러 머신, 분산 팀 환경에서 Claude Code, Codex, Antigravity, Cursor, Gemini CLI, OpenClaw를 함께 실행하세요. 주변 피어 자동 감지, `<200ms` 사전 일관성 검사, 파일 소유권 잠금, 연결된 Git 워크트리, 서명된 Git ref 덕분에 병렬 에이전트가 병합 충돌 없이 협업합니다 ([로컬 메타스웜 핸드북](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [멀티 유저 관리 핸드북](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)).
- **암호학적 PR 검증 (`Verified by SwarmCNS`) 및 교차 모델 리뷰:** "가짜 완료"와 형식적인 AI PR 승인을 끝내세요. 완료된 모든 작업에는 수정 파일에 정확히 결속된 위변조 방지 SHA-256 테스트 영수증, 모델이 자신의 코드를 스스로 채점하지 못하게 하는 선택형 `Writer != Auditor` 교차 모델 리뷰, 블라인드 홀드아웃 검사가 붙으며, 5줄짜리 GitHub Action이 미검증·범위 이탈 PR의 병합을 차단합니다 ([PR 증명 및 신뢰 핸드북](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [교차 모델 검증 핸드북](../../docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)).
- **타임 트래블 되감기, 네거티브 메모리 및 인과적 의사결정 롤백:** 에이전트가 막히거나 아키텍처 선택이 잘못되었을 때 깔끔하게 복구하세요. `cns rewind`는 실패한 시도를 되돌리면서 구조화된 "네거티브 메모리"를 남겨 다음 에이전트가 같은 실수를 반복하지 않도록 하며, 인과적 의사결정 롤백은 사람의 커밋을 덮어쓰지 않고 의존 작업을 안전하게 되돌립니다 ([워크트리 & `cns rewind` 핸드북](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [자율 프로젝트 라이프사이클 핸드북](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).
- **무료 Git 메모리, Hebbian GraphRAG 리콜 및 최신성 검사:** 채팅이 초기화되어도 아키텍처 맥락을 잃지 마세요. SwarmCNS는 의사결정, 사양, 팀 노하우를 Git에서 직접 버전 관리하고, 실제로 유용했던 수정과 설계 경로를 학습해 스스로 강화되는 Hebbian GraphRAG 리콜(`cns recall`)로 로컬 색인을 구축하며, `cns resolve`로 내보낸 문서가 현재 결정에 의해 여전히 뒷받침되는지 검증합니다 — 벡터 DB 비용은 0원입니다 (대시보드 **Graphs → 헵 기억 그래프**에서 엣지 강도 히트맵으로 실시간 시각화 가능) ([지식 팩토리 핸드북](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [대시보드 투어](../../docs/DASHBOARD_TOUR.md)).
- **누락 없는 후속 작업 원장과 멀티 스트림 백그라운드 체인:** 채팅 스크롤 속에서 후속 작업과 열린 결정을 놓치지 마세요. SwarmCNS는 채팅, 대시보드, MCP, Autopilot 전반에서 지속적인 후속 작업을 자동 수집·추적하고(`cns followon`), 단일 오케스트레이터가 수동 프롬프트 감시 없이 순차적인 멀티 스트림 백그라운드 체인(`cns chain`)을 실행합니다 ([자율 프로젝트 라이프사이클 핸드북](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [프로그램 오케스트레이터 핸드북](../../docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)).
- **헌법형 Autopilot, 조합형 워크플로, 팀 및 변증법 패널 (선택형):** 혼자 코딩할 때는 의식(ceremony) 없는 가벼운 Git 카드로 시작하고, 필요할 때만 자율 오케스트레이션을 켜세요. 경계형 멀티 웨이브 Autopilot(자가 치유 재시도 루프, 지출 상한, `$0` 자체 정리, 사람 소유의 AI 헌법)으로 확장할 수 있으며, 순수 YAML 재사용 워크플로, 사람 좌석이 포함된 전문가 팀, 까다로운 설계·디버깅 교착 상태를 푸는 다중 라운드 변증법 리뷰 패널을 함께 쓸 수 있습니다 ([워크플로, 팀, 패널 핸드북](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [브레이크스루 발견 핸드북](../../docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)).
- **플러그형 스토리지 백엔드와 멀티 사일로 격리:** 설정 없는 순수 Git Markdown으로 가볍게 시작하고, 엄격한 데이터 경계가 필요하면 외부 동반 저장소, 로컬 SQLite DB 또는 커스텀 스토리지 플러그인을 연결하세요. 공개 로드맵, 창업자 비공개 메모, 부서별 사일로가 하나의 워크스페이스에서 깔끔하게 공존하며, CLI·대시보드·검색·MCP 전반에 가시성 격리가 자동 적용되어 제한된 데이터가 유출되지 않습니다 ([스토리지 기반 가이드](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)).
- **수학적으로 검증된 가드레일과 `$0` 스트레스 테스트 Sim-Lab:** 대부분의 에이전트 도구가 프롬프트에 안전을 맡기는 반면, SwarmCNS는 기계적으로 안전을 강제합니다. 핵심 잠금, 프라이버시 경계, 예산 중단은 기계 검증된 Lean 4 증명, TLA+ 동시성 모델, 내장 `$0` 디지털 트윈 Sim-Lab이 뒷받침하며, 20~50개 동시 에이전트 스트레스 테스트에서 점유 손실 0건, 상태 손상 0건, `<= 5s` 전역 킬 스위치를 검증했습니다 ([검증 및 증명](../../docs/VERIFICATION.md) · [정형 검증 핸드북](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)).
- **실증적 FinOps, 역할 스택 베이크오프 및 무잡음 업스트림 드리프트 레이더:** 추측 대신 실제 가치로 모델을 평가하세요. 검증된 카드당 실제 비용으로 모델을 비교하고(프롬프트 캐시 적중률·재작업 추적 포함), 역할 스택 간 정면 비교(`cns bakeoff`)를 실행하며, 하드 USD 상한을 걸어 12개 LLM 공급자로 작업을 라우팅하고, 원할 경우 CLI·프로토콜·SDK의 호환성 깨짐을 저잡음으로 감시합니다(`cns upstream`) ([컨트롤 룸 & FinOps 핸드북](../../docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [업스트림 드리프트 레이더 핸드북](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **코딩 너머 — 기업 운영, 지식 베이스, 봇 플릿 및 과학 스웜:** SwarmCNS는 비코드 저장소에서도 작동합니다. 격리된 스트림에서 CRM 파이프라인, 이메일·지원 트리아지, 소셜/커뮤니티 모니터, 개인·사내 지식 베이스, 기본 드라이런 OpenAPI 도구를 운영하거나, 선택 모듈을 켜서 Lean 4 정리 증명 스웜, AutoResearch 실험 래칫, 구조화 이론 추적을 실행할 수 있습니다 ([외부 봇 핸드북](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [CRM & 비즈니스 운영 핸드북](../../docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [실험 & AutoResearch 핸드북](../../docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)).
- **14개 언어 오프라인 대시보드, 터미널 컨트롤 룸 및 네이티브 MCP/ACP:** 빠르고 제로 CDN인 로컬 대시보드(아랍어·히브리어 RTL 포함 14개 언어, 칸반, 지하철 노선도, 지식 그래프, 실시간 피어 충돌 해결기) 또는 터미널 컨트롤 룸(`cns top`)에서 전체 플릿을 감독하고, 최소 권한 MCP와 ACP로 어떤 IDE나 에이전트 프레임워크든 연결하세요 ([대시보드 투어](../../docs/DASHBOARD_TOUR.md) · [비서실장 MCP 핸드북](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)).
- **로컬 우선 프라이버시, 제로 트러스트 샌드박스 및 Fair Source 자유:** 첫날부터 실제 프로덕션과 상용 저장소를 염두에 두고 설계되었습니다. 4가지 프라이버시 태세가 비공개 전략·개인정보·시크릿을 공개 Git 밖으로 유지하고, 신뢰되지 않은 기여자는 강화된 OCI 샌드박스에서 실행됩니다. Fair Source(`FSL-1.1-Apache-2.0` 코어 + `Apache-2.0` 엣지) 덕분에 개인 빌더부터 대기업까지 내부 사용이 **100% 무료**입니다 ([SECURITY.md](../../SECURITY.md) · [쉬운 라이선스 가이드](../../docs/LICENSING.md)).

---

## 빠른 시작 (60초)

macOS 또는 Linux에 **Git**과 **Python 3.10+**(`PyYAML`)가 필요합니다.

```sh
# 1. PyPI에서 SwarmCNS CLI 및 MCP 서버 설치
pip install swarmcns

# 2. Thin-Repo 초기화 (<80줄, 벤더링 Python 제로; 에어갭 저장소는 --vendor 추가)
cns init --repo .

# 3. 에픽을 만든 뒤 작업 카드 생성, 점유, 실제 테스트 검증 및 해제
cns init-epic --epic specs/EPIC_001_APP --id EPIC_001_APP --title "Core App"
cns new S1-01 --epic specs/EPIC_001_APP --stage S1 --title "Implement auth"
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/auth.py
cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q
cns release S1-01 --agent agent-1 --status done --note "Verified tests" --epic specs/EPIC_001_APP

# 4. 두 번째 노트북: 동의 우선·제로-diff 합류 (자동 refs/cns/* 동기화 + 포크 읽기 전용 폴백)
cns join
cns board tail

# 5. 실시간 로컬 대시보드 열기 (루프백 127.0.0.1 전용)
cns ui
```

또는 **[시작 프롬프트](../../instructions/GET_STARTED_PROMPT.md)**를 아무 코딩 에이전트에나 붙여넣으세요(먼저 격리 사본으로 시험해 보려면 **[드라이런 프롬프트](../../instructions/DRY_RUN_PROMPT.md)**). 전체 설정, IDE 플러그인, 안전한 업그레이드는 **[QUICKSTART.ko.md](QUICKSTART.ko.md)**와 **[docs/INSTALLATION.md](../../docs/INSTALLATION.md)**를 참고하세요.

**지원 도구:** Claude Code · OpenAI Codex · Google Antigravity · Gemini CLI · Grok Build (Cursor) · OpenClaw · Cognition Devin · OpenCode · Cline · Roo Code · Windsurf · Zed · Block Goose · Sourcegraph Amp · VS Code / GitHub Copilot · Claude Desktop · Nous Research Hermes · LangGraph · CrewAI · Google ADK · OpenAI Agents SDK · PydanticAI · 기타 모든 MCP 또는 ACP 클라이언트.

---

## SwarmCNS 활용 방식

**기본 경량 코어** — 단순한 Git 카드로 시작하고, 프로젝트에 필요할 때만 교차 모델 리뷰, 전문 팀, 워크플로, Autopilot을 켜세요:

- **솔로 빌더:** 의사결정, 작업 기록, 연결된 워크트리, `cns rewind` 네거티브 메모리를 Git에 남겨 채팅이 초기화돼도 맥락을 잃지 않습니다 ([사용자 가이드](../../docs/USER_GUIDE.md) · [워크트리 & `cns rewind` 핸드북](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)).
- **멀티 IDE 메타스웜:** 원자적 파일 잠금, 실시간 핸드오프 보드, 제로 트러스트 샌드박스로 하나의 저장소에서 여러 코딩 IDE와 병렬 채팅을 운영합니다 ([로컬 메타스웜 핸드북](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [보안 모델](../../SECURITY.md)).
- **팀, 워크플로 및 리뷰 패널 (선택형):** 준비된 에이전트 팀, 읽기 전용 전문가 페르소나, 다중 라운드 변증법 리뷰 패널, 순수 YAML 재사용 워크플로를 추가합니다 ([워크플로, 팀, 페르소나 및 패널 핸드북](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md)).
- **외부 봇 허브 (코딩 너머):** 이메일 브리지, 소셜 워처, CRM 파이프라인, 지원 알림을 격리된 트리아지 큐로 모아 직접 저장소 쓰기 권한 없이 안전하게 협업합니다 ([외부 봇 핸드북](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [수신함 & 이메일 브리지 핸드북](../../docs/handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md)).
- **선택형 Autopilot & `$0` 자체 정리:** 사람 소유의 AI 헌법, 예산 상한, `<= 5s` 킬 스위치 아래 자율 레벨 0~5를 안전하게 확장하세요 — 또는 **[고급 테스트 랩](../../examples/advanced-test-lab/README.md)**에서 `$0` 오프라인으로 전체를 체험할 수 있습니다 ([자율 프로젝트 라이프사이클 핸드북](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).

### 자율 레벨 선택 (레벨 0~5)

| 레벨 | 모드 | 시작 방법 | 핵심 가드레일 |
| :--- | :--- | :--- | :--- |
| **0–1** | **솔로 Git 메모리 & 가이드 큐** | `cns new` → `claim` → `verify` → `release` | 무절차, 원자적 파일 잠금, SHA-256 테스트 영수증 |
| **2** | **조율된 스웜, 팀 & 패널** | `/swarm`, `/cns-flow`, `/cns-panel`, `cns teams` | 비중복 파일 소유권 잠금, 읽기 전용 리뷰어 페르소나, 인간 체크포인트 |
| **3–4** | **Autopilot 카나리아 & 경계형 멀티 웨이브** | `/cns-autopilot dry-run` → `start --once` | 격리된 워크트리, 지출 상한, 교차 모델 검증, `<= 5s` 킬 스위치 |
| **5** | **반사 기반 상시 Autopilot** | `cns reflex eval` + `cns service install` | 사람 소유의 AI 헌법, 의사결정 롤백, 엄격한 인간 승인 경계 |

---

## 한눈에 보는 플랫폼 역량

| 역량 | SwarmCNS가 제공하는 것 | 자세히 보기 |
| :--- | :--- | :--- |
| **정형 검증 및 스트레스 테스트** | **Lean 4 증명 모듈 95개**(`795` 공개 / `975` 전체 정리, `0 sorry`, `0 axiom`), **TLA+ 동시성 모델 15개**(`30`개 구성), `<1s` 정적 안전 래칫, 내장 `$0` 디지털 트윈 Sim-Lab(`cns sim-lab`), 점유 손실·상태 손상 없는 20~50 에이전트 규모 테스트. | [docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [정형 검증 핸드북](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **네이티브 MCP 및 ACP 서버** | **`7`개 최소 권한 프로필에 걸친 `90`개 도구**(컴팩트 `20`개 기본값 및 제한된 `14`개 클라우드 워커 프로필 추가)를 제공하는 제로 의존성 `stdio` 및 로컬 HTTP MCP 서버, `16`개 IDE/클라이언트 프리셋, 에이전트 프레임워크 레시피, 네이티브 `cns acp serve`. | [비서실장 MCP 핸드북](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [MCP 프로필](../../docs/CLI_REFERENCE.md#least-privilege-mcp-profiles--tool-tiers) |
| **공식 IDE 플러그인 및 안전 업그레이드** | **10개 IDE 생태계**에 충돌 없이 설치, 네이티브 `/cns*` 슬래시 명령어, 온디맨드 스킬(상시 컨텍스트 팽창 `0`), `<5s` 비파괴 `--upgrade`. | [docs/INSTALLATION.md](../../docs/INSTALLATION.md) · [IDE 플러그인 핸드북](../../docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **로컬 GraphRAG 리콜 및 고속 검색** | 공개·비공개 워크스페이스 간 엄격한 프라이버시 파티셔닝을 갖춘 로컬 `0o600` SQLite FTS5 + 2-홉 그래프 리콜(`cns recall`) 및 즉시 카드 검색(`cns find`). | [지식 팩토리 핸드북](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [리콜 핸드북](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **조합형 모듈, 블루프린트 및 스토리지 백엔드** | 제로 의존성 코어(`PyYAML` + Python 표준 라이브러리), 플러그형 Git/SQLite/플러그인 스토리지 백엔드, `8`개 선택형 도메인 모듈(Autopilot, Theory, Lean 4, Experiments, Releases, CRM/Ops, GitHub, Trackers), 재사용 YAML 블루프린트 및 **52개 운영 핸드북**. | [플랫폼 아키텍처 맵](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [52개 핸드북](../../docs/handbooks/README.md) |

---

## `v2.10.1` 새로운 기능

- **무손실 우선순위 보드 롤오버, 에픽 채널 라우팅 및 대규모 확장성 강화 (`v2.10.1`):** 미확인된 중요·지시·에스컬레이션·소유자·`needs_human` 메시지를 잡담 롤오버 및 원격 동기화 누락으로부터 보호하고, `--to-epic` 다중 에이전트/오프라인 게시물을 `@all` 대신 `epic:<EPIC_ID>`로 라우팅합니다. 또한 `O(M+S)` 지시 커서 스캔 및 stat 게이트 보드 워처 추가, 설정 가능한 24시간 아카이브 TTL 기반의 해결된 환경 충돌 정리, 프라이빗 필터 적용 시 `/api/board/archive`의 역방향 스트리밍 페이지네이션 전환, 옵트인 `--allocate-ports`를 통한 `6,143` 워크트리 포트 상한 해제(레이스 포트는 유지), 거대한 프라이빗 ID 정규식의 `O(tokens)` `frozenset` 매처 교체를 포함하며, 소규모 순수 Git 저장소에는 오버헤드가 전혀 없습니다([`CHANGELOG.md#2101--2026-12-26`](../../CHANGELOG.md#2101--2026-12-26)).

- **SwarmCNS™ Hub 프로토콜, `cns hub` CLI, OIDC 증명 및 6개 신규 정형 증명 (`v2.10.0`):** 옵트인 `cns/hub.yaml`, SSRF 고정 `cns hub` CLI, Apache-2.0 2단계 OIDC + Sigstore 아티팩트 증명 리포터(`actions/cns-hub-report/`), 6개 신규 Lean 4 게이트 증명(`#90`–`#95` → `95`개 모듈 / `795` 공개 / `975` 전체 정리), `CnsHubCredLedger.tla`(`#15`), 강화된 업스트림 Lean 4 메타프로그래밍 감사(`modules/lean/lean_audit.py`), 정확 태그 설치(`scripts/install.py --ref` / `--released`), 14개 언어 대시보드 **Hub ↗**·**About ↗**·**♥ Support ↗** 링크 및 핸드북 `#51`을 통해 모든 공개 저장소를 **[hub.swarmcns.ai](https://hub.swarmcns.ai)**에 연결할 수 있습니다([SwarmCNS Hub 핸드북](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md) · [`CHANGELOG.md#2100--2026-12-26`](../../CHANGELOG.md#2100--2026-12-26)).

- **`DOC-12` 백로그 대조 오탐 제거 및 유효한 `--moved-to` 힌트 (`v2.9.1`):** 범용 저장소 태그, QA/마이그레이션 상용어, 명시적 연기 인용으로 인한 `DOC-12` 오탐 경고를 제거하고 모든 수정 안내에 유효한 `--moved-to <EPIC_ID>/<CARD_ID>` 형식을 출력합니다([`CHANGELOG.md#291--2026-12-26`](../../CHANGELOG.md#291--2026-12-26)).

- **워크트리 레이스 모드, 병합 감사 & Herdr 생태계 팩 (`v2.9.0`):** 불변 포크 커밋에서 겹치지 않는 로컬호스트 포트 범위, 읽기 전용 검증 체크아웃, 자동 `refs/cns-backups/*` 스냅샷과 함께 병렬 후보 워크트리를 실행하고 영수증 순위 비교 및 원자적 CAS 병합을 수행하세요. 오프라인 `cns merge-audit`, 경량 `Apache-2.0` Herdr 플러그인, 프라이버시 필터 `herdr-dagr` JSON 내보내기도 지원합니다([워크트리 레이스 및 Herdr 핸드북](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)).
- **500ms 미만 점진적 대시보드, 레이스 UI & 헵 캔버스 개선:** 라이브 `cns ui`는 경량 앱 셸과 불변 에셋 캐시, 컴팩트 개요 부트스트랩, 탭별 로딩 스켈레톤을 갖춘 백그라운드 하이드레이션, 고속 FinOps 귀속, 14개 언어 **워크트리 레이스 및 포트** 섹션, 시스템/다크/라이트 `light-dark()` 색상 해석, 매크로 제어, 팝업형 **범례**를 제공합니다([대시보드 투어](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)).

- **고속 HiDPI Canvas 헵 기억 그래프 & `DOC-05` 정돈(`v2.8.1`):** **그래프 → 헵 기억 그래프**가 고속 HiDPI 2D Canvas, 구분된 렌즈, 연결선 한도, 5개 관계 필터, 에픽 매크로 보기, 3개 인사이트 패널 및 완료된 이전 에픽의 조용한 `INFO` 알림을 제공합니다([대시보드 투어](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#281--2026-12-25`](../../CHANGELOG.md#281--2026-12-25)).

- **Thin-Repo 기본값, 자동 `refs/cns/*` 동기화 & 제로-diff `cns join`(`v2.8.0`):** `cns init`은 4개의 선언적 파일(`<80`줄, 벤더링 Python 제로, `--vendor` 선택)만 생성하며 포크 읽기 전용 폴백과 동의 우선 `cns join`·`cns board tail`을 제공합니다([Thin-Repo 및 스웜 합류 핸드북](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](../../CHANGELOG.md#280--2026-12-25)).

### 최근 릴리스

- **자동 1회 과거 헵 백필 및 `cns recall --backfill-hebbian`(`v2.7.6`):** 기존 저장소의 완료된 에픽 구조적 인용 경로를 실제 완료 시각과 엄격한 `PRIV-06`·멀티스코프 격리로 자동 시드하며, 빠른 시작 에픽 생성과 `cns new`의 `--stage` 자동 추론을 개선했습니다([리콜 핸드북](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#276--2026-12-25`](../../CHANGELOG.md#276--2026-12-25)).

### 최근 릴리스

- **`cns release --status done` 직접 헵 인용 강화 및 선택형 `cns claim --recall` (`v2.7.5`):** 카드 완료 시 검증된 구조적 인용을 직접 강화(사전 15분 `cns recall` 불필요, `owns_paths` 노이즈 제외, `PRIV-06` 격리 및 에코 챔버 상한 유지)하고 `cns claim --recall`(`recall.on_claim: true` / MCP `cns_claim(recall=True)`)을 제공합니다([리콜 핸드북](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) · [`CHANGELOG.md#275--2026-12-25`](../../CHANGELOG.md#275--2026-12-25)).

- **대시보드 인터랙티브 헵 기억 그래프 (`v2.7.4`):** **Graphs → 헵 기억 그래프**에서 로컬 GraphRAG 기억 네트워크를 시각적으로 탐색합니다. 90일 반감기 기준 실시간 헵 강화 열도(`1.0× 콜드` → `2.0× 수초화`) 색상, 유효 가중치 선 굵기, **의미 + 핫** / **핫 경로** / **전체 + 코드 중복** 렌즈, 비변경 리콜 쿼리 강조, 출처 링, 14개 언어 RTL을 지원합니다([대시보드 투어](../../docs/DASHBOARD_TOUR.md#graphs--hebbian-memory-graph-live-edge-strength-heat) · [`CHANGELOG.md#274--2026-12-25`](../../CHANGELOG.md#274--2026-12-25)).

- **글로벌 IDE 설정 `DOC-24` 범위 지정, 공급망 주의 및 CI 안정화 (`v2.7.3`):** `cns doctor`의 홈 디렉터리 IDE MCP 점검(`DOC-24`)을 SwarmCNS 항목과 `cns_mcp_*` 토큰으로 한정하고, 서드파티 스킬 리더보드 주의 문구와 CI 안정성을 강화했습니다([`CHANGELOG.md#273--2026-12-22`](../../CHANGELOG.md#273--2026-12-22)).

- **자동 센티넬 정리, 메모리 검색, Kanban 보호 및 Next Batch (`v2.7.2`):** 완료된 자동 센티넬 자동 정리, `<10ms` 즉시 응답, **메모리** 검색과 카드/스펙/결정 바로 열기, 5분류 **Next Batch** 확장 목록, Kanban 보호, 14개 언어 FinOps 가격 안내를 추가했습니다([`CHANGELOG.md#272--2026-12-21`](../../CHANGELOG.md#272--2026-12-21)).

- **안전한 레거시 마이그레이션, 듀얼 리드 플러그인 및 기능 등가성 검증 (`v2.7.1`):** 공용 `_cns/`/`_eos/` 해석기, 이력 증거 보호, 레거시 스키마 사전 점검(`DOC-20`) 및 마이그레이션 전후 기능 등가성 검증을 추가했습니다([`CHANGELOG.md#271--2026-12-21`](../../CHANGELOG.md#271--2026-12-21)).

- **7개 플랫폼을 지원하는 범용 클라우드 및 원격 에이전트 (`v2.7.0`):** Antigravity Remote, Claude Code Cloud, Codex Cloud, Cursor Cloud, GitHub Copilot Coding Agent, Devin, OpenHands용 원커맨드 어댑터(`cns cloud init`), 최소 권한 `cloud_worker` MCP 프로필(`14`개 도구, 총 `88`개), `DOC-24` 시크릿 점검, 충돌 없는 클라우드 PR 및 `$0` 클라우드 시뮬레이션을 제공합니다([클라우드 워커 및 샌드박스 핸드북](../../docs/handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [`CHANGELOG.md#270--2026-12-21`](../../CHANGELOG.md#270--2026-12-21)).

- **FinOps 구독 결제 모드 및 검증 개선 (`v2.6.3`):** `api`/`subscription`(`API-equiv est.` 표시) 과금 전환, 자기 참조 검증 영수증 제외, 상위 저장소 설정 즉시 갱신을 추가했습니다([`CHANGELOG.md#263--2026-12-20`](../../CHANGELOG.md#263--2026-12-20)).

- **빠른 웜스타트 캐싱, 정밀 FinOps 및 MCP 가이드 (`v2.6.2`):** 단일 패스 스냅샷 인덱싱, 비공개 `0o600` 디스크 캐시, 보조 뷰 `ETag`/`304` 캐싱, 프롬프트 캐시 분모 자동 복구, 형제 저장소 트랜스크립트 격리, `--since-days` 필터, 미귀속 비용 상세 내역 및 [`docs/AGENT_PERMISSIONS.md`](../../docs/AGENT_PERMISSIONS.md) 도구 수 업데이트를 추가했습니다([`CHANGELOG.md#262--2026-12-20`](../../CHANGELOG.md#262--2026-12-20)).
- **Doctor 안전 점검 및 설정 캐싱 (`v2.6.1`):** 푸시나 릴리스 전 미병합 로컬 Git 브랜치를 경고하는 `DOC-22`, IDE MCP 설정의 미확장 `~/` 경로를 표시하는 `DOC-23`, 뷰어 격리 상태 키 기반 설정 캐싱, 새로 고침된 Sim-Lab 템플릿 및 공개 프론트 도어 위생 점검을 추가했습니다([`CHANGELOG.md#261--2026-12-20`](../../CHANGELOG.md#261--2026-12-20)).

- **플러그형 스토리지 백엔드, 멀티 사일로 격리 및 소스 최신성 (`v2.6.0`):** 기본값은 설정 없는 순수 Git으로 유지하면서 모든 워크플로에 동반 Git 저장소, 로컬 SQLite DB, 커스텀 플러그인을 마운트할 수 있습니다 — 격리된 가시성, 검색 샤드, `cns resolve` 최신성 검증, 내장 `$0` 4-사일로 Sim-Lab, 자동 MCP 워크스페이스 검색, 3.5×~8× 핫패스 가속 포함 ([스토리지 기반 가이드](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md) · [`CHANGELOG.md#260--2026-12-19`](../../CHANGELOG.md#260--2026-12-19)).

- **프라이버시, 신뢰 및 감사 강화 (`v2.5.2`):** 모든 카드 링크에 대한 페일 클로즈드 프라이버시 검사, 실제 blob 수준 Git 훅, `age` 비밀 키 마스킹, 신뢰된 `ssh-keygen` 해석 ([`CHANGELOG.md#252--2026-12-18`](../../CHANGELOG.md#252--2026-12-18)).
- **OpenCode 훅, 프롬프트 캐시 분석 및 백그라운드 대시보드 서비스 (`v2.5.1`):** 네이티브 OpenCode 라이프사이클 플러그인, FinOps 프롬프트 캐시 적중률, 선택형 IDE 비용 자동 가져오기, 선택형 상시 로컬 대시보드 서비스 ([`CHANGELOG.md#251--2026-12-17`](../../CHANGELOG.md#251--2026-12-17)).
- **선택형 업스트림 드리프트 레이더 (`v2.5.0`):** CLI·프로토콜·SDK의 호환성 파괴 변경을 저잡음으로 감시하고 단계별 Draft PR 유지보수 및 주간 라이브 SDK 카나리아 점검 제공 ([`CHANGELOG.md#250--2026-12-16`](../../CHANGELOG.md#250--2026-12-16) · [업스트림 드리프트 레이더 핸드북](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **사전 일관성 게이트, 경량 온보딩 및 프레임워크 레시피 (`v2.4.0`–`v2.4.1`):** 빠른 프로젝트 간 사전 점검(`cns preflight`), 경량 기본 설정, 중복 경고, 소스 최신성 스탬프, 로컬 Devcontainer QA, LangGraph·CrewAI·Google ADK·OpenAI Agents SDK 레시피 ([`CHANGELOG.md#240--2026-12-16`](../../CHANGELOG.md#240--2026-12-16)).
- **스웜 체인, 지속형 후속 작업 및 자가 강화 GraphRAG (`v2.3.0`–`v2.3.3`):** 멀티 스트림 백그라운드 체인(`cns chain`), 누락 없는 후속 작업 추적(`cns followon`), 통합 트리아지 배치(`cns next`), 초안 대 검토 완료 노트 분리, 효용 검증 기반 GraphRAG 리콜 ([`CHANGELOG.md#230--2026-12-14`](../../CHANGELOG.md#230--2026-12-14)).
- **주변 멀티 채팅 감지, OpenAPI 브리지 및 `$0` 자체 정리 (`v2.2.0`–`v2.2.4`):** 자동 채팅 간 중복 조율(`cns ambient`), 기본 드라이런 OpenAPI 도구 라우팅(`cns openapi`), 안전한 자동 정리(`cns housekeep`), 원격 Git 리스 ([`CHANGELOG.md#223--2026-12-14`](../../CHANGELOG.md#223--2026-12-14)).
- **업데이트 소식 받기:** **[https://updates.swarmcns.ai](https://updates.swarmcns.ai)**에서 릴리스 공지와 Atom 피드를 구독하거나 **[CHANGELOG.md](../../CHANGELOG.md)**에서 전체 기술 이력을 읽어보세요.

---

## 필수 CLI (일상 명령 6개)

| 명령 | 목적 |
| :--- | :--- |
| `cns join` / `cns board tail` | 새 클론에 제로-diff로 합류하고 최신 원격 보드 메시지 가져오기 |
| `cns ready --epic specs/EPIC_001_APP` | 의존성이 모두 충족된 작업 카드 목록 표시 |
| `cns claim S1-01 --agent a1 --epic specs/EPIC_001_APP --owns-paths src/a.py` | 카드를 원자적으로 잠그고 소유 파일 경로 선언 |
| `cns verify S1-01 --epic specs/EPIC_001_APP -- pytest -q` | 위변조 방지 SHA-256 검증 영수증 기록 |
| `cns release S1-01 --agent a1 --status done --note "Tests green" --epic specs/EPIC_001_APP` | 잠금을 해제하고 작업을 완료로 표시 |
| `cns recall "auth token" --limit 8` / `cns digest --strategy` | 로컬 GraphRAG 메모리 검색 또는 로컬 전략 브리프 출력 |
| `cns chain status` / `cns followon list` / `cns doctor` | 백그라운드 체인, 후속 원장 또는 저장소 상태 점검 |

```sh
# 클론한 저장소에 제로-diff로 합류하고 최신 보드를 가져온 뒤 일상 루프 실행
cns join
cns board tail
cns ready --epic specs/EPIC_001_APP
cns claim S1-01 --agent agent-1 --epic specs/EPIC_001_APP --owns-paths src/app.py
cns release S1-01 --agent agent-1 --status done --note "Tests green" --epic specs/EPIC_001_APP
cns checkpoint --epic specs/EPIC_001_APP

# 멀티 스트림 체인, 지속형 후속 원장, 로컬 전략 브리프 및 선택형 업스트림 레이더
cns chain status
cns followon list
cns digest --strategy
cns upstream status
```

전체 하위 명령, 메타스웜 보드 작업, 샌드박스 점검, MCP 서버 플래그는 **[CLI 레퍼런스(`docs/CLI_REFERENCE.md`)](../../docs/CLI_REFERENCE.md)**에서 확인하세요.

---

## Fair Source 라이선스, 구축 과정 및 커뮤니티

### Fair Source 라이선스 (`FSL-1.1-Apache-2.0` 코어 + `Apache-2.0` 엣지)

- **개인, 학술, 연구 및 기업 내부 사용 100% 무료:** 개인, 스타트업, 대기업 모두 개인·상업용 저장소에서 SwarmCNS(`FSL-1.1-Apache-2.0`, `Copyright (c) 2026 Nova Spivack`)를 자유롭게 사용할 수 있으며, 2년 후 자동으로 **`Apache-2.0`**으로 전환됩니다 ([LICENSE](../../LICENSE) · [쉬운 라이선스 가이드(`docs/LICENSING.md`)](../../docs/LICENSING.md)).
- **`Apache-2.0` 엣지 컴포넌트:** 저장소를 다루는 CI Actions(`actions/cns-proof-check/`), IDE 플러그인(`plugins/`), 스킬, CI 템플릿(`examples/ci/`)은 **`Apache-2.0`** 라이선스를 따릅니다. *(이전 릴리스 `<= v1.10.x`는 `AGPL-3.0-only`로 유지되며, 상용 OEM/호스티드 라이선스는 **[support@swarmcns.ai](mailto:support@swarmcns.ai)**로 문의하세요.)*
- **운영 경계:** SwarmCNS는 로컬 Git 네이티브 제어 평면입니다 — 개별 파일 쓰기는 크래시 원자적이며, 다중 파일 체크포인트는 조율된 단일 작성자 업데이트입니다. 로컬 대시보드는 루프백(`127.0.0.1` / `localhost` / `::1`)에만 바인딩되고 `--writable`을 지정하지 않는 한 읽기 전용으로 실행됩니다 ([아키텍처](../../docs/ARCHITECTURE.md) · [보안 모델](../../SECURITY.md)).

### SwarmCNS 구축 과정 및 멀티 에이전트 출처

SwarmCNS는 Cursor, Claude Code, Codex, Antigravity를 넘나들며 약 **1,500만 줄의 에이전트 코드**를 작성한 경험에서 탄생했으며, 이후 SwarmCNS 자체를 사용해 자사 코드베이스의 멀티 IDE 메타스웜을 조율하며 성장했습니다. **Nova Spivack**이 제작·유지보수하고 있으며 다음 도구들이 협업해 구축했습니다:

1. **Antigravity** — SwarmCNS `v0.1`부터 `v2.10.1`까지 주 빌더이자 멀티 에이전트 메타스웜 오케스트레이터로서 Git 네이티브 핵심 CLI, MCP 서버, 로컬 대시보드, 선택 모듈, 정형 검증 스위트를 주도.
2. **Claude Code** — 크로스 IDE 공동 개발, 선택형 Theory & Reasoning 모듈 기여, 멀티 세션 테스트.
3. **Codex** — 크로스 IDE 조율 테스트, CLI 개선, 코드 리뷰.
4. **Grok Build (구 Cursor)** — 크로스 IDE 조율 테스트, 워크스페이스 통합, UI 개선.

### 기여, 보안 및 커뮤니티

- **기여 및 보안 제보:** Pull Request는 **[CONTRIBUTING.md](../../CONTRIBUTING.md)** 및 **[CLA.md](../../CLA.md)**에 따라 환영합니다. 보안 이슈나 비공개 지원 요청은 **[support@swarmcns.ai](mailto:support@swarmcns.ai)**로 보내주세요 ([SECURITY.md](../../SECURITY.md)).
- **SwarmCNS™ 후원:** SwarmCNS와 SwarmCNS Hub는 무료 오픈 인프라입니다. **[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** 또는 **USDT (Ethereum / ERC-20)** 주소 `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90`로 개발 및 호스팅을 후원할 수 있습니다([QR 및 상세 정보](https://hub.swarmcns.ai/about#support)).
- **Star, 등록 및 토론:** **[이 저장소에 Star 누르기](https://github.com/swarmcns/swarmcns)** · **[updates.swarmcns.ai 등록](https://updates.swarmcns.ai)** · **[GitHub Discussions 참여](https://github.com/swarmcns/swarmcns/discussions)**.
