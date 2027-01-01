<!-- cns-i18n-source: CAPABILITIES.md -->
<!-- cns-i18n-source-sha256: 6c1062f95e47d616ac972594d8a76a09776e3494af8ac05f5a78bbfe5e44330b -->
# SwarmCNS™ 기능 디렉터리

> **🌐 프런트도어 언어 (8개):** 🇺🇸 [English](../CAPABILITIES.md) · 🇨🇳 [简体中文](./CAPABILITIES.zh-CN.md) · 🇯🇵 [日本語](./CAPABILITIES.ja.md) · 🇰🇷 **한국어** · 🇪🇸 [Español](./CAPABILITIES.es.md) · 🇧🇷 [Português](./CAPABILITIES.pt-BR.md) · 🇩🇪 [Deutsch](./CAPABILITIES.de.md) · 🇫🇷 [Français](./CAPABILITIES.fr.md)
>
> *이 8개 페이지는 다국어 기능 디렉터리입니다. 대화형 **SwarmCNS 대시보드 UI**는 **설정 → 언어**에서 **14개 언어**(아랍어·히브리어 RTL 포함)를 지원합니다.*

SwarmCNS™의 기본 구성은 가볍습니다. 순수 Git 파일과 원자적 작업 잠금만 사용하며 클라우드 서버나 데몬이 필요하지 않습니다. 아래의 모든 고급 워크플로, 확장 계층, 전문 도메인 모듈은 선택형(opt-in)이므로 팀에 필요한 깊이만 활성화할 수 있습니다.

[README](../../README.md) 또는 [빠른 시작](../../QUICKSTART.md)으로 시작하고, 핵심 용어는 [용어집](../VOCABULARY.md)에서, 자주 묻는 질문은 [FAQ (129 문답)](../FAQ.md)에서 확인하세요.

## 목차

1. [운영 모드 빠른 라우터](#운영-모드-빠른-라우터)
2. [도메인 1 — 시작하기 및 일상 컨텍스트](#도메인-1--시작하기-및-일상-컨텍스트)
3. [도메인 2 — 멀티 에이전트 스웜, 워크트리 및 팀 동기화](#도메인-2--멀티-에이전트-스웜-워크트리-및-팀-동기화)
4. [도메인 3 — 공유 기억, 지식 및 문제 발견](#도메인-3--공유-기억-지식-및-문제-발견)
5. [도메인 4 — 오케스트레이션, 자율성 및 거버넌스](#도메인-4--오케스트레이션-자율성-및-거버넌스)
6. [도메인 5 — 검증, 신뢰, 보안 및 개인정보 보호](#도메인-5--검증-신뢰-보안-및-개인정보-보호)
7. [도메인 6 — 가시성, FinOps 및 인간 감독](#도메인-6--가시성-finops-및-인간-감독)
8. [도메인 7 — 확장성, 스토리지, 배포 및 확장 기능](#도메인-7--확장성-스토리지-배포-및-확장-기능)
9. [도메인 8 — 연동, 생태계 및 운영](#도메인-8--연동-생태계-및-운영)
10. [도메인 9 — 과학 연구, AutoResearch 및 Lean 4 증명 스웜](#도메인-9--과학-연구-autoresearch-및-lean-4-증명-스웜)
11. [핵심 레퍼런스 및 거버넌스](#핵심-레퍼런스-및-거버넌스)

---

## 운영 모드 빠른 라우터

| 운영 모드 | 대표 구성 | 대상 | 여기서 시작 |
| :--- | :--- | :--- | :--- |
| **1. 단독 로컬** | 노트북 1대, IDE 1개 | 개인 개발자 | [도메인 1](#도메인-1--시작하기-및-일상-컨텍스트) · [도메인 3](#도메인-3--공유-기억-지식-및-문제-발견) · [도메인 6](#도메인-6--가시성-finops-및-인간-감독) |
| **2. 단일 기기 멀티 IDE** | 저장소 1개에서 병렬 채팅·IDE | 파워 유저·테크 리드 | [도메인 2](#도메인-2--멀티-에이전트-스웜-워크트리-및-팀-동기화) · [도메인 4](#도메인-4--오케스트레이션-자율성-및-거버넌스) · [도메인 5](#도메인-5--검증-신뢰-보안-및-개인정보-보호) |
| **3. 멀티 기기 및 분산 팀** | Git 기반 팀원·기기 협업 | 엔지니어링 스쿼드·OSS 팀 | [도메인 2](#도메인-2--멀티-에이전트-스웜-워크트리-및-팀-동기화) · [도메인 5](#도메인-5--검증-신뢰-보안-및-개인정보-보호) · [도메인 8](#도메인-8--연동-생태계-및-운영) |
| **4. 원격 24/7 및 엔터프라이즈 클라우드** | CI, Kubernetes 및 커스텀 타깃 | 규제 조직·플랫폼 팀 | [도메인 7](#도메인-7--확장성-스토리지-배포-및-확장-기능) · [도메인 8](#도메인-8--연동-생태계-및-운영) · [도메인 9](#도메인-9--과학-연구-autoresearch-및-lean-4-증명-스웜) |

> **엔터프라이즈 및 조달 요약**
>
> - **기본 로컬 우선:** 기본 상태에서 외부 네트워크 호출, 클라우드 서버, 필수 데이터베이스, 필수 API 키가 전혀 없습니다.
> - **Fair Source 및 사내 무료 사용:** 코어는 `FSL-1.1-Apache-2.0`(2년 후 `Apache-2.0` 자동 전환)이며, IDE 플러그인·CI Actions·템플릿은 `Apache-2.0`입니다([라이선스](../LICENSING.md)).
> - **플랫폼 지원:** macOS와 Linux를 기본 지원하며, Windows는 CLI 및 작업 스케줄러 백그라운드 워크플로를 지원합니다.
> - **상용 라이선스 및 보안 문의:** OEM/호스팅 라이선스나 비공개 보안 제보는 [support@swarmcns.ai](mailto:support@swarmcns.ai)로 연락하세요([보안 정책](../../SECURITY.md)).

[↑ 맨 위로](#목차)

---

## 도메인 1 — 시작하기 및 일상 컨텍스트

- **최소 저장소 설정 및 무위험 체험:** 벤더링된 Python 없이 작은 선언적 파일 4개만으로 모든 Git 저장소를 연결하거나, 실제 프로젝트에 흔적을 남기지 않는 일회용 폴더에서 체험해 보세요. → [설치 가이드](../INSTALLATION.md) · [Thin-Repo 및 스웜 합류 핸드북](../handbooks/THIN_REPO_AND_SWARM_JOIN_HANDBOOK.md) · [60초 일회용 체험 프롬프트](../../instructions/DISPOSABLE_60S_TRIAL_PROMPT.md) · [시작하기 프롬프트](../../instructions/GET_STARTED_PROMPT.md) · [드라이 런 프롬프트](../../instructions/DRY_RUN_PROMPT.md)
- **기존 저장소 도입 및 일상 습관:** 기존 문서나 로드맵 이름을 바꾸지 않고 활성 코드베이스에 도입할 수 있으며, 검증된 스코핑·개인정보·리뷰 체크리스트를 제공합니다. → [기존 저장소 도입 핸드북](../handbooks/ADOPTING_EXISTING_REPO_HANDBOOK.md) · [모범 사례 핸드북](../handbooks/CNS_BEST_PRACTICES_HANDBOOK.md) · [사용자 가이드](../USER_GUIDE.md)
- **즉시 맥락 복원(Human Recap) 및 위험 표시 의사결정 브리프:** 간결한 5개 섹션 브리프로 15초 안에 프로젝트 맥락을 다시 불러오고, 민감한 오너 결정에 영향 범위 표시를 붙이며, 빠른 로컬 세션 간 검색을 지원합니다. → [Human Recap 및 Anti-YOLO 브리프 핸드북](../handbooks/HUMAN_RECAP_AND_ANTI_YOLO_BRIEFS_HANDBOOK.md)
- **엔드투엔드 스타터 레시피:** 빠른 설정, 병렬 워크트리, 실패 롤백, PR 증빙 검사, 빌드 리플레이를 결합한 실전 워크플로를 따라 할 수 있습니다. → [파워 워크플로 핸드북](../handbooks/POWER_WORKFLOWS_HANDBOOK.md)

[↑ 맨 위로](#목차)

---

## 도메인 2 — 멀티 에이전트 스웜, 워크트리 및 팀 동기화

- **한 기기에서 멀티 IDE 팀 운영:** 원자적 파일 소유 잠금, 실시간 인수인계 보드, 정체 감지로 Claude Code, Codex, Antigravity, Cursor, Gemini CLI를 동시 조율합니다. → [로컬 Metaswarm 핸드북](../handbooks/LOCAL_METASWARM_HANDBOOK.md)
- **연결된 Git 워크트리 및 실패 롤백 노트:** 병렬 브랜치를 연결된 워크트리에 깔끔하게 격리하고, 이력을 잃지 않고 실패한 시도를 되돌리며, 이후 에이전트가 막다른 길을 피하도록 구조화된 메모를 남깁니다. → [워크트리 및 되감기 핸드북](../handbooks/WORKTREE_AND_REWIND_HANDBOOK.md)
- **Best-of-N 워크트리 경쟁 및 병합 안전성:** 하나의 스냅샷에서 격리된 로컬 포트로 여러 후보 구현을 경쟁 실행하고, 병합 결과의 숨은 회귀를 감사하며, Herdr와 연동합니다. → [워크트리 레이스 및 Herdr 핸드북](../handbooks/WORKTREE_RACE_AND_HERDR_HANDBOOK.md)
- **멀티 기기 동기화 및 분산 팀 관리:** 중앙 서버 없이 숨김 Git ref로 보드와 잠금을 동기화하고, 만료되는 초대 링크로 팀원을 추가하며, PII 없는 진행 포털을 게시합니다. → [멀티유저 Metaswarm 관리 핸드북](../handbooks/MULTI_USER_METASWARM_ADMIN_HANDBOOK.md) · [커뮤니티 스웜 포털 핸드북](../handbooks/COMMUNITY_SWARM_PORTAL_HANDBOOK.md)
- **프로그램 및 멀티 저장소 감독:** 동시 실행되거나 연쇄 연결된 스웜을 총괄하고, 팀 전반에 단조로운 안전 상한을 강제하며, 런타임 충돌 없이 멀티 저장소 플릿을 조율합니다. → [프로그램 오케스트레이터 핸드북](../handbooks/PROGRAM_ORCHESTRATOR_HANDBOOK.md) · [마스터 오케스트레이터 핸드북](../handbooks/METASWARM_MASTER_ORCHESTRATOR_HANDBOOK.md) · [자기조직화·훅·어텐션 핸드북](../handbooks/SELF_ORG_HOOKS_AND_ATTENTION_HANDBOOK.md)

[↑ 맨 위로](#목차)

---

## 도메인 3 — 공유 기억, 지식 및 문제 발견

- **Git 네이티브 지식 팩토리:** 팀 스킬, 도메인 노트, 거버넌스 결정을 해당 코드와 연결된 버전 관리 Markdown에 저장하고, 비파괴적 최신성 알림을 제공합니다. → [지식 팩토리 핸드북](../handbooks/KNOWLEDGE_FACTORY_HANDBOOK.md) · [지식 베이스 및 비코드 핸드북](../handbooks/KNOWLEDGE_BASE_AND_NON_CODE_HANDBOOK.md)
- **하이브리드 로컬 리콜 및 반응형 트리거:** 개인정보가 분리된 그래프 리콜로 과거 결정, 완료 카드, 세션을 로컬 검색하고, 비용 0원 웨이크 트리거를 평가하며, 베이크오프 스코어카드로 역할 구성을 비교합니다. → [리콜·트리거·베이크오프 핸드북](../handbooks/RECALL_TRIGGERS_AND_BAKEOFF_HANDBOOK.md)
- **돌파구 발견 및 구조화된 설계 리뷰:** 발산적 아이디어 생성, 반례 탐색, 다중 비평가 설계 리뷰로 교착 상태를 해결하며 UI, API, 시스템 재설계에 맞춘 워크플로를 제공합니다. → [돌파구 발견 핸드북](../handbooks/BREAKTHROUGH_DISCOVERY_HANDBOOK.md) · [엄밀한 설계 방법론 핸드북](../handbooks/RIGOROUS_DESIGN_METHODOLOGY_HANDBOOK.md)

[↑ 맨 위로](#목차)

---

## 도메인 4 — 오케스트레이션, 자율성 및 거버넌스

- **조합 가능한 워크플로, 팀, 페르소나 및 리뷰 패널:** 가벼운 코어 위에 읽기 전용 전문가 페르소나, 인간 좌석이 포함된 명명된 에이전트 팀, 다중 라운드 변증법 패널, 순수 YAML 워크플로를 쌓을 수 있습니다. → [워크플로·팀·페르소나·패널 핸드북](../handbooks/WORKFLOWS_TEAMS_PERSONAS_AND_PANELS_HANDBOOK.md) · [템플릿·블루프린트·덱 핸드북](../handbooks/TEMPLATES_BLUEPRINTS_AND_DECKS_HANDBOOK.md)
- **Autopilot, 안전 커널 및 인간 소유 AI 헌법:** 인간이 소유한 헌법, 예산 페이싱, 반응형 리플렉스, 인과적 의사결정 롤백, 5초 킬 스위치의 보호 아래 단독 수동 모드에서 경계가 지정된 다중 웨이브 자동화로 안전하게 전환합니다. → [자율 프로젝트 수명주기 핸드북](../handbooks/AUTONOMOUS_PROJECT_LIFECYCLE_HANDBOOK.md) · [Autopilot·리플렉스·ACP 핸드북](../handbooks/AUTOPILOT_REFLEX_AND_ACP_HANDBOOK.md)
- **적응형 오케스트레이션 및 경량 에이전트 버스트:** 노력과 절차의 무게를 자동 조정하고, 비신뢰 격리 태그 아래 드라이 런 우선 소형 모델 버스트를 실행하며, YAML 토폴로지로 혼잡한 보드를 제어하고 로컬 KV 캐시를 유지합니다. → [적응형 오케스트레이션 및 메타인지 핸드북](../handbooks/ADAPTIVE_ORCHESTRATION_AND_METACOGNITION_HANDBOOK.md) · [마이크로 스웜·토폴로지·캐시 친화성 핸드북](../handbooks/MICRO_SWARMS_TOPOLOGY_AND_CACHE_AFFINITY_HANDBOOK.md)
- **보정된 의사결정 및 규칙 위생 검사:** 결정론적 하드 게이트와 선택형 무출력 토큰 시맨틱 검사(섀도 모드)를 결합하고, 에이전트 충돌 전에 저장소 및 개인 규칙의 우선순위 충돌을 사전 검사합니다. → [보정된 의사결정 SPI 핸드북](../handbooks/CALIBRATED_DECISIONS_SPI_HANDBOOK.md) · [규칙 및 충돌 린터 핸드북](../handbooks/RULES_AND_CONFLICT_LINTER_HANDBOOK.md)

[↑ 맨 위로](#목차)

---

## 도메인 5 — 검증, 신뢰, 보안 및 개인정보 보호

- **암호학적 PR 증빙 및 교차 모델 검증:** 완료된 작업을 소유 파일에 묶인 SHA-256 테스트 영수증과 연결해 미검증 PR을 CI에서 차단하며, 독립 모델 패밀리를 요구해 모델이 스스로 자신의 편집을 채점하지 못하게 합니다. → [PR 증빙 패킷 및 신뢰 핸드북](../handbooks/PR_PROOF_PACKETS_AND_TRUST_HANDBOOK.md) · [교차 모델 검증 및 회의론자 핸드북](../handbooks/CROSS_MODEL_VERIFICATION_AND_SKEPTIC_HANDBOOK.md)
- **블라인드 리뷰, 작업 승인 및 자격 증명 격리:** 리뷰 중 앵커링 서술을 제거하고, 민감한 작업을 기본 거부·1회용 승인 뒤에 두며, API 자격 증명을 루프백 프록시에 격리합니다. → [블라인드 리뷰 및 작업 정책 핸드북](../handbooks/BLIND_REVIEW_AND_ACTION_POLICY_HANDBOOK.md)
- **품질 게이트, 원격 임대 및 포크 안전성:** 선택형 계획 및 QA 게이트, 격리된 읽기 전용 리뷰어 샌드박스, 기기 간 Git 임대, 외부 기여자를 위한 안전한 워크플로를 추가합니다. → [품질 게이트·원격 임대·포크 모드 핸드북](../handbooks/QUALITY_GATES_REMOTE_LEASES_AND_FORK_MODE_HANDBOOK.md)
- **형식 검증 보증 및 보안 모델:** 핵심 잠금, 개인정보, 예산, 라우팅 불변 조건을 실제 코드에서 추출한 132개 Lean 4 증명 모듈, 30개 TLA+ 동시성 모델, 정적 CI 래칫, 명확한 권한 경계로 뒷받침합니다. → [형식 검증 핸드북](../handbooks/FORMAL_VERIFICATION_HANDBOOK.md) · [검증 및 증명](../VERIFICATION.md) · [보안 모델](../../SECURITY.md) · [에이전트 권한](../AGENT_PERMISSIONS.md)

[↑ 맨 위로](#목차)

---

## 도메인 6 — 가시성, FinOps 및 인간 감독

- **제로 CDN 14개 언어 대시보드 및 미션 렌즈:** 로컬 브라우저에서 실시간 진행 맵, 의존성/지식 그래프, 아랍어·히브리어 RTL 지원, 증명/실험 전용 도메인 렌즈로 작업을 감독합니다. → [대시보드 투어](../DASHBOARD_TOUR.md) · [미션 렌즈 및 뷰 플러그인 핸드북](../handbooks/MISSION_LENSES_AND_VIEW_PLUGINS_HANDBOOK.md)
- **터미널 제어실 및 실증적 FinOps:** 터미널에서 활성 플릿을 모니터링하고, 제공자별 검증 카드당 실제 비용을 추적하며, 캐시 적중률을 비교하고, 엄격한 USD 상한으로 12개 모델 제공자에 작업을 라우팅합니다. → [터미널 제어실 및 FinOps 핸드북](../handbooks/TERMINAL_CONTROL_ROOM_AND_FINOPS_HANDBOOK.md) · [모델 라우팅 및 API 키 핸드북](../handbooks/MODEL_ROUTING_AND_API_KEYS_HANDBOOK.md)
- **데모 쇼케이스, 충돌 랩 및 무비용 테스트 랩:** 16개 에픽으로 구성된 사실적 합성 프로젝트를 살펴보고, 멀티 프로세스 클레임 충돌 스트레스 테스트를 실행하며, 35개 결정론적 오프라인 시나리오를 토큰 비용 0원으로 검증합니다. → [데모 및 충돌 랩 핸드북](../handbooks/DEMO_AND_COLLISION_LAB_HANDBOOK.md) · [고급 테스트 랩](../../examples/advanced-test-lab/README.md)

[↑ 맨 위로](#목차)

---

## 도메인 7 — 확장성, 스토리지, 배포 및 확장 기능

- **점진적 확장 (1 → 10,000+ 에이전트):** 데몬 오버헤드가 없는 순수 Git Markdown에서 시작해, 색인화된 로컬 풀, 공유 메모리 블랙보드, 투기적 병합 트레인, 연합형 멀티 Pod 미러로 선택적으로 확장합니다. → [하이퍼스케일 스웜 핸드북](../handbooks/HYPERSCALE_SWARMS_HANDBOOK.md)
- **플러그형 스토리지 및 멀티 사일로 격리:** 동반 Git 저장소를 마운트하거나 로컬 SQLite 또는 커스텀 스토리지 백엔드를 연결하면서도 CLI, UI, 검색, MCP 전반에서 공개/비공개 범위를 엄격히 격리합니다. → [스토리지 기반 SPI 핸드북](../handbooks/STORAGE_SUBSTRATE_SPI_HANDBOOK.md)
- **클라우드 워커, 샌드박스 및 OS 백그라운드 서비스:** 강화된 OCI 컨테이너 안에서 원격 코딩 에이전트와 탄력적 Docker·GPU 워커를 실행하고, macOS, Linux, Windows용 선택형 OS 백그라운드 서비스를 활성화합니다. → [클라우드 워커 및 샌드박스 핸드북](../handbooks/CLOUD_WORKERS_AND_SANDBOX_HANDBOOK.md) · [백그라운드 서비스 및 자동 시작 핸드북](../handbooks/BACKGROUND_SERVICES_AND_AUTOSTART_HANDBOOK.md)
- **이식 가능한 Kubernetes 및 플러그형 배포 대상:** 읽기 전용 시크릿 마운트와 함께 단일 네임스페이스로 표준 Kubernetes 클러스터에 배포하거나, Docker, Railway, Fly.io, Modal, E2B, Cloudflare용 간결한 어댑터를 작성할 수 있습니다. → [DeployTarget SPI](../DEPLOY_TARGET_SPI.md) · [Kubernetes 이식 가능 배포 핸드북](../handbooks/KUBERNETES_PORTABLE_DEPLOYMENT_HANDBOOK.md)
- **커스텀 모듈 및 외부 플러그인:** 선택형 도메인 모듈이나 설치형 Python 엔트리 포인트 플러그인(Plugin SPI 1.5)으로 코어 수정 없이 CLI 명령, 범위 제한 MCP 도구, 대시보드 탭을 추가합니다. → [Plugin SPI 및 외부 확장 핸드북](../handbooks/PLUGIN_SPI_AND_EXTERNAL_EXTENSIONS_HANDBOOK.md) · [커스텀 모듈 개발 핸드북](../handbooks/CUSTOM_MODULES_DEVELOPMENT_HANDBOOK.md) · [선택형 모듈 개요](../../modules/README.md)

[↑ 맨 위로](#목차)

---

## 도메인 8 — 연동, 생태계 및 운영

- **MCP, A2A, ACP 및 공식 IDE 플러그인:** 8개 최소 권한 프로필의 97개 MCP 도구, 루프백 A2A, ACP, 19개 온디맨드 스킬을 담은 비충돌 IDE 플러그인으로 16개 이상의 코딩 클라이언트와 9개 에이전트 프레임워크를 연결합니다. → [비서실장 MCP 핸드북](../handbooks/CHIEF_OF_STAFF_MCP_HANDBOOK.md) · [A2A 및 범용 에이전트 상호운용 핸드북](../handbooks/A2A_AND_UNIVERSAL_AGENT_INTEROP_HANDBOOK.md) · [IDE 플러그인 및 GitHub 브리지 핸드북](../handbooks/IDE_PLUGINS_AND_GITHUB_BRIDGE_HANDBOOK.md) · [에이전트 프레임워크 어댑터](../../examples/integrations/agent-frameworks/README.md)
- **SwarmCNS Hub 및 오픈 스웜 듀얼:** 공개 협업 스웜을 게시하거나 합류하고, 검증된 Swarm Duels에서 봇을 벤치마크하며, 포크 안전한 OIDC와 Sigstore 증명으로만 순위를 보고합니다. → [SwarmCNS Hub 및 듀얼 핸드북](../handbooks/SWARMCNS_HUB_AND_DUELS_HANDBOOK.md)
- **트래커, 웹훅, 격리 인테이크 및 드리프트 모니터링:** Jira, Linear, Trello, Notion 또는 관측성 내보내기에서 필터링된 티켓을 가져오고, 서명된 아웃바운드 알림을 보내며, 이메일·소셜 유입을 격리하고, 업스트림 CLI·SDK 변경을 노이즈 없이 추적합니다. → [트래커 및 CRM 브리지 핸드북](../handbooks/TRACKER_AND_CRM_BRIDGE_HANDBOOK.md) · [웹훅 및 자동화 브리지 핸드북](../handbooks/WEBHOOKS_AND_AUTOMATION_BRIDGES_HANDBOOK.md) · [받은편지함 분류 및 이메일 브리지 핸드북](../handbooks/INBOX_TRIAGE_AND_EMAIL_BRIDGE_HANDBOOK.md) · [업스트림 드리프트 레이더 핸드북](../handbooks/UPSTREAM_DRIFT_RADAR_AND_AUTO_MAINTENANCE_HANDBOOK.md)
- **릴리스, SRE 장애 대응, 프로파일링 및 지원 운영:** 릴리스 플레이북과 비난 없는 사후 회고를 표준화하고, 읽기 전용 SRE 점검을 수행하며, 코드 재작성 전에 핫 패스를 프로파일링하고, 공개/비공개 2계층 지원 큐를 운영합니다. → [릴리스 및 포스트모템 핸드북](../handbooks/RELEASES_AND_POSTMORTEMS_HANDBOOK.md) · [릴리스 플레이북](../RELEASE_PLAYBOOK.md) · [SRE 및 장애 운영 핸드북](../handbooks/SRE_AND_INCIDENT_OPS_HANDBOOK.md) · [장애 및 복구 런북](../handbooks/INCIDENT_AND_RECOVERY_RUNBOOK.md) · [핫 패스 프로파일링 및 가속 핸드북](../handbooks/HOT_PATH_PROFILING_AND_SPEEDUP_HANDBOOK.md) · [커뮤니티 지원 제어 평면 핸드북](../handbooks/COMMUNITY_SUPPORT_CONTROL_PLANE_HANDBOOK.md)
- **비즈니스 운영, 봇 플릿 및 비코드 팀:** 엄격한 PII·경계 제어가 적용된 비공개 Git 저장소에서 CRM 파이프라인, 파트너 아웃리치, 자율 봇 플릿을 조율합니다. → [CRM·아웃리치·운영 핸드북](../handbooks/CRM_OUTREACH_AND_OPS_HANDBOOK.md) · [자율 봇 플릿 및 기업 운영 핸드북](../handbooks/AUTONOMOUS_BOT_FLEET_COMPANY_OPS_HANDBOOK.md) · [외부 봇 및 자동화 스트림 핸드북](../handbooks/EXTERNAL_BOTS_AND_AUTOMATED_STREAMS_HANDBOOK.md)

[↑ 맨 위로](#목차)

---

## 도메인 9 — 과학 연구, AutoResearch 및 Lean 4 증명 스웜

- **과학 연구 및 이론 프로그램:** 가설, 타입 지정 추론 링크, 오래된 전제 알림, arXiv·Zenodo 연동 문헌 파이프라인을 추적합니다. → [연구 및 이론 핸드북](../handbooks/RESEARCH_AND_THEORY_HANDBOOK.md) · [OpenResearch 및 과학 스웜 핸드북](../handbooks/OPENRESEARCH_AND_SCIENTIFIC_SWARMS_HANDBOOK.md)
- **자율 최적화 및 AutoResearch 래칫:** ML, 수학, 기호 벤치마크 전반에서 기계적 오라클 최적화 루프를 그리디/빔 프런티어 및 자동 회귀 롤백과 함께 실행합니다. → [실험 및 AutoResearch 핸드북](../handbooks/EXPERIMENTS_AND_AUTORESEARCH_HANDBOOK.md)
- **대규모 Lean 4 증명 스웜:** 동결된 명제 인터페이스에 맞춰 서로소 리프 DAG, 죽은 분기 가지치기, 공리 건전성 감사와 함께 5~100+ 병렬 에이전트로 Lean 4 정리를 증명합니다. → [Lean 4 증명 스웜 핸드북](../handbooks/LEAN_PROOF_SWARMS_HANDBOOK.md)

[↑ 맨 위로](#목차)

---

## 핵심 레퍼런스 및 거버넌스

- **명령 및 아키텍처:** [CLI 레퍼런스](../CLI_REFERENCE.md) · [플랫폼 아키텍처 맵](../PLATFORM_ARCHITECTURE_MAP.md) · [아키텍처](../ARCHITECTURE.md) · [비교 매트릭스](../COMPARISON_MATRIX.md) · [문서 스타일 가이드](../DOCS_STYLE_GUIDE.md)
- **카탈로그 및 에이전트 컨텍스트:** [전체 62개 운영 핸드북](../handbooks/README.md) · [FAQ (129 문답)](../FAQ.md) · [용어집](../VOCABULARY.md) · [`llms.txt`](../../llms.txt)
- **라이선스, 이력 및 기여:** [라이선스 가이드](../LICENSING.md) · [변경 로그](../../CHANGELOG.md) · [기여 가이드](../../CONTRIBUTING.md) · [CLA](../../CLA.md) · [출처](../../PROVENANCE.md) · [보안 정책](../../SECURITY.md)

[↑ 맨 위로](#목차)
