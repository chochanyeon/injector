# 전체 개발 현황

[English](status.md) · **한국어**

최종 갱신 2026-12-22. 각 작업의 설계·개발·검증 상세는 해당 T-ID 문서를 기준으로 확인한다. [작업 인덱스](index.ko.md)

## 1. 현재 단계

**단일 데모 프로젝트의 실행 POC가 동작하는 단계다. 실행용 등록 스키마 v1.0·v1.1을 지원한다. 외부 프로젝트의 등록 검증 CLI도 추가했다. 주소 해석·설정 합성도 추가했다. DFS 후위 실행 계획까지 계산한다. Spring 외부 YAML·IntelliJ 실행 구성도 생성한다. 일반 등록의 process·Compose·external 의존성을 DFS 순서대로 준비하고 IntelliJ Debug 구성을 생성한다. CLI와 loopback 웹 화면이 같은 실행 함수를 사용한다. 새 IDE 구성의 실제 breakpoint와 브라우저 시각·클릭 검증은 남았다.** Python·JSON·Compose는 POC의 선택이며 제품 기술 스택은 미확정이다.

저장소 루트는 Injector 개발 공간이다. 기존 Java·Vault 데모는 `examples/demo/`, Spring 설정 검증 앱은 `examples/spring-config/`에 둔다. 루트에서 `python injector.py ...`를 실행하며, IntelliJ에서는 `examples/demo/pom.xml`을 별도 프로젝트로 연다.

## 2. 기능별 상태

| 항목 | 상태 | 실제 구현과 제한 | 근거 |
|---|---|---|---|
| VM 옵션·환경변수 합성 | 부분 구현 | 레거시 데모는 단순 합성. 일반 등록은 VM/환경/Spring 값의 출처·충돌 검사, process·Compose env·IntelliJ 연결 지원(제한은 T-060) | `injector.py:resolve` |
| IntelliJ 주입 | 부분 구현 | 데모 XML과 일반 등록의 Spring YAML·전용 XML 생성. 기존 구성 병합·IDE 자동 실행 없음 | `injector.py:generate` |
| IntelliJ XML 경로 | 구현 | 웹과 CLI에서 IntelliJ 프로젝트 실행 구성 파일의 경로를 지정하고 기존 구성 이름을 유지한다. | T-480 |
| IntelliJ XML 경로 선택 창 | 구현 | 대시보드에서 OS 파일 선택 창을 열어 기존 XML이나 새 경로를 선택한다. | T-490 |
| 모의 API·실제 API 전환 | 부분 구현 | mock/real 두 프로필로 WireMock 또는 Catalog 선택. 일반적인 의존성별 선택 아님 | 데모 `config/project.json` |
| DB·Kafka·Redis 기동 | 부분 구현 | Compose의 고정 서비스 선택 및 healthcheck 대기. 데모 앱의 실제 인프라 사용은 없음 | 데모 `docker/compose.yaml` |
| 메인 앱 실행 | 부분 구현 | CLI Java 실행과 Podman 실행. IntelliJ Debug는 개발자가 직접 시작 | `injector.py:main` |
| `plan` | 완료(계획) | --project 사용 시 DFS 순서·모드·의존성 메타데이터 출력. 실제 기동 없음. 기존 데모 요약도 유지 | T-040 |
| `down` | 부분 구현 | 고정 Compose 프로젝트의 컨테이너·네트워크 제거. 세션 소유권·복구 관리 아님 | `injector.py:compose` |
| Vault API 대역 | 완료(데모) | 별도 WireMock KV v2 조회·서비스 ID별 값 분리. 고정 토큰만 사용, 회사 Vault/SDK 미연동 | T-130, T-131 |
| LLM 등록 지원 | 구현 | 검색 도구로 근거 위치를 모으고, 최초 등록 가이드에 남은 후보 조사와 근거 확인 절차를 제공한다. | T-005, T-140, T-340 |
| 실행용 등록 스키마 | 완료 | v1.0 기본 계약·v1.1 Spring 확장. 실행 엔진 아님 | T-010, T-140 |
| Spring 외부 YAML·VM 값 생성 | 완료(로컬) | 타입·환경 placeholder 보존, additional-location 주입. IntelliJ 타입만 지원 | T-140 |
| 앱 등록 로딩·외부 프로젝트 지정 | 완료(검증) | --project의 registry.json 구조·참조·경로 검사. prepare에서 외부 등록 실행 지원 | T-020 |
| 접속점·호스트·포트·주입 참조 해석 | 완료(메모리 결과) | 호출자별 주소·설정 합성·출처·충돌·비밀 참조 처리. 일반 등록의 process·Compose env·IntelliJ 연결 지원(제한은 T-060) | T-030 |
| DFS·공통 의존성·순환 검출 | 완료(계획) | 선택한 하위 그래프 후위 순회·단일 포함·순환 경로 보고 | T-040 |
| 일반화된 실행·준비 상태 확인 | 완료(첫 범위) | process/Compose/external, HTTP/TCP/healthcheck, 소유 자원 정리 | T-050 |
| 의존성 전체 준비 후 대상 앱 실행 | 구현·부분 검증 | prepare 파이프라인과 IDE Debug 준비. 새 구성의 IDE 직접 검증 남음 | T-060 |
| 클릭 준비 화면 | 구현·부분 검증 | 더블클릭 launcher, 로컬 API·화면. 실제 브라우저 확인 남음 | T-150 |
| registry.json 편집 | 구현·부분 검증 | 파일 열기·검증·저장·외부 변경 감지와 OS 기본 폴더 선택. macOS 폴더 선택 창 확인이 남았다. | T-170 |
| 앱별 설정 파일 | 구현 | 루트의 `nodeFiles`로 앱·인프라 파일을 조합하고 웹에서 개별 파일을 편집 | T-190 |
| Registry 자동완성 | Windows Chrome 검증 | 노드 파일 경로, 의존 서비스, 주입 엔드포인트, 실행 설정 필드를 제안한다. | T-420 |
| 주입 규칙 수정 | Windows Chrome 검증 | 프로필별 실행 대상에서 키 충돌을 확인하고 기존 규칙을 노드 초안에서 수정하거나 삭제한다. | T-440 |
| registry 중앙 보관 | 구현·부분 검증 | 소스 폴더와 Registry 파일을 각각 선택. Injector의 `registries/`에서 설정 공유, 파일과 워크트리 조합별 실행 상태 분리 | T-200 |
| 웹 선택 기억 | 구현 | 일반 실행에서 마지막으로 불러온 프로젝트와 Registry 경로를 복원한다. | T-240 |
| Registry 실행 조건 검사 | 구현 | 웹과 CLI가 등록 설정과 실행 조건을 검사하고 IntelliJ에서 확인할 모듈과 메인 클래스를 표시한다. | T-220, T-230, T-320 |
| 의존성 그래프 | 구현·부분 검증 | 프로필·앱 필터, 노드의 직접 연결 강조. 데모 화면 검증 완료, 작은 화면·대형 그래프 확인 남음 | T-180 |
| Verifier | 통합 | 기존 Gradle 업그레이드 검증은 `verifier/`에서 실행한다. | T-250 |
| Java 의존성 업그레이드 | 설계 완료 | 실제 해석된 의존성, 소비 앱 호환성, 런타임 동작, 업스트림 릴리스 근거를 비교할 계획이다. | [T-510](work-items/T-510.ko.md) |
| 읽기 전용 Gradle 업그레이드 리뷰 | 도그푸딩 완료 | 카탈로그·플러그인 선언, configuration별 잠금, 공식 안내, 기존 보고서를 소스에 연결한다. | [T-530](work-items/T-530.ko.md) |
| 컨테이너 엔진 | Podman 전용 | CLI·웹·IntelliJ 준비·Verifier는 Podman과 `podman-compose`를 쓴다. Registry에서 엔진을 명시할 수 있다. Windows에서 포트 범위, 환경변수 주입, 로컬 이미지 빌드를 점검했다. | [T-580](work-items/T-580.ko.md), [T-590](work-items/T-590.ko.md) |
| Registry 기반 프로젝트 설정 | Windows 검증 | 중앙 registry에서 소스 폴더, 기본 프로필, IntelliJ XML 위치와 앱 작업 폴더를 지정할 수 있다. 웹과 CLI에서 워크트리를 별도로 선택할 수 있다. | [T-560](work-items/T-560.ko.md), [T-580](work-items/T-580.ko.md) |
| Registry 간 의존성 | Windows 검증 | 다른 registry의 앱과 기타 노드를 하나의 DFS 계획에 포함하고 루트 세션에서 원래 체크아웃 기준으로 실행한다. 등록한 SDK discovery 연결은 실행 계획과 그래프에 포함된다. | [T-570](work-items/T-570.ko.md), [T-580](work-items/T-580.ko.md) |
| HTTP 관측 | 로컬 연결 하나 범위 구현 | CLI 기록, 두 워크트리 순차 실행, Verifier 비교, 의존성 그래프의 기준선·현재 결과 표시를 지원한다. | T-260, T-310 |
| 요청 단위 흐름 비교 | 로컬 Loki 범위 구현 | 두 워크트리의 HTTP·Kafka 이벤트를 비교하고 필수 이벤트 누락을 표시한다. | T-330 |
| 로컬 버그 수정 검증 | 버전 2 시나리오 범위 구현 | 초기·최종 상태와 지정한 실패의 수정 여부를 검사하고, 노드별 기동 증거를 저장한다. | T-350 |
| 워크트리 검증 스위트 | 대상·프로필 하나 범위 구현 | 새 세션으로 수정·회귀 검사를 실행하고 JSON과 Markdown 보고서를 작성한다. | T-360 |
| 요청 이벤트 횟수 | 요청에 연결된 이벤트 범위 구현 | 지정한 안정화 구간에서 필수·금지 효과의 횟수를 검사한다. | T-370 |
| 에이전트 자동화 | 부분 구현 | `check-suite`와 `verify-suite`가 상태를 변경하지 않는 사전 점검과 구조화된 진단을 공유한다. 대상 프로젝트의 전체 자동화는 진행 중이다. | T-380 |
| 에이전트 세션용 로컬 실행 환경 | Windows 검증 | 세션 CLI, 실시간 로그, 소유 인프라 RESET, 재접속 가능한 로컬 MCP 실행을 지원한다. | [T-600](work-items/T-600.ko.md), [가이드](agent-runtime.ko.md) |
| Devin 연동 | Windows에서 설정과 로컬 STDIO 검증 | 가이드에 Cloud VM의 CLI, Cloud와 Devin CLI의 플러그인 설치, 선택 STDIO MCP 등록을 정리했다. | [T-610](work-items/T-610.ko.md), [Devin 가이드](devin.ko.md) |
| 샌드박스 도그푸딩 | 로컬 Podman과 Spring Boot 검증 | registry 간 엔드포인트 별칭, 의존성 그룹, 읽기 전용 CLI·MCP 검사, Spring YAML을 통한 직접 Java 프로세스 실행을 지원한다. | [T-620](work-items/T-620.ko.md) |
| 샌드박스 생명주기 | Windows Podman·MCP 검증 | 같은 세션의 재시작과 재시도, 대상 앱 재시작, 시작 취소, 포트 단위 시작 대기, 두 종류 세션의 읽기 전용 진단을 지원한다. | [T-630](work-items/T-630.ko.md) |
| 샌드박스 health와 검증 | Windows·Podman 검증 | 실시간 readiness, 워커·브로커 로그, 마스킹된 전체 출력, 같은 시도 안의 독립 검증 실행을 지원한다. | [T-640](work-items/T-640.ko.md) |
| Devin 설정과 범위 | 구현 | 절대 Python 경로 설정 생성, 승인 워크트리 선택, 브로커 진단과 자동 기동, RESET 기본 미리보기를 지원한다. | [T-650](work-items/T-650.ko.md) |
| 에이전트 진단과 설정 증거 | Windows 검증 | 호스트 및 실행 진단, 승인 범위의 실행 대상 발견, 값 없는 환경 출처와 명시적 설정·파일 마스킹을 지원한다. | [T-660](work-items/T-660.ko.md) |
| Sandbox 회귀 검증 | macOS·Windows·Ubuntu CI 통과 | 네이티브 경로 처리, Podman 소유권과 정리, 시작 취소, 포트 충돌, health 저하와 MCP 재접속을 검증한다. | [T-670](work-items/T-670.ko.md) |
| Sandbox dual-stack 재시작 | 구현 | 소유한 dual-stack 리스너를 찾아 앱을 교체하고 별도 리스너를 보호한다. 이전 워크로드 기록이 남은 경우 그 실행 시도를 표시한다. | [T-680](work-items/T-680.ko.md) |
| Sandbox 증거와 Java 진단 | 구현 | RESET 전까지 시도별 Spring YAML을 보존하고, 이식 가능한 TCP 테스트를 사용하며, 직접 실행 Java를 호스트 도구와 별도로 보고한다. | [T-690](work-items/T-690.ko.md) |
| MCP 사용성과 샌드박스 성능 | 구현 | 간결한 탐색과 제한된 대기로 에이전트 호출을 줄였다. 대상 계획, 검증 조회와 Compose 사전 검사의 중복 작업을 줄였다. | [T-700](work-items/T-700.ko.md) |
| 샌드박스 포트 충돌 소유권 | 구현 | Check에 확인된 소유 세션을 호출자 범위에 맞춰 표시하고 충돌하는 새 기동을 차단한다. | [T-710](work-items/T-710.ko.md) |
| 에이전트·CI 프로젝트 검사 | 구현 | 로컬과 CI가 같은 명령으로 빠른 검사와 전체 검증을 실행하고 JSON 판정과 증거를 남긴다. | [T-720](work-items/T-720.ko.md) |
| 에이전트 코드 변경 검증 | 구현 | 일반 편집 과정에서 스킬과 MCP 지침이 검사를 호출하도록 안내한다. CLI와 MCP는 같은 스냅샷 실행기와 증거 형식을 사용한다. | [T-730](work-items/T-730.ko.md) |
| 검증 판정 신뢰성 | 구현 | 수정 전후 단언의 반복 일치, 필수 보고서, 장애 방향에서 관측된 트래픽을 확인한다. | [T-740](work-items/T-740.ko.md) |
| 증거 유효성 | 구현 | 과거 결과를 보존하고 현재 판정에는 같은 체크아웃·정책·시나리오 입력을 요구한다. | [T-750](work-items/T-750.ko.md) |
| 동작별 증거 | 구현 | 검토된 동작별로 필요한 검사를 지정하고 일부 실행에서도 동작과 전체 정책의 결과를 표시한다. | [T-760](work-items/T-760.ko.md) |
| 변경 영향 기반 검사 | 구현 | 검사별 추천 근거를 제공하고 일부 실행과 전체 정책 판정을 구분한다. | [T-770](work-items/T-770.ko.md) |
| 검증 정책 초기화 | 구현 | Gradle 래퍼와 JVM 테스트 소스를 찾고 검토용 모듈별 보고서 경로를 제안한다. | [T-780](work-items/T-780.ko.md) |
| 완료 시 검증 | 구현 | CLI와 MCP가 전체 정책 또는 선택한 동작의 완료를 확인하기 전에 현재 증거를 다시 검사한다. | [T-790](work-items/T-790.ko.md) |
| 검증 실행 효율 | 구현 | 검사별 체크아웃을 유지하면서 실행 안에서 Git 메타데이터를 재사용하고 간결하게 진행률을 조회한다. | [T-800](work-items/T-800.ko.md) |
| Verifier 첫 실행과 등록 | 구현 | 재고 데모에서 현재 Python을 사용한다. 모노레포 탐색 범위를 좁히고 브로커 갱신과 MCP 정책 등록을 안내하며 전체 체크아웃 비용을 기록한다. | [T-940](work-items/T-940.ko.md) |
| Verifier 승인과 운영 | 구현 | 실행 입력 지문을 확인하고 서비스 태스크를 제안한다. 전체 실행 시간을 제한하고 범위별 이력 조회와 선택적 정리를 제공한다. | [T-950](work-items/T-950.ko.md) |
| 모노레포 스냅샷과 registry 실행 경로 | 구현 | 검토 후 지정한 gitlink를 제외하고 registry 기반 프로세스 검사의 실행 파일 누락을 진단한다. | [T-960](work-items/T-960.ko.md) |
| Verifier sparse checkout | 구현 | 필요한 디렉터리를 검사별로 지정하고 제외된 변경 경로와 체크아웃 시간을 기록한다. | [T-970](work-items/T-970.ko.md) |
| Sparse checkout 호환성 | 구현 | sparse 검사에 Git 2.35 이상을 요구하고 cone과 루트 파일을 확인한다. Gradle 초안에 실행 JDK를 표시한다. | [T-980](work-items/T-980.ko.md) |
| 계획 진단과 실패 체크아웃 | 구현 | 계획에서 선언한 입력 누락을 표시한다. CLI와 MCP에서 성공하지 못한 검사의 원래 작업 디렉터리를 보존할 수 있다. | [T-990](work-items/T-990.ko.md) |
| 브로커 복구와 IDE 실행 안내 | 구현 | 수명 잠금을 유지하고 거부된 요청을 안전한 경우 한 번 재시도한다. 시작 진단과 debug-ready 세션의 IDE 실행 동작을 제공한다. | [T-1000](work-items/T-1000.ko.md) |
| 선택적 검증 | 구현 | 에이전트가 프로젝트의 관련 테스트부터 실행하도록 안내하고, CLI와 MCP에서 검사 범위 경고, 실행 문제, 검사별 판정을 표시한다. | [T-1010](work-items/T-1010.ko.md) |
| Gradle 헤드리스 실행 | 구현 | 초안 변환에서 검토된 Boot 앱의 process variant를 생성한다. 샌드박스가 선택한 JAR를 빌드·실행하고 readiness를 검사한다. | [T-1020](work-items/T-1020.ko.md) |
| 샌드박스 복구와 기동 전 진단 | 구현 | 소유권을 유지하며 세션을 보관하고, Spring 키를 스캔하며, 사라진 웹 선택을 복구한다. | [T-1030](work-items/T-1030.ko.md) |
| 공개 배송 견적 도그푸딩 | 구현 | 임시 체크아웃에서 등록, Spring 주입, Gradle 헤드리스 기동, 회귀 증거를 확인한다. HTTP 연결 시나리오는 기대 응답을 평가하고 Verifier는 Gradle JUnit의 인자 없는 메서드 이름을 매칭한다. | [T-1040](work-items/T-1040.ko.md) |
| 그림으로 보는 사용법 | 문서화 | [README](../README.ko.md)에서 실행 계획, 실제 대시보드, 배송 견적 검증을 설명한다. [상세 가이드](local-guide.ko.md)에 설정과 명령을 모았다. | [T-1050](work-items/T-1050.ko.md) |
| 배송 견적 첫 실행 | 구현 | [배송 견적](../examples/demo/parcel-quote/README.ko.md)의 `seed.py --verify`가 JDK 확인, HTTP 관측, 세션 정리, 수정 입증을 한 번에 수행한다. | [T-1060](work-items/T-1060.ko.md) |
| Compose 전 Gradle Boot JAR 빌드 | 구현 | 호스트 Gradle 빌드를 이미지 빌드 전에 실행하고 산출물과 실패를 검증한다. | [T-1070](work-items/T-1070.ko.md) |
| 에이전트 탐색과 진단 | 구현 | 대상별 variant, 간결 상태와 후속 호출, 최신 로그 및 선택한 검사 증거를 제공한다. | [T-1080](work-items/T-1080.ko.md) |
| 검증 체크아웃 일관성 | 구현 | import 서비스는 해당 스냅샷에서 실행하고 범위를 벗어난 프로젝트는 비교를 차단한다. | [T-1090](work-items/T-1090.ko.md) |
| JUnit 실행 증거 | 구현 | 보고된 건수와 미실행·건너뛴 테스트를 검사하고 불완전한 증거를 거부한다. | [T-1100](work-items/T-1100.ko.md) |
| 재시작 복구 | 구현 | 실패한 기동 시도 이후 실행 중인 그래프를 사용하여 복구한다. | [T-1110](work-items/T-1110.ko.md) |
| 포트 검증 | 구현 | Compose 호스트·컨테이너 포트 쌍과 호스트 주소 충돌을 검사한다. | [T-1120](work-items/T-1120.ko.md) |
| MCP 입력 및 worker 상태 | 구현 | 기본 입력을 일관되게 해석하고 검증 worker 종료를 감지한다. | [T-1130](work-items/T-1130.ko.md) |
| 검증 범위 증거 | 구현 | 간결 상태와 gate 응답에서 제외된 변경을 확인한다. | [T-1140](work-items/T-1140.ko.md) |
| 등록과 스킬 동기화 | 구현 | 생성된 registry에 소스 루트를 기록하고 설치된 등록 가이드를 갱신한다. | [T-1150](work-items/T-1150.ko.md) |
| 런타임 모듈 책임 | 구현 | 기존 진입점을 유지하면서 검증된 단위로 책임을 분리한다. | [T-1160](work-items/T-1160.ko.md) |
| 한 번에 실행 및 검증 결과 받기 | 구현 | CLI와 MCP에서 지정한 시간만큼 기다려 실행 상태 요약 또는 해당 검증 결과를 한 번에 받는다. | [T-1170](work-items/T-1170.ko.md) |
| 마스킹 로그 처리와 검색 | 구현 | 들어온 로그를 묶어 기록하고 여러 노드의 마스킹된 로그를 커서로 이어 검색한다. | [T-1180](work-items/T-1180.ko.md) |
| 의존 경로 진단과 시작 단계별 시간 | 구현 | 문제 의존성을 찾고 이번 시도에서 끝난 시작 단계의 소요 시간을 보여준다. | [T-1190](work-items/T-1190.ko.md) |
| 샌드박스 통합 검사 분리 | 구현 | 예제 준비가 실패해도 실제 Podman, Gradle, MCP를 검사하며 전체 검증 실패를 유지한다. | [T-1200](work-items/T-1200.ko.md) |
| 샌드박스 병렬 기동 | 구현 | 독립 의존성을 제한된 동시 실행으로 기동하며 의존성 준비와 롤백을 보장한다. | [T-1210](work-items/T-1210.ko.md) |
| 실행 환경 재사용 | 구현 | 같은 입력의 세션을 찾고 실제 의존성 설정과 준비 상태가 일치할 때 의존성을 유지하며 대상을 교체한다. | [T-1220](work-items/T-1220.ko.md) |
| 오프라인 데이터 스냅샷 | 구현 | 정지 세션의 이름 있는 볼륨과 작업 공간을 저장하고 검증된 복원을 미리보기 및 복구하며 RESET 후에도 저장본을 유지한다. | [T-1230](work-items/T-1230.ko.md) |
| 독립 Podman 프로젝트 | 구현 | 준비된 노드를 효율적으로 선택하고 독립 Compose 기동을 중첩하며 소유권 검사를 묶는다. | [T-1240](work-items/T-1240.ko.md) |
| 영속 데이터 작업 | 구현 | 독립 스냅샷 워커, 진행 상태, 제한 대기, 재연결 작업 및 중복 접수 방지를 제공한다. | [T-1250](work-items/T-1250.ko.md) |
| 안전한 복원 준비 | 구현 | 저장 공간 변경 전 준비된 작업 공간을 검증하고 중단된 교체를 복구한다. | [T-1260](work-items/T-1260.ko.md) |
| 로그 수집 안정성 | 구현 | 비정상적으로 긴 줄을 제한하고 일반 출력을 마스킹해 보존하며 저장 실패를 보고한다. | [T-1270](work-items/T-1270.ko.md) |
| 샌드박스 저장 공간 인벤토리 | 구현 | 범위 내 로컬 파일 용량을 측정하고 새 미리보기 토큰으로 정지 세션의 노드 로그를 정리한다. | [T-1280](work-items/T-1280.ko.md) |
| 영속 샌드박스 정리 | 구현 | 연결이 끊겨도 STOP과 확인된 RESET을 추적하고 진행 상황을 보고하며 중단된 정리를 복구하도록 한다. | [T-1290](work-items/T-1290.ko.md) |
| 기동 및 롤백 오류 식별 | 구현 | 기동 실패 시 실패 노드와 정리 오류 진단을 보존한다. | [T-1300](work-items/T-1300.ko.md) |
| 프로세스 정리와 세션 상태 동시 접근 | 구현 | 좀비 프로세스를 기다리지 않고 일시적인 경로 조회 오류를 재검사한다. | [T-1310](work-items/T-1310.ko.md) |
| 샌드박스 검증 증거 재확인 | 구현 | 저장된 관측 결과, 보고서와 기준 파일을 조회 시 재검사하고 근거가 부족하면 기존 판정을 기록으로만 표시한다. | [T-1320](work-items/T-1320.ko.md) |
| 최신 검증 조회 비용 개선 | 구현 | 상태 조회 시 최신 실행만 읽고 요청 손상 시 과거 결과로 대체하지 않는다. | [T-1330](work-items/T-1330.ko.md) |
| 실행 시도별 데이터 작업 구분 | 구현 | 재시작 후 이전 데이터 요청 ID 재사용을 차단하고 과거 결과를 구분한다. | [T-1340](work-items/T-1340.ko.md) |
| 볼륨 복구 검사의 준비 상태 진단 보존 | 구현 | 복원 검사에서 준비 상태 실패 시 전체 상태를 남긴다. 간헐적인 CI 실패 원인은 미확정이다. | [T-1350](work-items/T-1350.ko.md) |
| Gradle configure-on-demand에서 Boot JAR 준비 | 구현 | 태스크 선택 전에 지정된 프로젝트에 JAR 준비 태스크를 등록한다. | [T-1360](work-items/T-1360.ko.md) |
| Spring 설정과 스냅샷 저장소 사전 검사 | 구현 | 기동 전에 로컬 Spring import를 해석하고 익명 Compose 볼륨 경로를 표시한다. | [T-1370](work-items/T-1370.ko.md) |
| variant 전환과 마이그레이션 리허설 | 구현 | 워크로드를 하나씩 재시작하고 이식 가능한 설정으로 같은 체크아웃의 variant 조합을 검증한다. | [T-1380](work-items/T-1380.ko.md) |
| Linux 프로세스 식별 안정화 | 구현 | 새 실행 소유권 기록에 커널 시작 틱과 부팅 ID를 사용한다. | [T-1390](work-items/T-1390.ko.md) |
| Kafka 관측과 시나리오 초안 | 구현 | 소유 Kafka의 체크포인트와 레코드 오프셋을 확인하고 무결한 HTTP 증거에서 기대값 초안을 만든다. | [T-1400](work-items/T-1400.ko.md) |
| 앱 직접 사용을 통한 HTTP 시나리오 녹화 | 구현 | 실행 중인 앱의 로컬 HTTP 요청과 응답으로 독립 검증 사례를 만들고 검토 후 재실행한다. | [T-1410](work-items/T-1410.ko.md) |
| 운영체제별 녹화와 재실행 검수 | 구현 | 녹화 시 선택한 variant를 재실행에 적용하고 묶음 저장 오류와 응답 증거 불일치를 처리한다. | [T-1420](work-items/T-1420.ko.md) |
| 재실행 오판 방지 | 구현 | 검증 증거와 재시도 입력, 기준 호환성, Spring 필수 참조를 검사하고 응답 검증 범위를 표시한다. | [T-1430](work-items/T-1430.ko.md) |
| 재사용 시 의존성 입력 변경 감지 | 구현 | 대상 재시작 전에 읽기 전용 바인드, Python 진입 파일과 명시한 소스 경로를 확인한다. | [T-1440](work-items/T-1440.ko.md) |
| 순서가 있는 HTTP 요청 재실행 | 구현 | 응답 ID와 선택한 업무 헤더로 한 사례 안에서 요청을 연결하고 단계별로 검증한다. | [T-1450](work-items/T-1450.ko.md) |
| 업무 ID로 Kafka 발행과 소비 대조 | 구현 | 동일 요청의 메시지 식별자 일치와 중복 여부를 검사한다. | [T-1460](work-items/T-1460.ko.md) |
| 기동 전 VDC별 Spring 설정과 스냅샷 준비 검사 | 구현 | VDC별 설정을 대조하고 Gradle 중첩 모듈과 소유권이 없는 볼륨을 검증한다. | [T-1470](work-items/T-1470.ko.md) |
| 대상 앱과 그룹 멤버의 실행 환경 전환 | 구현 | reuse에서 선택한 앱의 variant 변경과 기본값 복귀를 지원한다. | [T-1480](work-items/T-1480.ko.md) |
| 모듈별 VDC 마이그레이션 키 집계 | 구현 | 위치 표시 한도를 넘어도 모듈별 키와 참조 횟수를 보고한다. | [T-1490](work-items/T-1490.ko.md) |
| 선언형 fixture 준비와 Spring 기본값 검사 | 구현 | 가져온 registry의 fixture와 의존 모듈의 설정을 해석한다. | [T-1500](work-items/T-1500.ko.md) |
| 브로커 소스 변경 감지와 Spring 추가 설정 파일 검사 | 구현 | 커밋 전 소스 편집을 감지하고 명시된 classpath 설정을 읽는다. | [T-1510](work-items/T-1510.ko.md) |
| 단일 노드 etcd와 세션별 데이터 복원 예제 | 구현 | etcd 직접 실행과 네 서비스 데이터 복원을 Podman에서 확인했다. | [T-1520](work-items/T-1520.ko.md) |
| 장기 실행 MCP와 CLI의 세션 조회 일치 | 구현 | 어댑터와 브로커의 변경 사항, 세션·프로세스 식별 정보를 제공한다. | [T-1530](work-items/T-1530.ko.md) |
| 로컬 설정 정책과 Redis 연동 게이트웨이 검증 | 구현 | 로컬 정책, Redis 파일 쌍과 검토한 HTTP 케이스 8개를 검사한다. | [T-1540](work-items/T-1540.ko.md) |
| 준비 상태와 검증 증거 | 구현 | Podman의 실제 소유권과 상태를 확인한다. 보고서 패턴마다 실행 증거가 필요하다. 이전 버전의 결과는 새로 검증해야 승인한다. | [T-810](work-items/T-810.ko.md) |
| 실행 복구와 검증 기록의 일관성 | 구현 | 전체 재시작 시 삭제된 노드를 정리한다. 손상된 세션 기록을 별도로 표시한다. 편집기는 상위 registry 변경을 감지하고, Verifier는 정책과 저장된 판정을 검사한다. Windows 워커는 창을 숨겨 실행한다. | [T-820](work-items/T-820.ko.md) |
| Verifier 실행 복구 | 구현 | CLI와 MCP에서 체크아웃과 정책별로 최근 실행을 조회한다. 승인 시 작업 기준 커밋을 지정할 수 있다. Windows에서 시작 전에 브로커의 저장 경로를 대조한다. | [T-830](work-items/T-830.ko.md) |
| 비교 입력과 판정 일관성 | 구현 | 샌드박스 요청 접수 시 기준 기록을 보존한다. Verifier가 JUnit 실패·오류 합계를 개별 테스트 기록과 대조한다. | [T-840](work-items/T-840.ko.md) |
| 에이전트 검증 로드맵 | 구현 | 우선순위 8개를 문서의 범위에 맞춰 구현하고 재현 증거를 기록했다. | [T-850](work-items/T-850.ko.md) |
| JUnit 테스트 보존 | 구현 | 모듈별 보고서 디렉터리, 클래스, 이름과 통과 건수를 대조하는 선택 검사를 제공한다. | [T-860](work-items/T-860.ko.md) |
| PIT 변이 검출 보존 | 구현 | 같은 수정본 코드에서 기준 테스트와 수정본 테스트를 비교해 변이 검출 손실을 차단한다. | [T-865](work-items/T-865.ko.md) |
| JVM 아키텍처 규칙 | 구현 | 외부 위반 저장소 복사본으로 검토된 ArchUnit 테스트를 실행해 신규 의존성과 순환을 탐지한다. | [T-870](work-items/T-870.ko.md) |
| HTTP 서비스 호환성 | 검토된 경로 한 개에 구현 | OpenAPI 변경과 소비자·제공자의 네 가지 조합을 확인한 뒤 승인한다. | [T-880](work-items/T-880.ko.md) |
| 전체 테스트 환경 | Windows 검증 | 새 체크아웃에서 13단계를 모두 통과했다. Python 테스트 150개를 건너뛰지 않고 실행했으며 실제 쇼핑몰 스위트와 JVM 검증도 통과했다. | T-390 |
| 웹 대시보드 | Windows Chrome 검증 | 프로젝트, 실행 현황, 의존성 그래프, 워크트리 검증을 웹에서 확인할 수 있다. | T-400 |
| 저장된 검증 기록 | 구현 | 프로젝트별 웹 실행 기록을 다시 열어 시나리오별 판정, 차이, 관측 기록을 확인한다. | T-410 |
| 웹 서버 종료 | 구현 | 대시보드에서 확인 후 로컬 서버를 종료한다. 진행 중인 작업이 있을 때는 종료를 차단한다. | T-430 |
| 컨테이너 준비 상태 | 구현 | 앱의 Compose 의존성은 Registry 준비 조건으로, 실행 중인 전체 컨테이너는 Podman 헬스체크로 관측한다. | T-450, T-580 |
| 컨테이너 재검색 | 재시작 검증 | 실행 중인 Compose 일치 항목이 없으면 전체 실행 목록을 표시하고 브라우저의 선택을 복원한다. | T-500, T-580 |
| 그래프 실행 상태 | 구현 | 의존성 그래프에서 선택한 앱 또는 전체 앱 범위에 실행 중인 Compose 노드를 표시한다. | T-460 |
| 준비 및 종료 완료 | 구현 | 그래프의 현재 Compose 준비 상태, 채워진 준비 진행률, 자원별 종료 결과를 표시한다. | T-470 |
| 쇼핑몰 모노레포 데모 | 구현 | Gradle JVM 서비스 여섯 개가 인프라를 공유하고 가격 서비스를 대체할 수 있다. | T-270 |
| 쇼핑몰 데모 Vault와 로그 | 구현 | Pricing의 두 실행 방식까지 포함해 앱 여섯 개가 각자의 Vault 경로를 읽는다. Loki에서 요청 ID로 주문 HTTP 호출과 Kafka 이벤트를 찾을 수 있다. | T-280, T-290 |
| 실행과 비교 리뷰 수정 | 구현 | 기본 레지스트리 세션 통합, Compose 포트 검사, 로컬 프로세스 진단, 선택한 HTTP 쿼리 비교, Verifier 원본 배열 인덱스 제외를 반영했다. | T-300 |
| 사용자 정의 이름 해석 | 구현·부분 검증 | macOS·Windows hosts 미리보기·적용·복원과 이름 해석 확인. 관리자 시스템 파일 적용 검증 남음 | T-070, T-160 |
| macOS·Windows 시작 | 구현·부분 검증 | macOS Finder 실행 파일, Windows VBS, 두 OS의 CI. Finder 실기기 확인 남음 | T-160 |
| 모드별 하위 그래프 선택 | 완료 | 프로필의 노드별 variant를 실행 요청에서 바꾸고 계획·그래프·주입에 반영 | T-080 |
| 세션·실패 복구·데이터 정책 | 소유권 범위 완료 | 포트, 외부 Compose 서비스, Podman 연결을 확인한다. 소유 자원을 역순으로 종료하고 복구 시 오래된 세션 기록을 보관한다. | T-050, T-090, T-580 |

스킬의 `registration-draft.json`은 검토용 산출물이다. 검토한 단일 프로필을 `draft-convert`로 새 실행 후보에 옮길 수 있다. IntelliJ Application은 `ide-tool`이 출력하는 External Tool로 실행 전 의존성을 준비할 수 있다. [T-100](work-items/T-100.ko.md) · [T-120](work-items/T-120.ko.md)

## 3. 코드와 자료 위치

| 위치 | 책임 |
|---|---|
| [injector.py](../injector.py) | 현재 POC의 설정 해석·XML 생성·Compose 호출·Java 실행 |
| [tests/test_injector.py](../tests/test_injector.py) | 설정·생성 결과·Vault opt-in/서비스 선택 검사 5개 |
| [schemas/registry-v1.schema.json](../schemas/registry-v1.schema.json) | 실행용 등록 v1.0의 구조 계약 |
| [schemas/registry-v1.1.schema.json](../schemas/registry-v1.1.schema.json) | Spring 설정용 v1.1 확장 |
| [injector_core/runtime.py](../injector_core/runtime.py) | prepare/stop 실행·세션·readiness |
| [injector_core/web.py](../injector_core/web.py) | 로컬 클릭 화면 서버·job API |
| [injector_core/rendering.py](../injector_core/rendering.py) | 생성 YAML·IntelliJ XML |
| [injector_core/registry.py](../injector_core/registry.py) | 임의 프로젝트의 등록 로딩·참조 검증 |
| [tests/test_registry.py](../tests/test_registry.py) | 로더·검증 CLI 검사 15개 |
| [examples/demo/config/project.json](../examples/demo/config/project.json) | 데모 전용 설정 |
| [examples/demo/src/main/java/poc](../examples/demo/src/main/java/poc/) | 메인 앱과 Catalog |
| [examples/demo/docker](../examples/demo/docker/) | Compose, 앱 Dockerfile, WireMock 매핑 |
| [skills/injector-register-monorepo](../skills/injector-register-monorepo/) | 저장소에서 유지하는 등록 스킬 원본 |

로컬 스킬 폴더에 설치한 사본은 Git에 포함되지 않는다. 스킬 수정 시 저장소 원본을 기준으로 사본을 동기화하고 검증한다.

## 4. 검증 수준

- 11월 21일 Windows 리뷰에서 Spring Boot와 WireMock Vault를 포함한 Python 테스트 130개와 웹 테스트 5개가 통과했다. 임시 Docker 및 Java 검증으로 데모의 두 프로필과 PostgreSQL 쿼리를 확인했다. 세부 근거는 T-090부터 T-120까지의 작업 문서에 있다.
- 자동 검증: Windows에서 실제 Spring Boot와 WireMock Vault를 포함해 113개 통과. Linux에서 런타임 16개 통과.
- 수동 통합 검증: CLI dummy/real과 화면 API dummy 전환으로 실제 Docker 의존성 준비·정리를 확인했다. 생성 XML의 인자·환경으로 Java Main→실제 Catalog 응답도 확인했다.
- IntelliJ: 기존 데모 Debug는 분리 전 검증. Spring XML은 생성·파싱을 검증하고, 동일 JVM 인자로 실제 Boot 앱을 확인했다. 새 XML의 IDE UI 실행은 미수행.
- 스킬: 형식·상대 링크, 데모 실행 계획과 Spring 설정 채널, Gradle 경로 재매핑과 미확인 설정이 있는 부분 등록 절차를 확인했다. 독립적인 스킬 실행과 실제 업무 모노레포 적용 검증은 남아 있다.

환경과 과거 절차는 [기존 검증 이력](validation-history.ko.md), 작업별 최신 결과는 인덱스의 해당 작업 문서를 따른다. 이전 검증을 현재 실행 환경의 정상 동작 보장으로 해석하지 않는다.

## 5. 현재 인계

[T-850](work-items/T-850.ko.md) 에이전트 검증 로드맵의 각 항목을 문서에 명시된 범위로 구현했다.

Wing에서 gitlink 제외 경로를 검토한 뒤 모듈 검사 하나를 다시 실행하고 실제 체크아웃 시간을 기록한다. [T-960](work-items/T-960.ko.md#재개-지점)
Wing 현장 보고는 processor 모듈을 다뤘다. 실행 환경에 검토한 JDK를 설정한 뒤 전체 스위트 정책을 실측하고 동일 리비전에서 전체와 sparse 결과를 비교한다. [T-980](work-items/T-980.ko.md#wing-현장-보고와-다음-실행)

- macOS와 Windows에서 같은 로컬 UI를 사용한다. registry 편집은 T-170, 의존성 그래프는 T-180에 기록했다.
- 독립 샘플에서 등록과 혼합 실행을 확인했다. 업무 모노레포와 macOS IntelliJ에서 같은 흐름을 실제로 확인한다. [T-110](work-items/T-110.ko.md) · [T-120](work-items/T-120.ko.md)
- 다음 작업에 필요한 사용자 입력: 현재 없음. 실제 업무 모노레포가 제공되기 전까지 로컬 fixture로 모델을 검증할 수 있다.
- 남은 제품 결정: D-01~D-09는 공통 설계의 미결정 표를 참고한다. 필요한 결정은 해당 T-ID에서 이유를 기록하고 처리한다.
- 런타임 상태: 이 문서에 기동 상태를 고정 기록하지 않는다. 재개 시 확인한다.

## 6. 작업 종료 때 갱신할 인계 항목

진행한 작업 문서에 완료한 산출물, 실제 실행한 검증, 미해결 문제, 다음 조치를 남긴다. 작업 도중 중단되면 수정 파일·실패한 명령·재현 방법도 같은 문서에 기록한다. 인덱스와 이 전체 요약을 함께 갱신한다.
