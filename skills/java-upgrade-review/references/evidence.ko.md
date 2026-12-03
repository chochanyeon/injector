# Java 업그레이드 리뷰 근거

**[English](evidence.md)** · 한국어

## 기존 도구 결과 활용

| 입력 | 확인할 것 |
|---|---|
| 공식 릴리스 자료, 가이드, Renovate·Dependabot PR | PR에서 후보 버전, diff, 공식 링크를 찾는다. 아티팩트와 업스트림의 대응, 버전별 주장은 게시자 자료로 확인한다. 공개 호환 점수의 실행 범위를 기록한다. 여러 아티팩트가 공유하는 가이드는 한 번 인용한다. [Renovate Maven](https://docs.renovatebot.com/modules/datasource/maven/) · [Dependabot 점수](https://docs.github.com/en/code-security/concepts/supply-chain-security/dependabot-security-updates#about-compatibility-scores) |
| Gradle 보고서·잠금, Maven tree·effective POM | 확인 가능한 모듈, 구성·scope, 프로필, 선택 버전과 이유를 남긴다. POM과 BOM은 버전 관리 근거다. 해당 범위의 기존 그래프나 잠금 파일로 실제 선택을 확인한다. 런타임이나 후보 자료가 빠지면 명시한다. [Gradle 그래프](https://docs.gradle.org/current/userguide/graph_resolution.html) · [Maven tree](https://maven.apache.org/plugins/maven-dependency-plugin/examples/tree-mojo.html) |
| OpenRewrite 레시피 정의 또는 저장된 dry run | 정확한 레시피 버전, 출발 버전, 매칭 타입과 설정 키를 읽는다. 제공된 패치의 변경 경로를 확인한다. 필요하면 하위 레시피까지 읽고 일치 조건을 영향 조사에 활용한다. [레시피 카탈로그](https://docs.openrewrite.org/recipes/) |
| japicmp·Revapi 보고서 | 비교된 JAR, 완전한 타입명, 멤버, 심각도, 소스·바이너리 영향이 현재 업그레이드와 일치하는지 확인한다. 사용처를 별도로 조사한다. 클래스패스 공백은 근거의 한계로 남긴다. [japicmp](https://siom79.github.io/japicmp/CliTool.html) · [Revapi](https://revapi.org/) |
| Linkage Checker·Maven Enforcer 결과 | 소비 모듈, 심볼, 클래스패스와 리비전을 연결한다. 의존성 수렴은 선언된 정책에 대해 해석한다. 기준선의 오류나 별도 scope의 결과는 해당 범위로 표시한다. [Linkage Checker](https://github.com/GoogleCloudPlatform/cloud-opensource-java) · [Enforcer](https://maven.apache.org/enforcer/enforcer-rules/dependencyConvergence.html) |
| CycloneDX SBOM, 의존성 무결성 및 OSV 보고서 | 좌표·PURL·버전·scope를 맞춘다. 권고, 영향 구간, 조회일과 후보 증거를 기록한다. 무결성, 구성 목록, 보안 권고의 근거를 별도로 해석한다. [CycloneDX Maven](https://cyclonedx.github.io/cyclonedx-maven-plugin/) · [Gradle 무결성 검증](https://docs.gradle.org/current/userguide/dependency_verification.html) · [OSV Scanner](https://google.github.io/osv-scanner/supported-languages-and-lockfiles/) |
| Pact 계약, Testcontainers 픽스처, Verifier 관측, JMH 결과 | 계약과 픽스처로 확인할 시나리오를 찾는다. 기존 관측 결과의 리비전·프로필·환경·커버리지를 기록한다. 과거 벤치마크는 동일한 실행 조건에서 해석한다. [Pact](https://docs.pact.io/getting_started/provider_verification) · [Testcontainers](https://java.testcontainers.org/) · [JMH](https://openjdk.org/projects/code-tools/jmh/) |

자료 식별자와 버전 또는 리비전을 남긴다. `reference`에는 공개 URL 또는 사용자에게 받은 로컬 자료 이름을, `detail`에는 추출한 범위를 기록한다. 실제로 읽은 자료만 사용한 도구로 표시한다. 공유 보고서는 필요한 근거만 저장한다.

## 보고서 형식

- `schemaVersion`은 `1`이다. `reviewedRevision`은 확인한 체크아웃을 나타낸다. 미커밋 변경이 영향을 줬다면 별도로 설명한다. `scopes`는 `/`를 쓰는 저장소 상대 파일·디렉터리 목록이다.
- `targets`는 고유한 `id`, `coordinate`, `baseline`, `candidate`, `versionBasis`, `locations`, `sourceIds`, `coverage`, `coverageNote`를 가진다. `versionBasis`는 **기준** 버전의 근거이며 `declared`, `resolved`, `unconfirmed` 중 하나다. `resolved`에는 `dependency-graph` 출처가 필요하다. `candidate`는 요청된 버전이다. 후보 그래프 근거는 `coverageNote`나 검토 항목에 기록한다. 자료 범위는 `complete`, `partial`, `unavailable`로 기록한다. 실제로 확인한 릴리스 계열·패치와 계열이 겹치는 구간을 기록한다. 자료가 부족하거나 기준 버전이 미확인된 대상은 공백 기록에 연결한다.
- `sources`는 고유한 `id`, `kind`, `reference`, `detail`을 포함한다. `kind`에는 `release`, `migration`, `recipe`, `update-pr`, `dependency-graph`, `api-diff`, `linkage`, `policy`, `sbom`, `advisory`, `contract`, `observation`, `benchmark` 등을 쓴다.
- `findings`는 `title`, `priority` (`high`, `normal`, `low`), `applicability` (`observed`, `possible`, `not-applicable`), `action`, `targetIds`, `sourceIds`, `locations`로 기록한다. `observed`는 소스 사용을 확인한 경우다. `possible`은 소스나 실행 확인이 더 필요한 경우다. `not-applicable`은 조사 범위의 제외 근거를 남긴다.
- 위치에는 `path`, 1부터 시작하는 `line`, 짧은 `literal`을 넣는다. 주변 문맥을 직접 확인한다. `gaps`는 `missing`, `impact`, `next`, `targetIds`로 기록한다.

`locate`는 JSON을 포함한 지원 확장자의 추적 파일과 무시되지 않은 작업 트리 파일을 조사한다. 확장자에서 제외된 파일 수, 건너뛴 파일, 검색어별 전체 줄 수, 출력 제한 여부, 위치를 반환한다. 다른 파일이나 의미 분석은 해당 경로를 직접 읽어 확인한다. `check`는 보고서 구조, 근거 참조, 현재 파일에서 위치와 문자열의 일치를 검사한다.
