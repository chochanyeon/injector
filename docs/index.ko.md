# 작업 인덱스

[English](index.md) · **한국어**

최종 갱신 2026-12-22. **하나의 T-ID가 설계 → 개발 → 검증을 묶는다.** 작업 단위로 순서를 관리한다.

## 1. 작업 목록

아래 순서대로 진행한다. T-130·T-131·T-140은 사용자 요청으로 T-040 다음에 우선 처리했다. T-150은 클릭 실행 요청으로 T-060 직후 진행했다. 구체적인 선행 조건은 각 작업 문서에 있다. 각 행의 링크를 열면 그 작업의 설계, 구현 내역, 검증 계획·결과, 재개 지점을 한 번에 확인할 수 있다.

| 작업 ID | 작업 | 설계 | 개발 | 검증 |
|---|---|---|---|---|
| [T-000](work-items/T-000.ko.md) | 단일 데모 실행 POC | 완료(범위 한정) | 완료 | 완료(범위 한정) |
| [T-005](work-items/T-005.ko.md) | LLM 모노레포 최초 등록·Spring 설정 조사 | 완료(조사 지원) | 완료 | 완료(형식·예제·부분 등록 절차 검증) |
| [T-010](work-items/T-010.ko.md) | 실행용 앱 등록 스키마 | 완료 | 완료 | 완료(스키마 범위) |
| [T-020](work-items/T-020.ko.md) | 등록 로딩·검증·대상 프로젝트 지정 | 완료 | 완료 | 완료(로딩·참조 범위) |
| [T-030](work-items/T-030.ko.md) | 접속 정보 해석과 설정 주입 | 완료 | 완료 | 완료(해석·합성 범위) |
| [T-040](work-items/T-040.ko.md) | DFS 실행 계획 | 완료 | 완료 | 완료(계획 범위) |
| [T-130](work-items/T-130.ko.md) | WireMock 기반 Vault 설정 API 대역 | 완료(요청 계약 한정) | 완료 | 완료(KV v2 데모 범위) |
| [T-131](work-items/T-131.ko.md) | 서비스 ID별 Vault 경로와 설정값 분리 | 완료 | 완료 | 완료(2개 서비스 데모) |
| [T-140](work-items/T-140.ko.md) | Spring 외부 YAML 생성·AI 실행 등록 관리 | 완료 | 완료(로컬 IntelliJ 생성) | 완료(실제 Spring Boot 포함) |
| [T-050](work-items/T-050.ko.md) | 실행·준비 상태 확인 | 완료(첫 실행 범위) | 완료 | 완료(명시한 범위) |
| [T-060](work-items/T-060.ko.md) | 대상 앱 실행 파이프라인 | 완료(지원 runner 범위) | 완료 | 부분 검증(IDE Debug 남음) |
| [T-150](work-items/T-150.ko.md) | 클릭으로 실행 환경 준비 | 완료 | 완료 | 부분 검증(브라우저 수동 확인 남음) |
| [T-070](work-items/T-070.ko.md) | 사용자 정의 호스트 이름 연결 | 완료(macOS·Windows hosts) | 완료 | 부분 검증(관리자 적용 남음) |
| [T-160](work-items/T-160.ko.md) | macOS와 Windows 실행 환경 지원 | 완료 | 완료 | 부분 검증(Finder·IDE 수동 확인 남음) |
| [T-170](work-items/T-170.ko.md) | 로컬 registry.json 편집기 | 완료 | 완료 | macOS 폴더 선택 창 검증 대기 |
| [T-180](work-items/T-180.ko.md) | registry 기반 의존성 그래프 | 완료 | 완료 | 부분 검증(작은 화면·대형 그래프 확인 남음) |
| [T-190](work-items/T-190.ko.md) | 앱별 실행·주입 설정 파일 | 완료 | 완료 | 완료(호환성·편집·프로세스) |
| [T-200](work-items/T-200.ko.md) | 워크트리와 registry 보관 위치 분리 | 완료 | 완료 | 부분 검증(OS 선택 창·IDE 가져오기 남음) |
| [T-210](work-items/T-210.ko.md) | 영문·한국어 문서 분리 | 완료 | 완료 | 언어 전환·링크 검증 |
| [T-220](work-items/T-220.ko.md) | Registry 실행 조건 검사 | 완료 | 완료 | 작업 문서에 검증 결과와 범위 기록 |
| [T-230](work-items/T-230.ko.md) | 리뷰에서 확인한 실행 및 검증 문제 수정 | 완료 | 완료 | Compose, CLI, 화면 회귀 검증 |
| [T-240](work-items/T-240.ko.md) | 프로젝트와 Registry 선택 기억 | 완료 | 완료 | 서버 재시작 및 화면 불러오기 회귀 검증 |
| [T-080](work-items/T-080.ko.md) | 의존성별 실제 실행·모의 대체 | 완료 | 완료 | 완료(기본 데모·프로세스) |
| [T-090](work-items/T-090.ko.md) | 세션·실패 처리·종료 정책 | 세션 소유권 범위 완료 | 완료 | Windows 회귀 및 Docker 엔진 식별 검증 |
| [T-100](work-items/T-100.ko.md) | LLM 등록 초안의 검증·변환 | 검토한 단일 프로필 범위 완료 | 완료 | 변환기와 스킬 검증 |
| [T-110](work-items/T-110.ko.md) | 다중 앱 통합 검증 | 이식 가능한 샘플 범위 완료 | 완료 | Windows 통합 검증 |
| [T-120](work-items/T-120.ko.md) | IDE 실행 전 자동 준비 연동 | JVM Application 범위 완료 | 완료 | CLI 회귀와 IDE 종료 코드 동작 검증 |
| [T-250](work-items/T-250.ko.md) | Injector와 Verifier 저장소 통합 | 완료 | 완료 | 원본 이력과 Gradle 테스트 검증 |
| [T-260](work-items/T-260.ko.md) | 로컬 HTTP 의존성 하나 관측·비교 | 연결 하나 범위 완료 | 완료 | CLI·API·Edge 데모 검증 |
| [T-270](work-items/T-270.ko.md) | 다중 서비스 쇼핑몰 모노레포 데모 | 완료 | 완료 | Windows Docker·JVM 통합 검증 |
| [T-280](work-items/T-280.ko.md) | 쇼핑몰 데모의 Vault·로그 연동 | 완료 | 완료 | Windows에서 Vault 설정과 HTTP·Kafka 로그 연결 검증 |
| [T-290](work-items/T-290.ko.md) | 쇼핑몰 전체 서비스의 Vault 설정 | 완료 | 완료 | 두 프로필의 서비스별 시작 조회 검증 |
| [T-300](work-items/T-300.ko.md) | 실행과 비교 리뷰 수정 | 완료 | 완료 | 리뷰 다섯 건과 쇼핑몰 두 프로필 검증 |
| [T-310](work-items/T-310.ko.md) | 두 워크트리의 HTTP 시나리오 비교 | 완료 | 완료 | Windows에서 실제 Git 워크트리 비교 검증 |
| [T-320](work-items/T-320.ko.md) | CLI에서 레지스트리 실행 조건 검사 | 완료 | 완료 | Windows CLI와 실제 Compose 설정 검증 |
| [T-330](work-items/T-330.ko.md) | HTTP·Kafka 요청 흐름 비교 | 완료 | 완료 | 실제 일치·하위 동작 변경·Kafka 소비 누락 검증 |
| [T-340](work-items/T-340.ko.md) | 모노레포 등록의 의존성 근거 검색 | 완료 | 완료 | 쇼핑몰, 범위 제한 예제, 설치본 검증 |
| [T-350](work-items/T-350.ko.md) | 재현 가능한 체크아웃 증거로 수정 검증 | 시나리오 하나 범위 완료 | 완료 | Windows Docker·JVM 수정 검증 완료 |
| [T-360](work-items/T-360.ko.md) | 수정 검증과 회귀 시나리오 함께 실행 | 완료 | 완료 | Windows 프로세스와 실제 쇼핑몰 스위트 검증 |
| [T-370](work-items/T-370.ko.md) | 필수·금지 이벤트 발생 횟수 검증 | 완료 | 완료 | Windows 실제 스위트에서 Kafka 1회·0회 검증 |
| [T-380](work-items/T-380.ko.md) | 입력 대기 없는 등록·검증 자동화 | 사전 점검 설계 | 부분 구현 | 공통 사전 점검과 CLI의 Windows 검증 |
| [T-390](work-items/T-390.ko.md) | 전체 테스트 환경 준비 및 실행 | 완료 | 완료 | Windows에서 13단계 통과. macOS 실실행 대기 |
| [T-400](work-items/T-400.ko.md) | 웹에서 실행·검증 및 결과 확인 | 완료 | 완료 | Windows Chrome 데스크톱·좁은 화면 검증 |
| [T-410](work-items/T-410.ko.md) | 웹에서 저장된 검증 증거 다시 열기 | 완료 | 완료 | 완료 |
| [T-420](work-items/T-420.ko.md) | Registry 편집기 자동완성 | 완료 | 완료 | Windows 데스크톱 검증 |
| [T-430](work-items/T-430.ko.md) | 대시보드에서 웹 서버 종료 | 완료 | 완료 | Windows VBS와 Chrome 검증 |
| [T-440](work-items/T-440.ko.md) | 주입 규칙 검증과 수정 | 완료 | 완료 | Windows API와 데스크톱 검증 |
| [T-450](work-items/T-450.ko.md) | Docker 컨테이너 준비 상태 관측 | 완료 | 완료 | Windows Docker와 Chrome |
| [T-460](work-items/T-460.ko.md) | 의존성 그래프에 Docker 실행 상태 표시 | 완료 | 완료 | Windows Docker와 Chrome |
| [T-470](work-items/T-470.ko.md) | 종료 완료와 준비 완료 표시 | 완료 | 완료 | Windows Docker와 Chrome |
| [T-480](work-items/T-480.ko.md) | 지정한 경로에 IntelliJ 실행 구성 쓰기 | 완료 | 완료 | Windows CLI와 Chrome |
| [T-490](work-items/T-490.ko.md) | IntelliJ XML 경로 선택 | 완료 | 완료 | Windows 기본 창과 Chrome |
| [T-500](work-items/T-500.ko.md) | 재시작 후 Docker 컨테이너 다시 찾기 | 완료 | 완료 | Windows Docker 재시작과 Chrome |
| [T-510](work-items/T-510.ko.md) | Java 의존성 업그레이드 검증 | 완료 | 미착수 | 미수행 |
| [T-520](work-items/T-520.ko.md) | 읽기 전용 Java 업그레이드 리뷰 스킬 | 완료 | 완료 | Windows 보조 명령 검증과 Gradle·Maven 도그푸딩 |
| [T-530](work-items/T-530.ko.md) | Gradle 전용 업그레이드 리뷰 | 완료 | 완료 | Windows 보조 명령 테스트와 Gradle 빌드 두 곳 |
| [T-540](work-items/T-540.ko.md) | Podman 컨테이너 엔진 | 완료 | 완료 | 부분 · Podman CLI 모의 검증과 Windows Docker 실기 |
| [T-550](work-items/T-550.ko.md) | Podman 기본 엔진 전환 | 완료 | 완료 | Windows Podman 빌드·데모, macOS 미검증 |
| [T-560](work-items/T-560.ko.md) | Registry 기반 프로젝트 설정 | 완료 | 완료 | CLI·웹·Windows Podman 데모 |
| [T-570](work-items/T-570.ko.md) | Registry 간 의존성과 Podman Pod | 완료 | 완료 | Windows 교차 registry 실행과 Kubernetes YAML 검증 |
| [T-580](work-items/T-580.ko.md) | Podman 단일 엔진과 Registry 도그푸딩 개선 | 완료 | 완료 | Windows Podman, Registry 계획, 세션 복구 검증 |
| [T-590](work-items/T-590.ko.md) | Podman에서 Injector와 Verifier 자체 점검 | 완료 | 완료 | Windows Podman 통합·회귀 검증 |
| [T-600](work-items/T-600.ko.md) | 에이전트 세션용 로컬 실행 환경 | CLI·로그·RESET·MCP 계약 | 구현 · [운영 가이드](agent-runtime.ko.md) | Windows Podman 및 MCP 검증 |
| [T-610](work-items/T-610.ko.md) | Devin 세션과 CLI 연동 | VM CLI, 선택 MCP와 플러그인 | 구현 · [Devin 가이드](devin.ko.md) | Windows 설정 검증, Devin Cloud 계정 실기 검증 대기 |
| [T-620](work-items/T-620.ko.md) | 샌드박스 도그푸딩 수정 | 워크로드 소유권, 사전 검사, Spring 기동 | 구현 · [운영 가이드](agent-runtime.ko.md) | 로컬 Podman과 Spring Boot 검증, 회사 registry 확인 대기 |
| [T-630](work-items/T-630.ko.md) | 샌드박스 생명주기와 소유권 진단 | 재시도·재시작·취소·목록과 범위별 시작 | 구현 · [운영 가이드](agent-runtime.ko.md) | Windows Podman·MCP 검증, Wing 확인 대기 |
| [T-640](work-items/T-640.ko.md) | 샌드박스 health·진단·검증 실행 | readiness 재검사, 전체 로그, 반복 검증 | 구현 · [운영 가이드](agent-runtime.ko.md) | Windows·Podman 검증, Wing 확인 대기 |
| [T-650](work-items/T-650.ko.md) | Devin 설정·워크트리 범위·RESET 계약 | MCP 설정 생성, 브로커 생명주기, 명시적 확인 | 구현 · [Devin 가이드](devin.ko.md) | CLI·STDIO 검증, Wing 확인 대기 |
| [T-660](work-items/T-660.ko.md) | 호스트 진단, 실행 대상 발견과 설정 증거 | registry 독립 진단, 승인 범위 목록, 출처와 비밀값 마스킹 | 구현 · [운영 가이드](agent-runtime.ko.md) | Windows·Podman·STDIO 검증, Wing 확인 대기 |
| [T-670](work-items/T-670.ko.md) | Sandbox 통합 회귀 검증 | 네이티브 경로 처리, Compose 생명주기와 MCP 재접속 | 구현 · [로컬 테스트 명령](work-items/T-670.ko.md#로컬-실행) | macOS·Windows 스위트와 Ubuntu Podman·MCP 통과 |
| [T-680](work-items/T-680.ko.md) | Dual-stack 재시작 포트 소유권 | 실행 중인 앱 교체, 외부 리스너 보호, 실행 시도 상태 | 구현 | 실제 소켓 회귀와 매핑 주소 검사 |
| [T-690](work-items/T-690.ko.md) | Sandbox 증거와 호스트 진단 | 시도별 Spring 증거, 포트 하니스, 선택한 Java 진단 | 구현 | Windows·Ubuntu 통과 · [Wing·macOS 현장 검증](work-items/T-690.ko.md#재개-지점) |
| [T-700](work-items/T-700.ko.md) | MCP 사용성과 샌드박스 성능 | 간결한 탐색, 제한된 대기, 중복 조회·명령 제거 | 구현 · [에이전트 흐름](agent-runtime.ko.md#mcp-클라이언트-연결) | 계약과 실제 STDIO 검증 |
| [T-710](work-items/T-710.ko.md) | 샌드박스 포트 충돌 소유권 | 실제 소유자 확인과 범위별 표시, 재사용 안내 | 구현 | 실제 프로세스·Podman·STDIO 확인 |
| [T-720](work-items/T-720.ko.md) | 프로젝트 check와 verify 진입점 | 로컬·CI 공통 명령과 증거 | 구현 · [실행 명령](../README.ko.md#저장소-check와-verify) | 로컬·CI 검증 |
| [T-730](work-items/T-730.ko.md) | 에이전트 코드 변경 검증 | 기준 비교, 변이, 장애, 반복 검사 | 구현 · [설치와 정책](change-verification.ko.md) | [검증과 한계](work-items/T-730.ko.md#검증) |
| [T-740](work-items/T-740.ko.md) | 검증 판정 신뢰성 | 단언의 반복 재현과 증거 누락 검사 | 구현 | [검증 결과](work-items/T-740.ko.md#검증) |
| [T-750](work-items/T-750.ko.md) | 검증 증거의 유효성 | 체크아웃·정책·시나리오 입력과 선택 소스 보존 | 구현 | [검증 결과](work-items/T-750.ko.md#검증) |
| [T-760](work-items/T-760.ko.md) | 동작별 검증 증거 | 정책 연결, 누락 검사와 일부 실행 판정 | 구현 | [검증 결과](work-items/T-760.ko.md#검증) |
| [T-770](work-items/T-770.ko.md) | 변경 영향 기반 검사 선택 | Git 변경과 검토된 모듈 의존성 | 구현 | [검증 결과](work-items/T-770.ko.md#검증) |
| [T-780](work-items/T-780.ko.md) | 검증 정책 초기화 | 읽기 전용 Gradle 탐색 및 초기화 스킬 | 구현 | [검증 결과](work-items/T-780.ko.md#검증) |
| [T-790](work-items/T-790.ko.md) | 완료 시 검증 | 현재 증거와 전체 정책 또는 동작별 요구 범위 | 구현 | [검증 결과](work-items/T-790.ko.md#검증) |
| [T-800](work-items/T-800.ko.md) | 반복 검증 효율 | Git 메타데이터 재사용과 간결한 진행률 | 구현 | [검증 결과](work-items/T-800.ko.md#검증) |
| [T-810](work-items/T-810.ko.md) | 준비 상태와 검증 증거 | Podman 상태, 보고서별 실행 증거와 판정 | 구현 | [검증 결과](work-items/T-810.ko.md#검증) |
| [T-820](work-items/T-820.ko.md) | 실행 복구와 검증 기록의 일관성 | 세션 복구, 편집 충돌과 검증 판정 | 구현 | [검증 결과](work-items/T-820.ko.md#검증) |
| [T-830](work-items/T-830.ko.md) | Verifier 실행 복구 | 범위별 이력, 작업 기준 커밋, 취소 | 구현 | [검증 결과](work-items/T-830.ko.md#검증) |
| [T-840](work-items/T-840.ko.md) | 비교 입력과 판정 일관성 | 샌드박스 기준 기록 보존, JUnit 보고서 검사 | 구현 | [검증 결과](work-items/T-840.ko.md#검증) |
| [T-850](work-items/T-850.ko.md) | 에이전트 검증 로드맵 | 완료 | 문서에 명시된 범위 구현 | [검증 절차](work-items/T-850.ko.md#검증) |
| [T-860](work-items/T-860.ko.md) | 기존 JUnit 통과 테스트 보존 | 완료 · 1a/8 | 구현 | [검증 결과](work-items/T-860.ko.md#검증) |
| [T-865](work-items/T-865.ko.md) | 테스트 검증력 약화 감지 | 완료 · 1b/8 | 구현 | [Windows PIT, CLI, MCP 검증](work-items/T-865.ko.md#검증) |
| [T-870](work-items/T-870.ko.md) | 아키텍처 규칙 | 완료 · 2/8 | 구현 | [Windows ArchUnit, CLI, MCP 검증](work-items/T-870.ko.md#검증) |
| [T-880](work-items/T-880.ko.md) | 서비스 호환성 | 완료 · 3/8 | 검토된 HTTP 경로 한 개에 구현 | [Windows oasdiff, 실제 조합, CLI, MCP](work-items/T-880.ko.md#검증) |
| [T-890](work-items/T-890.ko.md) | SQL·외부 호출 횟수 | 완료 · 4/8 | 구현 | [동시 요청과 Podman 검증](work-items/T-890.ko.md#검증) |
| [T-900](work-items/T-900.ko.md) | 자동 반례 생성과 축소 | 완료 · 5/8 | 구현 | [jqwik 생성과 재실행 검증](work-items/T-900.ko.md#검증) |
| [T-910](work-items/T-910.ko.md) | DB 마이그레이션 검증 | 완료 · 6/8 | PostgreSQL 구현 | [Flyway와 Podman 검증](work-items/T-910.ko.md#검증) |
| [T-920](work-items/T-920.ko.md) | 동시성과 정합성 | 완료 · 7/8 | 재고 불변식 구현 | [실제 동시 HTTP 검증](work-items/T-920.ko.md#검증) |
| [T-930](work-items/T-930.ko.md) | 실패를 일으킨 변경 축소 | 완료 · 8/8 | 파일 부분집합과 Git bisect 구현 | [변경 축소 검증](work-items/T-930.ko.md#검증) |
| [T-940](work-items/T-940.ko.md) | Verifier 도그푸딩 개선 | 검증 완료 · Wing 적용 대기 | 데모, 모노레포 탐색, 브로커 최신 여부, MCP 등록, 실행 시간 | [검증](work-items/T-940.ko.md#검증) |
| [T-950](work-items/T-950.ko.md) | Verifier 승인과 운영 개선 | 검증 완료 | 실행 입력, 서비스 정책 초안, 전체 시간 제한, 이력 관리 | [검증](work-items/T-950.ko.md#검증) |
| [T-960](work-items/T-960.ko.md) | 모노레포 스냅샷과 registry 실행 경로 | 완료 | 검사별 gitlink 제외와 프로세스 경로 사전 진단 | [검증](work-items/T-960.ko.md#검증) |
| [T-970](work-items/T-970.ko.md) | Verifier sparse checkout | 완료 | 검사별 cone, 범위 밖 변경 진단과 비용 비교 | [검증](work-items/T-970.ko.md#검증) |
| [T-980](work-items/T-980.ko.md) | Sparse checkout 호환성 | 검증 완료 | Git 사전 점검, 스냅샷 확인, Gradle 런타임 안내 | [검증](work-items/T-980.ko.md#검증) |
| [T-990](work-items/T-990.ko.md) | 계획 진단과 실패 체크아웃 보존 | 검증 완료 | 선택한 검사의 실행 입력과 실패 빌드 디렉터리 보존 | [검증](work-items/T-990.ko.md#검증) |
| [T-1000](work-items/T-1000.ko.md) | 브로커 복구와 IDE 실행 안내 | 검증 완료 | 수명 잠금, 시작 진단, IDE 다음 동작 | [검증](work-items/T-1000.ko.md#검증) |
| [T-1010](work-items/T-1010.ko.md) | 선택적 검증과 상태 진단 | 검증 완료 | 사용 기준, 검사 범위 경고, 간단 상태의 검사별 결과 | [검증](work-items/T-1010.ko.md#검증) |
| [T-1020](work-items/T-1020.ko.md) | Gradle 헤드리스 실행 구성 | 검증 완료 | 등록, 실제 빌드 JAR, CI readiness와 빌드 취소 | [검증](work-items/T-1020.ko.md#검증) |
| [T-1030](work-items/T-1030.ko.md) | 샌드박스 복구와 기동 전 진단 | 구현 | 세션 보관, Spring 플레이스홀더 스캔, 웹 선택 복구 | [검증](work-items/T-1030.ko.md#검증) |
| [T-1040](work-items/T-1040.ko.md) | 공개 배송 견적 도그푸딩 프로젝트 | 검증 완료 | Gradle 헤드리스 기동, HTTP 응답 조건, JUnit 증거 | [검증](work-items/T-1040.ko.md#검증) |
| [T-1050](work-items/T-1050.ko.md) | 그림으로 보는 Injector | 첫 실행과 실전 예제 | README와 상세 가이드 분리 | [검증](work-items/T-1050.ko.md#검증) |
| [T-1060](work-items/T-1060.ko.md) | README만 따라 배송 견적 검증하기 | 첫 실행과 재실행 | 예제 실행기와 수동 안내 | [검증](work-items/T-1060.ko.md#검증) |
| [T-1070](work-items/T-1070.ko.md) | Compose 전 Gradle Boot JAR 빌드 | 완료 | 검사, 빌드 선행, 재기동과 실패 처리 | [검증](work-items/T-1070.ko.md#검증) |
| [T-1080](work-items/T-1080.ko.md) | 에이전트 탐색과 진단 | 완료 | 대상별 선택지, 간결 상태, 최신 로그와 검사별 증거 | [검증](work-items/T-1080.ko.md#검증) |
| [T-1090](work-items/T-1090.ko.md) | 검증 체크아웃 일관성 | 검증 | import 서비스는 해당 스냅샷에서 실행하고 범위를 벗어난 프로젝트는 비교를 차단한다. | [검증](work-items/T-1090.ko.md#검증) |
| [T-1100](work-items/T-1100.ko.md) | JUnit 실행 증거 | 검증 | 보고된 건수와 미실행·건너뛴 테스트를 검사하고 불완전한 증거를 거부한다. | [검증](work-items/T-1100.ko.md#검증) |
| [T-1110](work-items/T-1110.ko.md) | 재시작 복구 | 검증 | 실패한 기동 시도 이후 실행 중인 그래프를 사용하여 복구한다. | [검증](work-items/T-1110.ko.md#검증) |
| [T-1120](work-items/T-1120.ko.md) | 포트 검증 | 검증 | Compose 호스트·컨테이너 포트 쌍과 호스트 주소 충돌을 검사한다. | [검증](work-items/T-1120.ko.md#검증) |
| [T-1130](work-items/T-1130.ko.md) | MCP 입력 및 worker 상태 | 검증 | 기본 입력을 일관되게 해석하고 검증 worker 종료를 감지한다. | [검증](work-items/T-1130.ko.md#검증) |
| [T-1140](work-items/T-1140.ko.md) | 검증 범위 증거 | 검증 | 간결 상태와 gate 응답에서 제외된 변경을 확인한다. | [검증](work-items/T-1140.ko.md#검증) |
| [T-1150](work-items/T-1150.ko.md) | 등록과 스킬 동기화 | 검증 | 생성된 registry에 소스 루트를 기록하고 설치된 등록 가이드를 갱신한다. | [검증](work-items/T-1150.ko.md#검증) |
| [T-1160](work-items/T-1160.ko.md) | 런타임 모듈 책임 | 검증 | 기존 진입점을 유지하면서 검증된 단위로 책임을 분리한다. | [검증](work-items/T-1160.ko.md#검증) |
| [T-1170](work-items/T-1170.ko.md) | 한 번에 실행 및 검증 결과 받기 | 완료 | 완료 | [검증](work-items/T-1170.ko.md#검증) |
| [T-1180](work-items/T-1180.ko.md) | 마스킹 로그 처리와 검색 | 완료 | 완료 | [검증](work-items/T-1180.ko.md#검증) |
| [T-1190](work-items/T-1190.ko.md) | 의존 경로 진단과 시작 단계별 시간 | 완료 | 완료 | [검증](work-items/T-1190.ko.md#검증) |
| [T-1200](work-items/T-1200.ko.md) | 샌드박스 통합 검사 분리 | 완료 | 완료 | [검증](work-items/T-1200.ko.md#검증) |
| [T-1210](work-items/T-1210.ko.md) | 샌드박스 병렬 기동 | 완료 | 완료 | [검증](work-items/T-1210.ko.md#검증) |
| [T-1220](work-items/T-1220.ko.md) | 실행 환경 재사용 | 완료 | 완료 | [검증](work-items/T-1220.ko.md#검증) |
| [T-1230](work-items/T-1230.ko.md) | 오프라인 데이터 스냅샷 | 완료 | 완료 | [검증](work-items/T-1230.ko.md#검증) |
| [T-1240](work-items/T-1240.ko.md) | 독립 Podman 프로젝트와 실행 계획 | 완료 | 완료 | [검증](work-items/T-1240.ko.md#검증) |
| [T-1250](work-items/T-1250.ko.md) | 영속 데이터 작업 | 완료 | 완료 | [검증](work-items/T-1250.ko.md#검증) |
| [T-1260](work-items/T-1260.ko.md) | 안전한 스냅샷 복원 준비와 작업 공간 교체 | 완료 | 완료 | [검증](work-items/T-1260.ko.md#검증) |
| [T-1270](work-items/T-1270.ko.md) | 로그 수집 안정성 | 완료 | 완료 | [검증](work-items/T-1270.ko.md#검증) |
| [T-1280](work-items/T-1280.ko.md) | 샌드박스 저장 공간 인벤토리와 로그 정리 | 완료 | 완료 | [검증](work-items/T-1280.ko.md#검증) |
| [T-1290](work-items/T-1290.ko.md) | 영속 샌드박스 정리 | 완료 | 완료 | [검증](work-items/T-1290.ko.md#검증) |
| [T-1300](work-items/T-1300.ko.md) | 기동 실패 및 롤백 시 노드 정보 보존 | 완료 | 완료 | [검증](work-items/T-1300.ko.md#검증) |
| [T-1310](work-items/T-1310.ko.md) | 프로세스 정리와 세션 상태 동시 접근 | 완료 | 완료 | [검증](work-items/T-1310.ko.md#검증) |
| [T-1320](work-items/T-1320.ko.md) | 샌드박스 검증 증거 재확인 | 완료 | 완료 | [검증](work-items/T-1320.ko.md#검증) |
| [T-1330](work-items/T-1330.ko.md) | 최신 검증 조회 비용 개선 | 완료 | 완료 | [검증](work-items/T-1330.ko.md#검증) |
| [T-1340](work-items/T-1340.ko.md) | 실행 시도별 데이터 작업 구분 | 완료 | 완료 | [검증](work-items/T-1340.ko.md#검증) |
| [T-1350](work-items/T-1350.ko.md) | 볼륨 복구 검사의 준비 상태 진단 보존 | 완료 | 완료 | [검증](work-items/T-1350.ko.md#검증) |
| [T-1360](work-items/T-1360.ko.md) | Gradle configure-on-demand에서 Boot JAR 준비 | 완료 | 완료 | [검증](work-items/T-1360.ko.md#검증) |
| [T-1370](work-items/T-1370.ko.md) | Spring 설정과 스냅샷 저장소 사전 검사 | 완료 | 완료 | [검증](work-items/T-1370.ko.md#검증) |
| [T-1380](work-items/T-1380.ko.md) | variant 전환과 마이그레이션 리허설 | 완료 | 완료 | [검증](work-items/T-1380.ko.md#검증) |
| [T-1390](work-items/T-1390.ko.md) | Linux 프로세스 식별 안정화 | 완료 | 완료 | [검증](work-items/T-1390.ko.md#검증) |
| [T-1400](work-items/T-1400.ko.md) | Kafka 관측과 시나리오 초안 | 완료 | 구현 | [검증](work-items/T-1400.ko.md#검증) |
| [T-1410](work-items/T-1410.ko.md) | 앱 직접 사용을 통한 HTTP 시나리오 녹화 | 완료 | 완료 | [검증](work-items/T-1410.ko.md#검증) |
| [T-1420](work-items/T-1420.ko.md) | 운영체제별 녹화와 재실행 검수 | 완료 | 완료 | [검증](work-items/T-1420.ko.md#검증) |
| [T-1430](work-items/T-1430.ko.md) | 재실행 오판 방지 | 완료 | 완료 | [검증](work-items/T-1430.ko.md#검증) |
| [T-1440](work-items/T-1440.ko.md) | 재사용 시 의존성 입력 변경 감지 | 완료 | 완료 | [검증](work-items/T-1440.ko.md#검증) |
| [T-1450](work-items/T-1450.ko.md) | 순서가 있는 HTTP 요청 재실행 | 완료 | 완료 | [검증](work-items/T-1450.ko.md#검증) |
| [T-1460](work-items/T-1460.ko.md) | 업무 ID로 Kafka 발행과 소비 대조 | 완료 | 완료 | [검증](work-items/T-1460.ko.md#검증) |
| [T-1470](work-items/T-1470.ko.md) | 기동 전 VDC별 Spring 설정과 스냅샷 준비 검사 | 완료 | 완료 | [검증](work-items/T-1470.ko.md#검증) |
| [T-1480](work-items/T-1480.ko.md) | 대상 앱과 그룹 멤버의 실행 환경 전환 | 완료 | 완료 | [검증](work-items/T-1480.ko.md#검증) |
| [T-1490](work-items/T-1490.ko.md) | 모듈별 VDC 마이그레이션 키 집계 | 완료 | 완료 | [검증](work-items/T-1490.ko.md#검증) |
| [T-1500](work-items/T-1500.ko.md) | 선언형 fixture 준비와 Spring 기본값 검사 | 완료 | 완료 | [검증](work-items/T-1500.ko.md#검증) |
| [T-1510](work-items/T-1510.ko.md) | 브로커 소스 변경 감지와 Spring 추가 설정 파일 검사 | 완료 | 완료 | [검증](work-items/T-1510.ko.md#검증) |
| [T-1520](work-items/T-1520.ko.md) | 단일 노드 etcd와 세션별 데이터 복원 예제 | 완료 | 완료 | [검증](work-items/T-1520.ko.md#검증) |
| [T-1530](work-items/T-1530.ko.md) | 장기 실행 MCP와 CLI의 세션 조회 일치 | 완료 | 완료 | [검증](work-items/T-1530.ko.md#검증) |
| [T-1540](work-items/T-1540.ko.md) | 로컬 설정 정책과 Redis 연동 게이트웨이 검증 | 완료 | 완료 | [검증](work-items/T-1540.ko.md#검증) |

완료 표시는 해당 작업에 명시한 범위에 한정된다. POC 완료가 일반화된 앱 등록·DFS 실행까지 완료되었다는 뜻은 아니다. 후속 작업의 설계 초안은 범위·완료 기준을 정한 수준이며 상세 설계 완료가 아니다.

## 2. 작업 문서의 공통 구조

각 `work-items/T-xxx.md`에서 다음을 함께 관리한다.

1. **설계:** 문제·범위·관련 요구사항·선택지·결정 이유·완료 기준.
2. **개발:** 설계에 대응하는 변경 파일·구현 내역·남은 작업.
3. **검증:** 계획과 실제 수행 결과를 구분하고 명령·환경·관찰 결과·한계를 기록.
4. **재개 지점:** 중단 위치·미해결 문제·다음 조치.

기능을 바꾸거나 고칠 때 해당 작업 문서의 설계·개발·검증을 함께 갱신한다. 별도 문서로 나눠야 하는 큰 자료는 작업 문서에서 연결하되, 단계별 상태와 판단 근거는 같은 작업에서 찾을 수 있게 유지한다.

## 3. 지금 재개한다면

마이그레이션 리허설은 [T-1370 사전 검사](work-items/T-1370.ko.md)와 [T-1380 variant 전환 및 matrix](work-items/T-1380.ko.md)에서 이어간다.

샌드박스 작업은 [데이터 작업 재전송](work-items/T-1340.ko.md), [최신 검증 조회](work-items/T-1330.ko.md), [검증 증거](work-items/T-1320.ko.md)에서 재개한다. 실제 샌드박스 검사를 실행하고 [에이전트 사용법](agent-runtime.ko.md)에서 병렬 기동, 환경 재사용, 스냅샷과 영속 작업을 확인한다. 전체 검증 로드맵은 [T-850](work-items/T-850.ko.md)에 정리되어 있다.

macOS에서 세션 사용 흐름을 검증한다. 등록된 업무 모노레포에서 시작·재시작·취소·진단·Verifier·RESET을 실행한다. [T-630](work-items/T-630.ko.md) · [기존 에이전트 흐름](work-items/T-380.ko.md)

1. `git status --short --branch`와 최근 커밋을 확인한다. 미커밋 변경의 주체와 범위를 파악한다.
2. 인덱스에서 작업을 선택하고 그 문서의 설계 → 개발 → 검증 → 재개 지점을 읽는다. 필요한 공통 배경만 아래 참고 자료에서 추가 확인한다.
3. 선행 작업과 완료 기준을 확인하고 작업한다. 사용자 최신 지시가 문서보다 우선한다.
4. `python -m unittest discover -s tests -v`로 현재 기준을 확인한다. Windows에서 Vault URL과 Spring JAR/JDK를 지정한 전체 113개 테스트를 통과했다. 먼저 `python -m pip install -r requirements.txt`로 의존성을 준비하고, 선택한 작업의 검증을 추가로 수행한다.
5. 같은 작업 문서에 설계 결정·개발 결과·검증 증거·다음 조치를 기록하고 이 인덱스의 단계별 상태 및 전체 현황을 갱신한다.
6. 커밋·푸시 후 원격 동기화를 확인한다. 중단한다면 작업 문서의 재개 지점을 먼저 남긴다.

실행 중인 컨테이너·IntelliJ·로컬 스킬 사본 상태는 재개 시 다시 확인한다. 단위 테스트에는 Podman·IntelliJ가 필요하지 않다.

## 4. 공통 참고 자료

- [공통 설계](design.ko.md): 여러 작업이 공유하는 R/D-ID와 아키텍처 방향.
- [전체 현황](status.ko.md): 저장소 구조, 현재 동작과 제한, 다음 작업 요약.
- [기존 검증 이력](validation-history.ko.md): T-000·T-005의 이전 상세 기록.
- [README](../README.ko.md): 현재 실행 방법.
- [등록 스킬](../skills/injector-register-monorepo/SKILL.ko.md): 모노레포 최초 등록·Spring 설정 조사·실행용 registry 관리.

## 5. 상태와 변경 규칙

설계는 초안·진행 중·완료, 개발은 미착수·진행 중·부분 구현·완료, 검증은 미수행·진행 중·실패·부분 검증·완료로 구분한다. 후보는 아직 범위·착수 시점이 미정인 작업이다. 범위가 다른 완료를 섞지 않고 제한을 작업 문서에 남긴다.

작업 ID는 유지한다. 새 작업은 설계·개발·검증을 묶은 문서와 인덱스 행을 함께 만든다. 기존 설계가 바뀌면 이유와 영향을 같은 작업 문서에 남긴다. 실제 수행하지 않은 검증은 결과로 기록하지 않는다.

DB 초기 데이터·토픽 초기화, 비HTTP 대역, 외부 통신 강제 차단, 모든 언어·IDE 지원은 아직 확정 범위가 아니다. 필요할 때 요구사항과 연결한 작업을 추가한다.

문서의 기본 경로는 영어판이다. 공통 문서를 변경할 때는 같은 폴더의 한국어 `*.ko.md`도 함께 갱신한다.
