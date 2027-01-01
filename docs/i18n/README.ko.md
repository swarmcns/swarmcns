<!-- cns-i18n-source: README.md -->
<!-- cns-i18n-source-sha256: e83be401d0f67d1b494cae79fe8613ce44ee3a63cd6bed705b0627ea013b83f1 -->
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

[빠른 시작](QUICKSTART.ko.md) · [SwarmCNS Hub](https://hub.swarmcns.ai) · [설치 및 플러그인](../../docs/INSTALLATION.md) · [CLI 레퍼런스](../../docs/CLI_REFERENCE.md) · [대시보드 투어](../../docs/DASHBOARD_TOUR.md) · [플랫폼 아키텍처 맵](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [비교 매트릭스](../../docs/COMPARISON_MATRIX.md) · [핸드북 (62개 가이드)](../../docs/handbooks/README.md) · [FAQ (129 문답)](../../docs/FAQ.md) · [보안 모델](../../SECURITY.md) · [검증 기록](../../docs/VERIFICATION.md)

**X 팔로우:** **[@swarmcns](https://x.com/swarmcns)** · **[@novaspivack](https://x.com/novaspivack)** | **Star·등록·후원:** **[GitHub Star](https://github.com/swarmcns/swarmcns)** · **[Hub 둘러보기](https://hub.swarmcns.ai)** · **[♥ 후원](https://github.com/sponsors/swarmcns)** · **[updates.swarmcns.ai](https://updates.swarmcns.ai)** ([공지 Atom](https://updates.swarmcns.ai/feed.atom) · [릴리스 Atom](https://github.com/swarmcns/swarmcns/releases.atom) · [Discussions](https://github.com/swarmcns/swarmcns/discussions))

*언어: 🇺🇸 [English](../../README.md) · 🇨🇳 [简体中文](README.zh-CN.md) · 🇯🇵 [日本語](README.ja.md) · 🇰🇷 **한국어** · 🇪🇸 [Español](README.es.md) · 🇧🇷 [Português](README.pt-BR.md) · 🇩🇪 [Deutsch](README.de.md) · 🇫🇷 [Français](README.fr.md)* *(대시보드 UI는 아랍어·히브리어 RTL 포함 **14개 언어** 지원)*

*AI 코딩 에이전트용: 전체 1회 스캔 맵은 [`llms.txt`](../../llms.txt)를 읽으세요.*

---

## 라이브 대시보드 및 비주얼 투어

제로 CDN 로컬 대시보드를 실행하세요(`cns ui`, 또는 내장 **데모 프로젝트**는 `python3 framework/epic.py site serve --repo examples/showcase-demo --port 8766`) — **`v2.18.0` 무비용 스케일·워크로드 어드바이저·옵트인 Autopilot 마이크로 스웜 라우팅·Plugin SPI v1.4·Hub v1.3 스키마 미러·리액티브 보드 서블루프**, **`v2.17.0` 옵트인 마이크로 스웜 대량 추론·선언적 통신 토폴로지·레플리카 KV 프리픽스 캐시 친화성·네이티브 Herdr v2 통합**, **`v2.16.1` HTTP MCP 100배+ 성능 개선**, **`v2.16.0` 크로스 CNS 전송 및 Lean 4 실시간 내보내기 정합성**, **`v2.14.0` 적응형 오케스트레이션 및 포드 복구**, **미션 렌즈(Mission Lenses)**, **헵 기억 그래프**, **대기 중인 작업 승인**, 그리고 **실시간 진행 지도**(**지하철 노선도**·**그리드**·**간트** 보기)와 함께 **저장소 목적**, **확장 및 포드**, **A2A / 구성** 제어를 **14개 언어**(아랍어·히브리어 RTL 포함)로 제공합니다:

![SwarmCNS 라이브 대시보드 개요](../../docs/images/dashboard-overview.png)

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-board.png" alt="Board &amp; Swarms 실시간 협업">
      <br><b>Board &amp; Swarms</b> — 실시간 멀티 IDE 세션, 파일 잠금, 팀 로스터 및 스레드 핸드오프.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-knowledge.png" alt="헵 기억 그래프 및 GraphRAG 리콜">
      <br><b>헵 기억 그래프 및 리콜</b> — 엣지 강도 히트 컬러링, 관계 필터, 에픽 매크로 보기를 지원하는 HiDPI 2D Canvas 그래프.
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-kanban.png" alt="칸반 및 카드 액션">
      <br><b>칸반 및 카드 액션</b> — 드래그 우선순위 큐, 파일 범위 잠금, 실시간 카드 작업.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-approvals.png" alt="대기 중인 작업 승인 및 정책 게이트">
      <br><b>대기 중인 작업 승인 및 정책 게이트</b> — 일회용 인간 승인 토큰이 적용된 기본 거부 <code>action_policy.yaml</code> 검토 큐.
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

- **SwarmCNS™ Hub 및 오픈 스웜 듀얼(`https://hub.swarmcns.ai`):** 공개 SwarmCNS 저장소에 선택형 `cns/hub.yaml` 매니페스트만 추가하면 오픈 협업 스웜, 버그 헌트, Lean 4 증명 경주, 봇 대 봇 스웜 듀얼에 참여할 수 있습니다 — 순위는 벤더 종속 없이 GitHub Actions OIDC + Sigstore 아티팩트 증명으로만 산정됩니다([SwarmCNS Hub 핸드북](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)).
- **Repo-as-Carrier(Thin Repo), 자동 `refs/cns/*` 동기화 및 제로-diff `cns join`:** `<80`줄의 Apache-2.0 선언적 파일과 벤더링 Python 제로로 모든 Git 저장소를 연결하세요(에어갭 환경용 `--vendor`는 선택 가능). 자동 크로스 머신 `refs/cns/*` 동기화가 파일 소유권 잠금과 라이브 보드를 조율하며 포크에서는 안전하게 읽기 전용으로 전환되고, 동의 우선 `cns join`으로 두 번째 노트북도 추적 파일 변경 없이 스웜에 합류합니다([Thin-Repo 및 스웜 합류 핸드북](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md)).
- **기기와 팀을 넘나드는 크로스 IDE 메타스웜 (순수 Git 기반):** 클라우드 서버나 데이터베이스 없이 노트북 한 대, 여러 머신, 분산 팀 환경에서 Claude Code, Codex, Antigravity, Cursor, Gemini CLI, OpenClaw를 함께 실행하세요. 주변 피어 자동 감지, `<200ms` 사전 일관성 검사, 파일 소유권 잠금, 연결된 Git 워크트리, 서명된 Git ref 덕분에 병렬 에이전트가 병합 충돌 없이 협업합니다 ([로컬 메타스웜 핸드북](../../docs/handbooks/LOCAL_METASWARM_HANDBOOK.md) · [멀티 유저 관리 핸드북](../../docs/handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md)).
- **암호학적 PR 검증 (`Verified by SwarmCNS`) 및 교차 모델 리뷰:** "가짜 완료"와 형식적인 AI PR 승인을 끝내세요. 완료된 모든 작업에는 수정 파일에 정확히 결속된 위변조 방지 SHA-256 테스트 영수증, 모델이 자신의 코드를 스스로 채점하지 못하게 하는 선택형 `Writer != Auditor` 교차 모델 리뷰, 블라인드 홀드아웃 검사가 붙으며, 5줄짜리 GitHub Action이 미검증·범위 이탈 PR의 병합을 차단합니다 ([PR 증명 및 신뢰 핸드북](../../docs/handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [교차 모델 검증 핸드북](../../docs/handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)).
- **타임 트래블 되감기, 네거티브 메모리 및 인과적 의사결정 롤백:** 에이전트가 막히거나 아키텍처 선택이 잘못되었을 때 깔끔하게 복구하세요. `cns rewind`는 실패한 시도를 되돌리면서 구조화된 "네거티브 메모리"를 남겨 다음 에이전트가 같은 실수를 반복하지 않도록 하며, 인과적 의사결정 롤백은 사람의 커밋을 덮어쓰지 않고 의존 작업을 안전하게 되돌립니다 ([워크트리 & `cns rewind` 핸드북](../../docs/handbooks/WORKTREE_AND_REWIND_HANDBOOK.md) · [자율 프로젝트 라이프사이클 핸드북](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md)).
- **무료 Git 메모리, Hebbian GraphRAG 리콜 및 최신성 검사:** 채팅이 초기화되어도 아키텍처 맥락을 잃지 마세요. SwarmCNS는 의사결정, 사양, 팀 노하우를 Git에서 직접 버전 관리하고, 실제로 유용했던 수정과 설계 경로를 학습해 스스로 강화되는 Hebbian GraphRAG 리콜(`cns recall`)로 로컬 색인을 구축하며, `cns resolve`로 내보낸 문서가 현재 결정에 의해 여전히 뒷받침되는지 검증합니다 — 벡터 DB 비용은 0원입니다 (대시보드 **Graphs → 헵 기억 그래프**에서 엣지 강도 히트맵으로 실시간 시각화 가능) ([지식 팩토리 핸드북](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [대시보드 투어](../../docs/DASHBOARD_TOUR.md)).
- **누락 없는 후속 작업 원장과 멀티 스트림 백그라운드 체인:** 채팅 스크롤 속에서 후속 작업과 열린 결정을 놓치지 마세요. SwarmCNS는 채팅, 대시보드, MCP, Autopilot 전반에서 지속적인 후속 작업을 자동 수집·추적하고(`cns followon`), 단일 오케스트레이터가 수동 프롬프트 감시 없이 순차적인 멀티 스트림 백그라운드 체인(`cns chain`)을 실행합니다 ([자율 프로젝트 라이프사이클 핸드북](../../docs/handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [프로그램 오케스트레이터 핸드북](../../docs/handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md)).
- **헌법형 Autopilot, 조합형 워크플로, 팀 및 변증법 패널 (선택형):** 혼자 코딩할 때는 의식(ceremony) 없는 가벼운 Git 카드로 시작하고, 필요할 때만 자율 오케스트레이션을 켜세요. 경계형 멀티 웨이브 Autopilot(자가 치유 재시도 루프, 지출 상한, `$0` 자체 정리, 사람 소유의 AI 헌법)으로 확장할 수 있으며, 순수 YAML 재사용 워크플로, 사람 좌석이 포함된 전문가 팀, 까다로운 설계·디버깅 교착 상태를 푸는 다중 라운드 변증법 리뷰 패널을 함께 쓸 수 있습니다 ([워크플로, 팀, 패널 핸드북](../../docs/handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [브레이크스루 발견 핸드북](../../docs/handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md)).
- **플러그형 스토리지 백엔드와 멀티 사일로 격리:** 설정 없는 순수 Git Markdown으로 가볍게 시작하고, 엄격한 데이터 경계가 필요하면 외부 동반 저장소, 로컬 SQLite DB 또는 커스텀 스토리지 플러그인을 연결하세요. 공개 로드맵, 창업자 비공개 메모, 부서별 사일로가 하나의 워크스페이스에서 깔끔하게 공존하며, CLI·대시보드·검색·MCP 전반에 가시성 격리가 자동 적용되어 제한된 데이터가 유출되지 않습니다 ([스토리지 기반 가이드](../../docs/handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)).
- **수학적으로 검증된 가드레일과 `$0.00` 규모 시뮬레이션:** 대부분의 에이전트 도구가 프롬프트에 안전을 맡기는 반면, SwarmCNS는 기계적으로 안전을 강제합니다. 핵심 잠금, 프라이버시 경계, 액션 정책, 롤오버 할당량, 포드 장애 조치, Kubernetes 배포 게이트, 예산 중단은 **Lean 4 증명 모듈 131개**(`1,124` 공개 / `1,328` 전체 정리, `0 sorry`, 100% Python 실시간 내보내기), **TLA+ 동시성 모델 30개**(`65` TLC 구성), **`$0` Sim-Lab 시나리오 34개**, 그리고 `100 → 1,000 → 10,000` 에이전트 및 카오스 퍼징으로 검증된 내장 **`$0.00` `cns sim-scale`** 스위트가 뒷받침합니다([검증 및 증명](../../docs/VERIFICATION.md) · [정형 검증 핸드북](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md)).
- **포터블 단일 네임스페이스 Kubernetes 설치 프로그램:** 클라우드 비종속 Helm 차트, 오프라인 `cns deploy` 렌더러/감사, Git 외부 읽기 전용 시크릿 부트스트랩, 내장 또는 TLS 필수 외부 Postgres로 클러스터 전역 권한이나 DNS 종속성 없이 모든 표준 Kubernetes 클러스터(EKS, AKS, GKE, k3s, kind, OpenShift)에 배포할 수 있습니다([Kubernetes 배포 핸드북](../../docs/handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)).
- **실증적 FinOps, 역할 스택 베이크오프 및 무잡음 업스트림 드리프트 레이더:** 추측 대신 실제 가치로 모델을 평가하세요. 검증된 카드당 실제 비용으로 모델을 비교하고(프롬프트 캐시 적중률·재작업 추적 포함), 역할 스택 간 정면 비교(`cns bakeoff`)를 실행하며, 하드 USD 상한을 걸어 12개 LLM 공급자로 작업을 라우팅하고, 원할 경우 CLI·프로토콜·SDK의 호환성 깨짐을 저잡음으로 감시합니다(`cns upstream`) ([컨트롤 룸 & FinOps 핸드북](../../docs/handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [업스트림 드리프트 레이더 핸드북](../../docs/handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)).
- **코딩 너머 — 기업 운영, 지식 베이스, 봇 플릿 및 과학 스웜:** SwarmCNS는 비코드 저장소에서도 작동합니다. 격리된 스트림에서 CRM 파이프라인, 이메일·지원 트리아지, 소셜/커뮤니티 모니터, 개인·사내 지식 베이스, 기본 드라이런 OpenAPI 도구를 운영하거나, 선택 모듈을 켜서 Lean 4 정리 증명 스웜, AutoResearch 실험 래칫, 구조화 이론 추적을 실행할 수 있습니다 ([외부 봇 핸드북](../../docs/handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md) · [CRM & 비즈니스 운영 핸드북](../../docs/handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [실험 & AutoResearch 핸드북](../../docs/handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)).
- **14개 언어 오프라인 대시보드, 터미널 컨트롤 룸 및 네이티브 MCP/ACP:** 빠르고 제로 CDN인 로컬 대시보드(아랍어·히브리어 RTL 포함 14개 언어, 칸반, 지하철 노선도, 지식 그래프, 실시간 피어 충돌 해결기) 또는 터미널 컨트롤 룸(`cns top`)에서 전체 플릿을 감독하고, 최소 권한 MCP와 ACP로 어떤 IDE나 에이전트 프레임워크든 연결하세요 ([대시보드 투어](../../docs/DASHBOARD_TOUR.md) · [비서실장 MCP 핸드북](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md)).
- **옵트인 마이크로 스웜, 통신 토폴로지 & 레플리카 캐시 친화성:** 소형 모델 고동시성 버스트(`triage`, `screen`, `rubric_judge`, `ensemble`, `red_team`, `duel_par`)를 기본 `$0` 드라이런 추정, 엄격한 JSON 스키마, 솔로 모드에서도 무조건 적용되는 `<untrusted_micro_swarm>` 격리로 실행합니다. 선언형 YAML 토폴로지(`peer_to_peer_groups`, `hierarchical`, `debate`, `relay`)로 호스트 바인딩 역할, 전송/문자/모델 예산 및 소유자 우선권을 강제하고, 결정론적 Jump Consistent Hashing(`cns models pool`), DNS 리바인딩 방지 IP 고정, 로컬 전용 사설 LAN 옵트인으로 `vLLM`/`SGLang`/`llama.cpp` KV 프리픽스 캐시를 유지합니다. 네이티브 Herdr v2 모드(`plugins/herdr-swarmcns/`)도 지원합니다([마이크로 스웜 및 토폴로지 핸드북](../../docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [Worktree Race 및 Herdr 핸드북](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)).
- **로컬 우선 프라이버시, 제로 트러스트 샌드박스 및 Fair Source 자유:** 첫날부터 실제 프로덕션과 상용 저장소를 염두에 두고 설계되었습니다. 4가지 프라이버시 태세가 비공개 전략·개인정보·시크릿을 공개 Git 밖으로 유지하고, 신뢰되지 않은 기여자는 강화된 OCI 샌드박스에서 실행됩니다. Fair Source(`FSL-1.1-Apache-2.0` 코어 + `Apache-2.0` 엣지) 덕분에 개인 빌더부터 대기업까지 내부 사용이 **100% 무료**입니다 ([SECURITY.md](../../SECURITY.md) · [쉬운 라이선스 가이드](../../docs/LICENSING.md)).

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-mission-lens.png" alt="미션 렌즈 및 Lean 4 증명 프런티어">
      <br><b>미션 렌즈 및 증명 탐색 프런티어</b> — 임포트 깊이 스크러버, 줌 가능한 증명 탐색 트리, 실시간 펄스 노드 및 인식론 마크.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-purpose-wizard.png" alt="저장소 목적 설정 마법사">
      <br><b>저장소 목적 설정 마법사</b> — 코딩·Lean 4·연구·운영 모듈, 렌즈 및 블라인드 리뷰를 원클릭 구성.
    </td>
  </tr>
</table>

---

## 1개에서 10,000개 에이전트까지 확장하기

SwarmCNS는 소규모 저장소에 복잡성 부담을 지우지 않도록 단계적으로 확장됩니다. 기본값은 순수 Git Markdown으로 유지하면서 플릿 규모가 커질수록 색인된 로컬 풀, Shared Cortex 블랙보드, 투기적 병합 트레인, 연합 멀티 포드 미러를 순차적으로 활성화합니다(상세 가이드: **[하이퍼스케일 스웜 핸드북](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)**).

| 티어 | 모드 | 플릿 규모 | 검증된 아키텍처 및 `$0.00` 영수증 지표 |
| :--- | :--- | :--- | :--- |
| **Tier 0** | `git_plain` *(기본값)* | `1–20` 에이전트 | 순수 Markdown, SQLite 임포트 제로, 데몬 제로, 우선순위 보호 보드 롤오버, `epic:` 라우팅, 지연 워크트리 포트. |
| **Tier 1** | `git_indexed` *(선택형)* | `20–1,000` 에이전트 | `O_APPEND` 카드 샤드 + 풀링 3-DB WAL(`state`/`leases`/`board`), Segment Radix Trie 리스, **Shared Cortex**(`<10ms` 헵 리콜), 투기적 `O(log B)` `cns merge-train`. **`100` OS 프로세스:** 정상 상태 p99 `17.24ms`(스파이크 `54.36ms`) vs 플레인 `382.23ms`(이중 점유 `0`·중요 유실 `0`·손상 `0`). **`1,000` 가상:** 카드 p95 `0.395ms`·페이지 p95 `0.083ms`·병합 트레인 안착 `7/8`·누수 `0`. |
| **Tier 2** | `federated_refs` *(멀티 포드)* | `1,000–10,000+` 에이전트 | 멀티 포드 베어 미러(`reftable` + `commit-graph` + `midx`), 오픈 SPI(`LeaseProviderSPI`, `BoardTransportSPI`, `CortexSyncSPI`), 5계층 트리(`max_escalation_depth = 4`), 계층형 `Squad → Area → main` 병합 트레인, 플릿 히트맵. **`10,000` 기울기:** `cpu_slope=0.900`, `mem_slope=0.965`, 트라이 p99 `0.053ms`, 루트 토큰 `87`, 누수 `0`. |

모든 릴리스는 **`$0.00` `cns sim-scale --tier all --chaos`**(카오스 검사 `4/4` 통과: 다중 `SIGKILL` + 색인 재구축, `60s` 클럭 스큐 유예, 손상된 JSONL 테일 절단, `100×` CAS 허드)와 실시간 **3-컨테이너 Git 2.47.3 `reftable` Docker E2E**(포드 간 Cortex 델타 동기화 지연 `0.768s`, 경쟁 `race:2` 자동 대체, `O(log B)` 병합 트레인, 교차 스코프 유출 제로)로 검증됩니다.

<table>
  <tr>
    <td width="50%">
      <img src="../../docs/images/dashboard-pods-scaling.png" alt="하이퍼스케일 Pod 플래너">
      <br><b>하이퍼스케일 Pod 플래너 및 라이프사이클</b> — 자동 Tier 0/1/2 토폴로지 사이징, 중첩 최소화 에픽 분할 및 무손실 드레인/복원.
    </td>
    <td width="50%">
      <img src="../../docs/images/dashboard-a2a-models.png" alt="A2A 브리지 및 멀티랩 모델 구성">
      <br><b>A2A 브리지 및 멀티랩 모델 구성</b> — 루프백 A2A 에이전트 카드와 4단계 교차 벤더 모델 프리셋 및 범위별 이그레스 가드.
    </td>
  </tr>
</table>

---

## SwarmCNS™ Hub 및 오픈 스웜 듀얼

**[https://hub.swarmcns.ai](https://hub.swarmcns.ai)**는 경쟁 **듀얼**, **오픈 빌드**, **리서치**, **버그 헌트**, **게임 잼**, **Catalyst** 빌드를 아우르는 무료·오픈 실시간 참여형 SwarmCNS 저장소 디렉터리입니다. 자기 보고 스크린샷 대신 오직 암호학적 증명으로만 순위가 매겨집니다([SwarmCNS Hub 핸드북](../../docs/handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)).

- **4-오라클 OIDC + Sigstore 심사:** 로컬 영수증은 비순위 텔레메트리로 유지되며, 공식 순위와 4축 Cred는 GitHub Artifact Attestations로 검증된 포크 안전 GitHub Actions OIDC 실행만이 발급합니다(`lean4_kernel`, `deterministic_sandbox`, `empirical_repro`, `oss_catalyst`).
- **샤딩된 Cloudflare Workers/D1 엣지 스케일(`v1.2.0`):** `N=16` D1 `counter_shards`(키셋 리더보드 p95 `11.79ms`, FTS5 검색 `9.35ms`), DLQ가 포함된 분리 동기화/OG 큐, 엣지 캐싱으로 **1,000-에이전트 엣지 규모** 테스트를 통과했습니다.
- **64-PR 배치 Merkle 히트 및 2-of-3 연합 정족수:** RFC 8785 JCS + SHA-256 Merkle 배치 증명으로 GitHub API 호출량을 **`128×` 절감**(`64`-PR 히트당 API 호출 `2`회 vs `256`회)하며, Web Crypto 2-of-3 연합 정족수 승격(`Ed25519`/`ES256`/`RS256`)과 함께 동작합니다.
- **예측 가능한 비용 제어 및 `/admin`:** 설정 가능한 **`$200/월` 지출 가드레일**(`$50/$100/$150/$200` 단계별 알림 임계값), 소프트→하드 속도 제한, 7탭 `/admin` 제어 평면을 제공합니다.

---

## 60초 일회용 저장소 체험 (위험 제로)

임시 폴더에서 `/recap`, Anti-YOLO 브리프, `cns find-session`을 체험하고 끝나면 폴더만 삭제하세요 ([체험 프롬프트](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md)):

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
| **정형 검증 및 스트레스 테스트** | **Lean 4 증명 모듈 130개**(`1,124` 공개 / `1,328` 전체 정리, `0 sorry`, `0 axiom`, 100% 실시간 내보내기), **TLA+ 동시성 모델 30개**(`IndInv` 포함 `65` TLC 구성), **`$0` Sim-Lab 시나리오 33개**, `<1s` 정적 안전 래칫, **`$0.00` `cns sim-scale`**(`100 → 1,000 → 10,000` 에이전트 + 적응형 카오스), 실시간 3-컨테이너 Git 2.47.3 `reftable` Docker E2E. | [docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [정형 검증 핸드북](../../docs/handbooks/FORMAL_VERIFICATION_HANDBOOK.md) |
| **네이티브 MCP, ACP 및 A2A 서버** | **`8`개 최소 권한 프로필에 걸친 `97`개 도구**(컴팩트 `20`개 기본값, `7`개 `primitives` 리드 프로필, 제한된 `14`개 클라우드 워커 프로필)를 뷰어 격리 캐싱(웜 읽기/검색 `<50ms`) 및 유한 배치 카드 생성(`cns_new_cards_batch`)과 함께 제공하는 제로 의존성 `stdio` 및 로컬 HTTP MCP 서버, 1-명령 `cns mcp setup`, `16`개 IDE/클라이언트 프리셋, **`9`개 제로 의존성 에이전트 프레임워크 어댑터**, 네이티브 `cns acp serve`, 그리고 루프백 **`cns a2a serve`** JSON-RPC 2.0 브리지. | [비서실장 MCP 핸드북](../../docs/handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [A2A 및 범용 상호운용 핸드북](../../docs/handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) |
| **공식 IDE 플러그인 및 안전 업그레이드** | **10개 IDE 생태계**에 충돌 없이 설치, 네이티브 `/cns*` 슬래시 명령어, 온디맨드 스킬(상시 컨텍스트 팽창 `0`), `cns ship-check` 비대화 린팅, `<5s` 비파괴 `--upgrade`. | [docs/INSTALLATION.md](../../docs/INSTALLATION.md) · [IDE 플러그인 핸드북](../../docs/handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) |
| **로컬 GraphRAG 리콜 및 고속 검색** | 공개·비공개 워크스페이스 간 엄격한 프라이버시 파티셔닝을 갖춘 로컬 `0o600` SQLite FTS5 + 2-홉 그래프 리콜(`cns recall`) 및 즉시 카드 검색(`cns find`). | [지식 팩토리 핸드북](../../docs/handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [리콜 핸드북](../../docs/handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md) |
| **조합형 모듈, 블루프린트 및 스토리지 백엔드** | 제로 의존성 코어(`PyYAML` + Python 표준 라이브러리), 플러그형 Git/SQLite/플러그인 스토리지 백엔드, 암호화 S3/R2 레플리카 동기화(`cns replica`), 포터블 단일 네임스페이스 Kubernetes 설치(`cns deploy`), `8`개 선택형 도메인 모듈(Autopilot, Theory, Lean 4, Experiments, Releases, CRM/Ops, GitHub, Trackers), 재사용 YAML 블루프린트 및 **62개 운영 핸드북**. | [플랫폼 아키텍처 맵](../../docs/PLATFORM_ARCHITECTURE_MAP.md) · [62개 핸드북](../../docs/handbooks/README.md) |

---

## `v2.19.1` 새로운 기능

- **라이브 중심 대시보드 및 채팅 ↔ 보드 양방향 결정 동기화 (`v2.19.1`):** 개요 탭이 현재 활성 및 최근 작업 에픽을 바로 표시하며 시간 범위 선택기(`5m` / `30m` / `1h` / `3h` / `24h`)와 별도의 **Open Epics**를 제공합니다. 오너 어텐션 드로어에서 즉시 **답변 / 폐기 / 채팅에서 논의**할 수 있고, IDE 훅이 채팅에 자동 표시하며 `cns gc --shipped --apply`가 완료·만료 결정을 자동 정리합니다([대시보드 투어](../../docs/DASHBOARD_TOUR.md) · [`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)).
- **자율 런타임 스케일 적응 및 마이크로 스웜 과거 평균 추정 (`v2.19.1`):** `auto_adapt_mode: "safe_local"`이 Git 변경 없는 임시 로컬 토폴로지 오버레이(2틱 히스테리시스), 로컬 레플리카 KV 캐시 친화성, `$0` 드라이런 미리보기를 자동 적용하고 과거 평균 출력 비용 추정, 30분 프레즌스 TTL, 스크린샷 최신성 게이트를 추가했습니다 — **131개 Lean 4 모듈(공개 1,124 / 전체 1,328 정리, 0 sorry)**, **30개 TLA+ 모델(65 설정)**, **34개 `$0` Sim-Lab 시나리오**, **3,947개 UI 키 × 14개 언어**, **62개 핸드북**, **129개 FAQ**로 검증되었습니다([docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)).
- **롤아웃 및 보안 수정 (`v2.19.1`):** `cns/topology.yaml`에서 `owner` `@all` 브로드캐스트 허용, 유지보수 `HOLD`의 `ERR_SHARED_RUNTIME_BUSY` 오탐 제거, `cns doctor --fix-stale-versions` 추가, `gitleaks` 엔트로피 오탐 제거를 포함합니다([`CHANGELOG.md#2191--2026-12-31`](../../CHANGELOG.md#2191--2026-12-31)).

### `v2.19.0` 하이라이트

- **중립적 멀티 리포 자기조직화 및 사전 라우팅 (`v2.19.0`):** 단일 저장소는 오버헤드가 없습니다. 다중 저장소 환경에서는 비공개 로컬 레지스트리(`cns portfolio presence`), 공유 런타임 업그레이드 잠금 보호, 비중복 코디네이터 슬롯, 파일 수정 전 결정론적 `cns ambient route-check` 판정을 제공합니다([자기조직화·훅·통합 어텐션 핸드북](../../docs/handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)).
- **범용 세션 제목, 업그레이드 안전 규칙 및 선언적 훅 (`v2.19.0`):** 살균·루프백 전용 `cns session title`로 13개 클라이언트의 제목과 프레즌스를 동기화하고, `.cns/rules/*.md` 규칙을 `--upgrade` 및 `doctor --fix`에서도 그대로 보존하며, `cns/cns_hooks.yaml`로 6개 수명 주기 이벤트를 fail-closed 게이트 아래 연결합니다([자기조직화·훅·통합 어텐션 핸드북](../../docs/handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)).
- **통합 오너 어텐션 허브 및 즉시 검색 설정 (`v2.19.0`):** 5가지 소유자 확인 큐를 `cns attention`, 읽기 전용 `cns_attention_summary`(`core=20` 고정, 총 `96` MCP 도구), 단일 대시보드 드로어로 통합했습니다. 설정 모달은 `<30ms` 내 즉시 열리며 탭 간 검색, 섹션 이동, 접이식 아코디언, 안전한 채팅 딥링크, 컴팩트 스트림 필터, 활성 전용 센티넬, 승격된 모듈 탭을 제공합니다 — **127개 Lean 4 모듈(공개 1,091 / 전체 1,295 정리, 0 sorry)**, **28개 TLA+ 모델(61 설정)**, **30개 `$0` Sim-Lab 시나리오**, **3,820개 UI 키 × 14개 언어**, **59개 핸드북**, **128개 FAQ**로 검증되었습니다([docs/VERIFICATION.md](../../docs/VERIFICATION.md) · [`CHANGELOG.md#2190--2026-12-31`](../../CHANGELOG.md#2190--2026-12-31)).

### `v2.18.0` 하이라이트

- **무비용 스케일·워크로드 어드바이저 (`v2.18.0`):** 오프라인 읽기 전용 임계값 감지를 통해 동시성·백로그 큐·로컬 추론 엔드포인트가 임계값을 넘을 때만 `cns hints`, `cns next`, 정보 레벨 `DOC-25` 및 비어 있으면 숨겨지는 개요 배너로 해제 가능한 권장 사항을 안내합니다. 솔로 저장소에서는 노이즈와 네트워크 호출이 전혀 없습니다 ([마이크로 스웜·토폴로지 및 캐시 친화성 핸드북](../../docs/handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md) · [`CHANGELOG.md#2180--2026-12-30`](../../CHANGELOG.md#2180--2026-12-30)).
- **옵트인 Autopilot 마이크로 스웜 라우팅 및 Hub v1.3 미러 (`v2.18.0`):** 기본 비활성·`$0` 드라이런·킬 스위치 선점·단일 사용 승인·원자적 예산 예약·무조건 격리(변경 권한 없음)로 대량 분류와 루브릭 단계를 라우팅하며, `cns join --hub`에서 선택적 토폴로지 프리셋과 참고용 루브릭(Cred 영향 없음)을 미러링합니다 ([`CHANGELOG.md#2180--2026-12-30`](../../CHANGELOG.md#2180--2026-12-30)).
- **Plugin SPI `v1.4`, 리액티브 보드 서블루프 및 미읽음 HOLD 차단 (`v2.18.0`):** 전역 설치를 Python `>=3.10`에 고정하고, 탭 훅 읽기 전용 컨텍스트 전달·POST CSRF 강제 잠금·도메인 분리 토큰 포트폴리오 탭·정제된 진단 정보를 추가했습니다. 보드 감시를 라이브 하트비트 및 `shell=False` 훅 기반 서브초 OS 파일 이벤트로 업그레이드하고, 미읽음 HOLD 시 푸시 전 검사를 차단(종료 코드 `12`)합니다 — **`123`개 Lean 4 모듈(`1,058` 공개 / `1,262` 전체 정리, `0 sorry`)**, **`26`개 TLA+ 모델(`57` 구성)**, **`27`개 `$0` Sim-Lab 시나리오**, **`3,771`개 UI 키 × `14`개 언어**, **`58`개 핸드북**으로 검증되었습니다 ([Plugin SPI 핸드북](../../docs/handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [docs/VERIFICATION.md](../../docs/VERIFICATION.md)).

### 최근 릴리스

- **마이크로 스웜, 토폴로지, 캐시 친화성 및 네이티브 Herdr v2 (`v2.17.0`):** 드라이런 우선 소형 모델 버스트 및 무조건 `<untrusted_micro_swarm>` 격리(`cns micro-swarm`), 선언적 YAML 통신 토폴로지(`cns topology`), DNS 리바인딩 IP 고정 기반 Jump Consistent Hash KV 프리픽스 캐시 친화성(`cns models pool`), 네이티브 Herdr v2 콕핏 모드, 핸드북 `#57`/`#58`, `ProfileDeniedError` 안내 및 솔로 TTY 소유자 재봉인을 추가했습니다 ([`CHANGELOG.md#2170--2026-12-30`](../../CHANGELOG.md#2170--2026-12-30)).

- **적응형 인텔리전스, 자가 최적화 오케스트레이션, 클라우드 포드 자동 복구 및 암호화 레플리카 동기화(`v2.14.0`):** 모델 독립형 `effort` 제어, `7`개 도구 `primitives` 프로필, `cns mcp setup`, `cns ship-check`, `cns epic split`, `cns pod recover`, `cns replica`, 제로-백-엣지 Cortex, `STALE_CONTRACT` 사전 퇴출, `112`개 Lean 4 모듈(`994` 공개 정리), `22`개 TLA+ 모델(`49/49` 구성), `$0.00` 적응형 Sim-Lab 및 핸드북 `#56`([적응형 오케스트레이션 핸드북](../../docs/handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [`CHANGELOG.md#2140--2026-12-28`](../../CHANGELOG.md#2140--2026-12-28)).

- **미션 렌즈, 블라인드 리뷰, 액션 정책, A2A 브리지 및 포드 자동화(`v2.13.0`):** 해 프런티어 엔진 및 미션 렌즈(`cns frontier`), 추론 제거 블라인드 리뷰, 일회용 승인 토큰을 포함한 기본 거부 `cns/action_policy.yaml`, 루프백 자격 증명 게이트웨이, 루프백 A2A 브리지, 멀티 랩 구성, 4단계 `cns storage relocate`, 목적 설정 마법사 및 포드 라이프사이클 자동화를 추가했습니다([미션 렌즈 핸드북](../../docs/handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md) · [블라인드 리뷰 및 액션 정책 핸드북](../../docs/handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md) · [`CHANGELOG.md#2130--2026-12-27`](../../CHANGELOG.md#2130--2026-12-27)).

- **하이퍼스케일 코어(`1 → 10,000+` 에이전트), Shared Cortex, 투기적 병합 트레인 및 Hub `v1.2.0`(`v2.12.0`):** Tier 0(`git_plain`)을 오버헤드 제로로 유지하면서 Tier 1(`git_indexed`, 풀링 3-DB WAL, Segment Radix Trie 리스, Shared Cortex 블랙보드, `O(log B)` `cns merge-train`)과 Tier 2(`federated_refs`, 멀티 포드 `reftable` 미러, 플릿 히트맵)를 여는 `11`개 모듈을 제공하며, 실시간 3-컨테이너 Git 2.47.3 Docker E2E 및 `$0.00` `cns sim-scale` 검증을 마쳤습니다. 아울러 Hub `v1.2.0` 64-PR Merkle 히트(API 호출 `128×` 절감), 2-of-3 정족수 및 `$200/월` 지출 가드레일을 결합합니다([하이퍼스케일 스웜 핸드북](../../docs/handbooks/HYPERSCALE_SWARMS_HANDBOOK.md) · [`CHANGELOG.md#2120--2026-12-27`](../../CHANGELOG.md#2120--2026-12-27)).

- **무손실 우선순위 보드 롤오버, 에픽 채널 라우팅 및 확장성 강화(`v2.10.1`):** 미확인 중요·지시·에스컬레이션·소유자·`needs_human` 메시지를 롤오버 누락에서 보호하고, `--to-epic`을 `epic:` 채널로 라우팅하며, `O(M+S)` 커서 스캔과 stat 게이트 워처, 24시간 TTL 환경 충돌 정리, `/api/board/archive` 스트리밍, 옵트인 `--allocate-ports`, `O(tokens)` 프라이버시 매처를 추가했습니다([`CHANGELOG.md#2101--2026-12-26`](../../CHANGELOG.md#2101--2026-12-26)).
- **SwarmCNS™ Hub 프로토콜, `cns hub` CLI, OIDC 증명 및 6개 Hub 증명(`v2.10.0`):** 옵트인 `cns/hub.yaml`, SSRF 고정 `cns hub` CLI, Apache-2.0 OIDC + Sigstore 리포터(`actions/cns-hub-report/`), 6개 Lean 4 Hub 증명, `CnsHubCredLedger.tla`, 강화된 Lean 메타프로그래밍 감사, 정확 태그 `scripts/install.py --ref` / `--released`, 14개 언어 Hub/About/Support 링크 및 핸드북 `#51`로 공개 저장소를 **[hub.swarmcns.ai](https://hub.swarmcns.ai)**에 연결합니다([`CHANGELOG.md#2100--2026-12-26`](../../CHANGELOG.md#2100--2026-12-26)).
- **깔끔한 백로그 대조(`v2.9.1`), 워크트리 레이스 모드 및 Herdr 팩(`v2.9.0`):** 오탐 완료 백로그 경고를 제거하고, 비중복 로컬호스트 포트 기반 Best-of-N `cns worktree race`, 읽기 전용 검증기, `refs/cns-backups/*` 스냅샷, 오프라인 `cns merge-audit`, 경량 `Apache-2.0` Herdr 플러그인, 500ms 미만 점진적 대시보드를 추가했습니다([워크트리 레이스 및 Herdr 핸드북](../../docs/handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md) · [`CHANGELOG.md#290--2026-12-25`](../../CHANGELOG.md#290--2026-12-25)).
- **HiDPI 헵 캔버스(`v2.8.1`), Thin-Repo 기본값 및 제로-diff `cns join`(`v2.8.0`):** 에픽 매크로 보기와 운영자 인사이트를 갖춘 부드러운 HiDPI 2D Canvas **그래프 → 헵 기억 그래프**, 자동 `refs/cns/*` 동기화·포크 읽기 전용 폴백을 갖춘 `<80`줄 벤더링 Python 제로 Thin-Repo 기본값, 동의 우선 제로-diff `cns join`([Thin-Repo 및 스웜 합류 핸드북](../../docs/handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [`CHANGELOG.md#280--2026-12-25`](../../CHANGELOG.md#280--2026-12-25)).
- **클라우드 에이전트, 듀얼 리드 마이그레이션, 헵 백필 및 기반(`v2.4.0`–`v2.7.6`):** 7개 클라우드 플랫폼 턴키 어댑터(`cns cloud init`, 14도구 `cloud_worker` MCP), 안전한 레거시 마이그레이션, 자동 센티넬 정리, 직접 헵 강화+백필, 플러그형 스토리지 백엔드, 업스트림 드리프트 레이더, 프리플라이트 일관성 게이트, 스웜 체인, 앰비언트 감지 및 OpenAPI 라우팅([`CHANGELOG.md#270--2026-12-21`](../../CHANGELOG.md#270--2026-12-21)).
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

1. **Antigravity** — SwarmCNS `v0.1`부터 `v2.14.0`까지 주 빌더이자 멀티 에이전트 메타스웜 오케스트레이터로서 Git 네이티브 핵심 CLI, MCP 서버, 로컬 대시보드, 선택 모듈, 정형 검증 스위트를 주도.
2. **Claude Code** — 크로스 IDE 공동 개발, 선택형 Theory & Reasoning 모듈 기여, 멀티 세션 테스트.
3. **Codex** — 크로스 IDE 조율 테스트, CLI 개선, 코드 리뷰.
4. **Grok Build (구 Cursor)** — 크로스 IDE 조율 테스트, 워크스페이스 통합, UI 개선.

### 기여, 보안 및 커뮤니티

- **기여 및 보안 제보:** Pull Request는 **[CONTRIBUTING.md](../../CONTRIBUTING.md)** 및 **[CLA.md](../../CLA.md)**에 따라 환영합니다. 보안 이슈나 비공개 지원 요청은 **[support@swarmcns.ai](mailto:support@swarmcns.ai)**로 보내주세요 ([SECURITY.md](../../SECURITY.md)).
- **SwarmCNS™ 후원:** SwarmCNS와 SwarmCNS Hub는 무료 오픈 인프라입니다. **[GitHub Sponsors (`swarmcns`)](https://github.com/sponsors/swarmcns)** 또는 **USDT (Ethereum / ERC-20)** 주소 `0x1F88D5A54668e69e4Bebf6F8bE531e63432CEB90`로 개발 및 호스팅을 후원할 수 있습니다([QR 및 상세 정보](https://hub.swarmcns.ai/about#support)).
- **Star, 등록 및 토론:** **[이 저장소에 Star 누르기](https://github.com/swarmcns/swarmcns)** · **[SwarmCNS Hub 둘러보기](https://hub.swarmcns.ai)** · **[updates.swarmcns.ai 등록](https://updates.swarmcns.ai)** · **[GitHub Discussions 참여](https://github.com/swarmcns/swarmcns/discussions)**.
