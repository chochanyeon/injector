# 코드 변경 검증

**한국어** · [English](change-verification.md)

## Verifier 사용 시점

일반 변경에는 프로젝트에서 변경과 관련된 테스트부터 실행한다. 사용자가 요청하거나 저장소 정책이 요구하거나, 기준본과 수정본 비교 또는 등록된 여러 서비스에서의 재현처럼 추가 증거가 필요하면 Verifier를 사용한다. 전체 정책이나 PIT처럼 비용이 큰 검사는 요청이나 요구 사항에 따라 실행한다. 팀의 필수 검사는 CI 정책으로 관리한다.

[Injector 플러그인](devin.ko.md)을 설치하고 `verify-code-changes` 스킬을 사용한다. 다른 에이전트를 쓰는 저장소라면 `AGENTS.md`에 같은 사용 기준을 적는다. Verifier를 실행한 경우 관련 동작이나 검사별 결과, 확보하지 못한 증거, 실행 ID를 보고하도록 한다.

대상 체크아웃의 검토된 검증 정책을 준비한다. [Gradle 예제](../verifier/change-policy.example.json)를 시작점으로 삼고 대상 프로젝트의 래퍼, 테스트 태스크와 XML 출력을 켠 PIT 설정을 사용한다. MCP를 승인된 체크아웃과 정책에 연결한다. 검토된 소스, 명령과 테스트 대역을 사용한다. 테스트는 실행 계정의 권한으로 동작한다.

```sh
python3 /path/to/injector/scripts/devin_setup.py --change-only
python3 /path/to/injector/scripts/devin_setup.py --change-only --check --project /path/to/project --change-policy /path/to/policy.json
python3 /path/to/injector/scripts/devin_setup.py --change-only --mcp-config --project /path/to/project --change-policy /path/to/policy.json
```

기준 커밋을 고르기 전에 `verify-change doctor --project PROJECT --policy POLICY` 또는 `change_doctor(project)`로 검사 목록과 동작별 요구 사항을 확인한다. 위 설치 검사에서는 같은 결과가 `changeDiagnostics`에 들어 있다. 빌드 실행 없이 Git 체크아웃, 인덱스 충돌, 정책, 운영체제별 명령과 시나리오 파일을 점검한다. `ready`는 이 사전 조건의 충족을 의미한다. 태스크 이름과 실제 런타임 의존성, 테스트 결과는 계획한 검사를 실행해서 확인한다.

생성된 STDIO 설정은 에이전트가 실행되는 머신에 등록한다. 기존 Injector sandbox MCP가 같은 체크아웃을 사용한다면 기존 설정 플래그에 `--change-policy`를 추가해 같은 서버에서 `change_*` 도구를 제공할 수 있다. Windows에서 MCP 클라이언트가 Job Object를 사용한다면 세션 셸에서 `injector.py sandbox broker start`를 먼저 실행한다. Injector를 업데이트했다면 실행 중인 브로커를 갱신한다. `INJECTOR_VERIFIER_DATA`를 지정할 때 중계 프로세스, CLI, MCP에 같은 값을 사용한다.

Codex CLI에서는 `codex mcp add verifier -- <command> <args...>`에 생성된 절대 실행 경로와 인자 목록을 넣어 등록한다. 에이전트의 스킬 폴더에 스킬을 설치하거나 위의 저장소 지침을 사용한다. [Codex MCP 설정](https://learn.chatgpt.com/docs/extend/mcp?surface=cli#configure-with-the-cli)

## 정책

Gradle 모노레포에서는 `python injector.py verify-change init --project SERVICE_DIRECTORY`로 시작한다. 서비스 디렉터리의 래퍼를 우선하고, 이어서 하위 디렉터리의 래퍼와 가장 가까운 상위 빌드를 찾는다. 후보가 여럿이면 `buildRootCount`에 전체 수를, `buildRoots`에 최대 8개 경로를 표시한다. Git 루트 기준 상대 경로를 `--build-root`에 넘겨 빌드를 선택한다. 상위 빌드에 포함된 서비스에서는 해당 서비스의 보고서만 담고, 일반적인 Gradle 설정 선언에서 모듈을 확인하면 모듈 경로를 포함한 태스크를 제안한다. 사용자 지정 경로는 태스크를 확인한 뒤 `--task :orders:test`처럼 직접 지정한다. 빌드 전체 초안은 체크아웃 또는 빌드 디렉터리에서 생성한다. 응답의 `project`는 `doctor`, `run`, MCP에 사용할 Git 루트다. 초안의 소스 세트, 테스트 태스크와 XML 경로를 확인한 뒤 정책을 저장한다. 플러그인의 `initialize-verifier-policy` 스킬이 검토와 PIT, 서비스 시나리오, 의존성 추가를 안내한다.

검사마다 고유한 `id`와 `kind`를 지정한다. 명령 기반 검사에는 `command.posix`와 `command.windows` 인자 배열, 체크아웃 기준 `reports` XML 패턴, 선택 항목인 `timeoutSeconds`를 지정한다. 실행 전 비어 있는 보고서 경로를 사용한다. Gradle 반복 테스트는 캐시를 끄고 태스크를 다시 실행하도록 설정한다.

`init`은 `gradleRuntime`에 일반적인 wrapper 배포 버전과 `JAVA_HOME` 또는 PATH에서 선택된 실행 Java를 표시한다. wrapper 설정 파일을 읽고 Java를 직접 검사한다. 초안 실행 전에 두 버전이 프로젝트가 지원하는 조합인지 확인한다. JDK를 고정해야 하는 검사는 워커를 시작하는 셸이나 브로커에 `JAVA_HOME`을 설정하고, 다른 필수 입력과 함께 검사 정책의 `environmentInputs`에 추가한다. [Gradle Java 호환성](https://docs.gradle.org/current/userguide/compatibility.html#java_runtime)

워커는 검사별로 Python 런타임과 상속한 환경을 지문화한다. 셸 내부 상태를 나타내는 변수는 제외한다. 검사가 참조하는 변수 범위를 좁히려면 `environmentInputs`에 변수 이름을 한 개 이상 지정한다. 지정된 변수는 모두 있어야 한다. 외부에서 제공하는 JDK, 서비스, 설정이 결과에 영향을 준다면 해당 버전 식별자를 포함한다. 보고서에는 키를 사용한 다이제스트를 남기고 비교 키는 실행 디렉터리에 보관한다. 검사 명령이 로그에 출력하는 값은 별도로 검토한다.

`plan`과 `change_plan`은 선택한 검사에 필수 변수가 빠지면 `missing_execution_input`을 반환하며 상태는 `planned`로 유지한다. `doctor`는 정책을 진단하고 워커의 실행 환경에도 필수 변수가 없으면 실행이 차단된다. Windows MCP는 브로커가 실행 중이면 해당 환경을 기준으로 계획한다.

큰 체크아웃에서는 `change_run(checks=[...])` 또는 `verify-change run --check CHECK_ID`로 검토한 모듈 태스크 하나부터 실행한다. `change_evidence` 또는 CLI의 상세 `status`에서 `candidateSnapshotSeconds`와 검사별 `timing`의 `checkoutCount`, `checkoutSeconds`, 전체 `elapsedSeconds`를 확인한다. 검사에 sparse 범위를 지정하지 않으면 매 시도에 전체 Git 트리를 체크아웃한다. 이 측정값으로 개별 Gradle 실행의 제한 시간과 실행 범위를 넓혔을 때의 소요 시간을 가늠한다. `repeat` 지원 검사에서 완료 판단에 증거를 쓰기 전에 반복별 결과를 확인한다.

큰 모노레포에서는 검사 객체에 `"sparseCheckout": ["services/wing", "libs/shared", "gradle", "build-logic"]`처럼 검토한 디렉터리를 지정할 수 있다. 루트와 각 상위 디렉터리의 직속 파일도 포함된다. Gradle wrapper, 공통 모듈, `includeBuild` 및 settings 파일이 요구하는 프로젝트 디렉터리까지 고려해 범위를 정한다. `paths`와 `modules`는 검사 선택에 쓰이며 체크아웃 범위는 `sparseCheckout`에서 정한다.

sparse 검증에는 Git 2.35 이상이 필요하다. `doctor`, 계획, 실행은 PATH에서 선택된 Git을 확인한다. `sparse_git_unsupported`가 반환되면 실행 셸의 PATH 앞에 지원하는 Git을 배치하거나 그 환경에서 Windows 브로커를 갱신한다. 스냅샷은 수정본을 적용하기 전에 cone 모드와 추적 중인 루트 파일을 확인한다. 이 확인 절차가 추가되기 전에 남긴 sparse 증거로 승인하려면 다시 실행한다. [Git 2.35 릴리스 노트](https://github.com/git/git/blob/v2.35.0/Documentation/RelNotes/2.35.0.txt#L70-L71)

기준본과 수정본에 같은 범위를 적용한다. 범위 밖 gitlink는 별도 제외 설정 없이 생략된다. 범위 안 gitlink에는 `excludeGitlinks` 검토 규칙이 적용된다. 선언한 테스트 파일, OpenAPI 문서 또는 확인 가능한 실행 파일이 범위 밖이면 계획을 차단한다. 상세 결과의 `checkoutMode`는 `full`, `sparse`, `mixed` 중 하나다. 각 sparse 결과에는 범위와 `outsideSparseCheckout`이 있어 비교에서 제외된 변경 건수와 최대 50개 경로를 확인할 수 있다. 전체 수정본의 지문은 계속 기록한다. `checkoutCoverage`에는 선택한 체크아웃 중 하나 이상에 포함된 변경 파일과 모든 체크아웃에서 제외된 파일이 기록된다. 간결 상태에는 검사별 제외 정보와 범위 경고가 표시된다. 정책 또는 동작 gate에서는 해당 선택 범위를 보고한다. 제외 경로를 검토하고 관련 검사를 추가로 실행한다. 이 수치는 체크아웃에 포함된 경로를 나타낸다.

sparse checkout은 격리 작업 트리에 쓰는 파일을 줄인다. 원본 저장소의 Git 객체를 재사용하므로 원격 저장소의 clone 범위에는 영향이 없다. 승인 범위는 검토한 정책에 따르며 빌드 의존성을 자동 추론하지 않는다. Windows MCP를 업데이트했다면 브로커를 갱신한다. [T-970](work-items/T-970.ko.md)

`plan` 또는 `doctor`가 `unreviewed_gitlink`를 반환하면 `path`를 확인하고 검사가 해당 서브모듈 또는 매핑 없는 gitlink를 읽는지 검토한다. 무관한 경로라면 해당 검사의 검토된 정책에 `"excludeGitlinks": ["apps/mobile/.dart-tools/flutter"]`처럼 체크아웃 기준 정확한 경로를 추가한다. Verifier는 격리 체크아웃에서 지정한 gitlink를 빼고 검사와 커밋별 제외 경로를 `omittedGitlinks`에 기록한다. 일반 파일은 계속 포함된다. 빌드에 필요한 서브모듈 내용은 지원 범위 밖이며 스테이징된 gitlink 변경은 실행을 차단한다. Windows에서 Injector를 업데이트한 후 MCP 검사를 실행하려면 브로커를 갱신한다. [T-960](work-items/T-960.ko.md)

registry 기반 검사의 `--project`에는 Git 루트를 사용하고 로컬 프로세스의 `workingDirectory`는 그 기준으로 지정한다. registry가 `examples/demo/inventory-race`에 있어도 프로세스 경로는 선택한 체크아웃을 기준으로 계산한다. 스크립트가 그 안에 있다면 정책에 연결한 registry의 `workingDirectory`를 `examples/demo/inventory-race`로 지정한다. plan과 doctor는 선택한 프로세스 경로와 Python이 직접 실행하는 파일을 검사한다. 추적 중이거나 Git에서 무시하지 않는 파일을 스냅샷에 넣을 수 있다. 실행 시에는 실제 격리 체크아웃에서 시작 조건을 검사한다. [T-960](work-items/T-960.ko.md)

정책 최상위의 `runTimeoutSeconds`로 수정본 스냅샷을 시작할 때부터 전체 실행 시간을 제한한다. 기본값은 3600초이고 1~86400초를 지정할 수 있다. 시간이 지나면 관리 명령을 중단하고 이후 검사를 시작하지 않는다. 모은 증거를 보존하고 `reasonCode: run_timeout`을 반환한다. 서비스가 사용한 자원을 정리하는 작업은 제한 시간 이후까지 이어질 수 있다.

각 보고서 패턴에서 새 XML에 기록된 JUnit 테스트 실행 또는 PIT 변이를 하나 이상 확인해야 한다. 건너뛴 테스트나 빈 보고서만 있으면 판정을 보류한다. 여러 패턴에 일치하는 파일은 한 번만 집계한다. 필수 모듈마다 별도 패턴을 지정한다. 여러 모듈을 한 와일드카드로 지정하면 일부 모듈의 보고서가 빠져도 패턴에 일치할 수 있다.

회귀 테스트는 JUnit의 `failure` 요소에 단언 유형과 메시지를 기록해야 한다. 기대한 메시지는 `message` 속성에서 확인한다.

정책이 `Class#method`이면 Gradle JUnit XML의 `Class#method()`도 매칭한다. 정확히 한 사례가 일치해야 하며, 표기가 다르면 `reportedTest`에 XML 이름을 남긴다. 매개변수 테스트나 표시 이름은 XML에 기록된 정확한 이름으로 지정할 수 있다.

| 종류 | 증거 |
| --- | --- |
| `test` | JUnit XML의 재시도 실패 기록과 반복 실행에서 성공·실패가 섞인 결과를 감지한다. |
| `test-preservation` | 양쪽 새 체크아웃에서 같은 명령을 한 번씩 실행한다. 기준본에서 통과한 JUnit 사례가 수정본에서도 모두 통과해야 한다. 새 테스트는 허용한다. |
| `regression` | 수정본의 `testFiles`를 기준본에 복사하고 지정한 `Class#method`를 양쪽에서 기본 두 번씩 실행한다. `repeat`는 2~10으로 설정할 수 있다. 기준본의 단언 실패 XML `message`에 `failureContains`가 매번 포함되고 수정본이 매번 통과해야 한다. |
| `mutation` | PIT `mutations.xml`에서 잡지 못했거나 실행 범위 밖인 변이를 검증 빈틈으로 기록한다. 실행 오류와 타임아웃은 판정 불가로 처리한다. 대상 범위는 프로젝트의 PIT 태스크에서 설정한다. |
| `mutation-preservation` | 같은 수정본 코드에 검토된 기준 테스트와 수정본 테스트를 각각 적용해 PIT를 실행한다. 기준 테스트가 잡았던 변이가 살아남거나 커버리지에서 빠지면 실패한다. |
| `architecture` | 외부 위반 저장소의 복사본을 사용해 검토한 ArchUnit JUnit 규칙을 실행한다. 신규 의존성이나 순환을 탐지하고 복사본에서 해소된 기존 위반 건수를 보고한다. |
| `resilience` | JUnit XML과 장애를 적용한 Toxiproxy 링크의 바이트 카운터를 확인한다. `fault`에 `controlPort`, `proxy`, `type`(`latency` 또는 `timeout`), `milliseconds`와 선택 항목인 `stream`을 지정한다. 전용 루프백 프록시를 `-proxy-metrics`로 띄우고 앱의 의존성 호출을 연결한다. 실행이 끝나면 추가한 장애를 제거한다. [Toxiproxy 메트릭](https://github.com/Shopify/toxiproxy/blob/v2.12.0/METRICS.md) |
| `scenario` | 기존 Verifier 비교 스위트를 실행한다. `suite`와 `registry`에 검토된 절대경로 또는 정책 기준 상대경로를 지정한다. 체크아웃 변경을 지원하는 registry와 기존 Podman 환경이 필요하다. 취소 요청 후 현재 측의 정리를 마치고 중단한다. |
| `service-compatibility` | oasdiff로 제공자의 OpenAPI 명세를 검증하고 비교한다. 검토한 HTTP 시나리오를 기준·수정본 소비자와 제공자의 네 조합에서 실행한다. |
| `counterexample` | 검토한 속성 검사에서 지정된 단언이 실패하면 크기를 제한한 반례를 보관하고 양쪽 버전에 같은 입력을 재실행한다. [T-900](work-items/T-900.ko.md) |
| `migration` | 일회용 PostgreSQL 볼륨에서 기존 데이터를 업그레이드하고 버전과 데이터 요약을 비교한 뒤 구·신 클라이언트를 실행한다. [T-910](work-items/T-910.ko.md) |
| `concurrency` | 검토한 재고 요청을 동시에 실행해 성공 주문, 잔여 재고와 고유 이벤트 수를 검증한다. [T-920](work-items/T-920.ko.md) |

테스트 이름이 안정적인 스위트에 적용하려면 검토한 정책에서 `kind`를 `test-preservation`으로 지정한다. 명령과 보고서 패턴은 유지하고 `repeat`는 생략한다. 실행과 승인 검사에 같은 작업 기준 커밋을 `--base`(MCP는 `base`)로 전달한다. 빌드를 두 번 실행하고 각각에 제한 시간을 적용한다. 기준 빌드가 실패하거나 증거가 부족하면 판정을 보류한다. 체크아웃 기준 보고서 디렉터리, 클래스, 테스트 이름별로 통과 횟수를 비교한다. 누락 건수는 `lostCount`, 사례는 최대 50개까지 `lostTests`에서 확인한다. 이름 변경, 보고서 이동, 매번 달라지는 테스트 이름도 누락으로 나타날 수 있다. 이름을 유지하고 단언문만 지운 경우는 감지하지 못한다. [T-860](work-items/T-860.ko.md)

`mutation-preservation`의 `testFiles`에 검토된 테스트와 지원 파일의 정확한 경로를 지정한다. 검사 대상에 영향을 주는 추가·삭제 파일도 포함한다. PIT 대상과 변이 연산자, 빌드 입력 및 테스트 필터를 정의하는 파일은 `scopeFiles`에 지정한다. 양쪽 모두 수정본 스냅샷을 사용한다. Verifier는 기준 측에 `--base`의 테스트 파일을 복원하고 `scopeFiles`가 기준 커밋과 일치하는지 검사한다. 비교를 적용하기 전에 범위 파일과 그 의존성을 검토한다. 의도한 검사 범위나 동작 변경으로 비교가 어려우면 별도로 검토한 기준 커밋을 사용하거나 해당 동작의 회귀 검사를 요구한다. [T-865](work-items/T-865.ko.md)

PIT 보고서 디렉터리를 고정하고 PIT 이력 재사용을 끈 상태에서 `gradlew test pitest --no-build-cache --rerun-tasks`처럼 새 결과를 만드는 명령을 사용한다. 양쪽을 기본 두 번씩 실행하고 실행마다 제한 시간을 적용한다. `repeat`는 2~10으로 지정할 수 있다. 통과하려면 양쪽의 변이 목록이 비어 있지 않고 일치해야 하며, 반복 결과가 안정적이고 기준 테스트가 변이를 하나 이상 잡아야 한다. 이미 살아남던 변이는 허용한다. 검출 손실은 `lostCount`와 `lostMutants`, 범위가 달라진 경우 누락·추가 건수는 `missingCount`와 `addedCount`에서 확인한다.

`architecture`의 `violationStore`에 수정본 Git 체크아웃 외부의 검토된 ArchUnit 텍스트 저장소를 지정한다. 절대 경로나 정책 기준 상대 경로를 사용할 수 있다. `stored.rules`와 규칙 파일을 한 디렉터리에 둔다. `FreezingArchRule`로 규칙을 감싼 전용 JUnit 테스트를 실행하고 해당 클래스의 새 보고서 경로를 지정한다. Verifier는 저장소 복사본 경로를 `VERIFIER_ARCHUNIT_STORE`로 전달한다. 규칙 인덱스와 파일 목록이 유지되고 복사본에서 기존 위반만 제거됐는지 확인한다. 저장소가 없으면 실행이 차단되며, 검토한 원본이 바뀌면 이전 판정은 효력을 잃는다. [ArchUnit 가이드](https://www.archunit.org/userguide/html/000_Index.html#_freezing_arch_rules)

Gradle에서는 테스트 JVM에 저장소 경로를 전달한다. 아래 예는 검토한 체크아웃에서 `-ParchunitRecordStore=ABSOLUTE_PATH`로 저장소를 처음 만들 때도 사용할 수 있다. 외부 디렉터리를 먼저 만들고 `--no-build-cache --rerun-tasks`로 새 결과를 생성한다.

```groovy
test {
    useJUnitPlatform()
    doFirst {
        def copy = System.getenv('VERIFIER_ARCHUNIT_STORE')
        def store = copy ?: providers.gradleProperty('archunitRecordStore').orNull
        if (!store) throw new GradleException('Provide an ArchUnit violation store')
        systemProperty 'archunit.freeze.store.default.path', store
        systemProperty 'archunit.freeze.store.default.allowStoreCreation', copy ? 'false' : 'true'
        systemProperty 'archunit.freeze.store.default.allowStoreUpdate', 'true'
        systemProperty 'archunit.freeze.refreeze', 'false'
    }
}
```

규칙 메시지와 의존 관계에 포함된 클래스는 `architectureFailures`에서, 복사본에서 제거된 위반 건수는 `resolvedViolations`에서 확인한다. 기준 저장소 갱신을 승인하기 전에 검사 증거 디렉터리에서 JUnit XML과 함께 보관된 `reviewed-store`와 `evaluated-store`를 대조한다. [T-870](work-items/T-870.ko.md)

`service-compatibility`를 사용하려면 `oasdiff`를 `PATH`에 추가하고 실행과 승인 검사에 검토된 `--base`를 전달한다. 검증에 사용한 oasdiff 버전은 1.43.0이다. `registry`와 버전 1 HTTP `scenario`는 정책 기준 상대 경로나 절대 경로로 지정한다. `profile`과 시나리오의 제공자를 직접 호출하는 `consumer`를 지정한다. `openapi`는 두 버전에 들어 있는 명세 파일의 체크아웃 기준 상대 경로다. `expect.status`에는 소비자의 성공 응답 상태를 지정한다. `expect.fields`를 사용하면 시나리오의 `targetFields`에 들어 있는 필드의 값도 확인할 수 있다.

계획의 `serviceEdges`에서 제공자에 영향을 받는 상위 소비자를 확인한다. 각 검사는 지정한 경로 하나를 실행한다. 두 서비스는 동일한 검토 registry의 로컬 프로세스 변형을 사용한다. 제공자만 해당 조합의 체크아웃에서 실행하고 나머지 노드는 소비자 체크아웃을 사용한다. 각 조합에서 완전한 호출 증거, 제공자의 성공 응답, 소비자의 기대 응답이 필요하다. 명세나 조합 실행 결과가 빠지면 승인할 수 없다. 보고서는 조합을 커밋과 수정본 지문에 연결하고 OpenAPI 유효성 검사, 비교 및 HTTP 증거를 저장한다. 프로젝트에 Pact 계약이 있다면 같은 동작 주장의 필수 `test`로 기존 Pact 검증을 추가한다. [T-880](work-items/T-880.ko.md)

정책의 선택 항목인 `claims` 배열에 동작별 `id`, `description`, `requiredChecks`를 지정한다. CLI의 `--claim-id` 또는 MCP의 `claim_id`로 동작 하나의 필수 검사를 실행할 수 있다. 필수 검사 일부만 선택하면 해당 동작은 판정 불가로 남는다. 자유 형식 `--claim`만 사용하면 연결된 검사가 없는 것으로 기록된다. 전체 정책의 판정과 빠진 검사는 `policyVerdict`와 `missingPolicyChecks`에 표시한다.

검사 범위를 지정하려면 정책에 `modules` 객체를 선언한다. 예를 들어 `"orders": {"path": "services/orders", "dependsOn": ["shared"]}`는 등록된 `shared` 모듈의 소비자를 정의한다. 검사에 `modules`나 체크아웃 기준 `paths`를 지정할 수 있다. 경로는 파일 하나나 디렉터리 전체와 일치하며 범위를 지정하지 않은 검사는 공통 적용된다.

계획은 변경 경로와 검사별 추천 사유를 보여준다. 영향 검사만 실행하려면 CLI에서 `--affected --base BASE_COMMIT`을, MCP에서 `affected=true`와 `base`를 사용한다. 커밋한 변경과 작업 트리의 변경·삭제를 반영하고 검토된 의존성을 따라 소비자까지 포함한다. 공통 검사와 선택한 동작의 필수 검사도 포함한다. 전체 정책으로 확대되면 `warnings`에 `affected_fallback_full_policy`와 `baseline_unavailable`, `unmapped_paths` 등의 사유 코드가 표시된다. 실행 전에 `checks`를 확인하고 필요하면 작업의 기준 커밋이나 검사 ID를 직접 지정한다.

## 로컬과 CI

```sh
python3 /path/to/injector/injector.py verify-change run --project /path/to/project --policy /path/to/policy.json --base BASE_COMMIT
```

`BASE_COMMIT`에는 작업 기준 커밋이나 PR의 병합 기준을 넣는다. 생략하면 비교 검사는 upstream과의 병합 기준을 사용한다. `plan`으로 검사 구성을 확인하고, 검사를 좁힐 때 `--check CHECK_ID`를 반복 지정한다. CI도 같은 명령을 실행하고 `evidencePath`의 실행 기록을 보존할 수 있다. 병합 검사에는 검토된 정책 버전을 사용한다.

계획이 `comparison_base_required`를 반환하면 작업의 기준 커밋을 직접 전달한다. 변경이 없는 체크아웃이 추적 브랜치와 같으면 이전 커밋을 기준으로 지정한다. 완료 보고에서 `change_evidence`나 CLI `status`로 증거가 적용되는지 확인한다. HEAD, 작업 트리, 정책, 기록한 시나리오 구성 또는 실행 입력 지문이 바뀌면 현재 판정을 보류한다. 상세·간결 응답은 기존 판정을 `recordedVerdict`에 남긴다. 검사·정책·동작별 판정이 있으면 각각 `recordedChecksVerdict`, `recordedPolicyVerdict`, `recordedClaimVerdict`에 남긴다. 버전 9 이전 증거로 승인하려면 검증을 다시 실행한다. 시나리오 구성에는 스위트와 케이스, registry와 등록된 노드 파일이 포함된다. 선택한 소스 체크아웃 내부의 import 프로젝트는 각 검증 스냅샷의 대응 디렉터리에서 실행한다. 계획과 검사별 증거에는 체크아웃 기준의 소스 프로젝트 상대경로가 기록된다. 스위트 증거에는 두 버전의 실제 소스 프로젝트가 기록된다. 소스 트리 외부의 import 프로젝트는 별도의 저장소 검증 범위를 구성할 때까지 검증을 차단한다. 선언한 입력으로 추적하지 않는 외부 인프라가 달라지면 다시 검사한다.

재연결 후 실행 ID를 모르면 `change_list(project=...)` 또는 아래 명령으로 찾는다. 체크아웃과 정책 경로가 모두 일치하는 보고서를 최근 수정 순으로 보여주며 읽을 수 없는 기록은 건너뛴다. 기본 10건이며 `hasMore`가 참이면 최대 50건까지 조회할 수 있다. 기준 커밋, 검사 목록과 동작 ID가 작업과 일치하는지 확인한다. `recordedState`는 마지막으로 저장된 상태이므로 현재 상태는 `change_status`로 조회한다.

```sh
python3 /path/to/injector/injector.py verify-change list --project /path/to/project --policy /path/to/policy.json --limit 10
```

첫 조회나 정리에서 기존 기록의 인덱스를 만든다. 이후에는 선택한 체크아웃과 정책의 인덱스를 사용한다. `verify-change prune --project PROJECT --policy POLICY --older-than-days 30`으로 오래된 종료 기록을 미리 본다. ID를 확인하고 `--confirm`을 추가하면 해당 증거 디렉터리를 제거한다. 대기 또는 실행 중인 기록은 제외한다. 보존 기간은 프로젝트에 맞게 지정한다.

Windows에서 브로커와 MCP의 저장 경로가 다르면 양쪽 환경에서 `INJECTOR_VERIFIER_DATA`를 같은 절대 경로로 지정한다. 설정한 셸에서 `python injector.py sandbox broker refresh`를 실행한다. 업데이트 전부터 실행 중인 브로커도 갱신한다.

완료 전에 저장한 실행 ID를 `change_gate`에 넘기거나 같은 체크아웃에서 아래 명령을 실행한다. 기본값은 전체 정책에 해당하는 현재 증거를 요구한다. 동작 하나를 검사할 때만 `--claim-id` 또는 MCP의 `claim_id`를 지정한다. 작업 시작 시 정한 기준 커밋을 `--base` 또는 MCP의 `base`로 전달하면 저장된 기준 커밋과 대조한다. 기준이 누락됐거나 다르면 `needs_attention`을 반환한다. CI는 명령의 종료 코드를 사용하고 기존 실행 기록을 증거로 보존할 수 있다.

```sh
python3 /path/to/injector/injector.py verify-change gate RUN_ID --project /path/to/project --policy /path/to/policy.json --base BASE_COMMIT
```

완료 검사에서 실행 ID, 순서대로 기록된 결과, 성공 판정의 근거가 된 반복 기록, 시나리오 목록, 동작별 요구 사항과 정책 요약을 대조한다. 기록이 손상되거나 일치하지 않으면 `blocked`를 반환한다. 진단용 기록을 보존하고 다시 실행한다. 신뢰할 수 있는 로컬 저장소를 전제로 하며 증거의 출처를 인증하는 기능은 없다.

실행 중에는 `change_status(compact=true)` 또는 CLI `status --compact`로 `activeCheck`, 완료 건수, `checkResults`의 실패 진단과 실행 문제를 확인한다. 응답에는 최대 10개의 실행 문제와 전체 문제 수가 표시된다. 특정 검사 근거는 MCP `change_evidence(run_id, check_id=...)` 또는 CLI `status RUN_ID --check-id CHECK_ID`로 조회한다. 실행 전체 판정과 `currentness`, 선택한 검사 결과를 함께 반환하며 아직 실행하지 않은 검사는 `result: null`이다. 저장된 판정을 사용하기 전에 `currentness`를 확인한다.

CLI에서 `--save-inputs`를 지정하면 미커밋 파일을 ZIP으로 남긴다. 기록된 `head`를 체크아웃해 파일을 풀고 `candidateInputs.deleted`에 있는 파일을 삭제하면 해당 소스를 로컬에서 복원할 수 있다. 공유 승인을 받은 경우에만 소스 아카이브를 외부에 보낸다.

빌드를 디버깅하려면 `verify-change run --keep-failed-checkouts` 또는 `change_run(keep_failed_checkouts=true)`를 사용한다. 성공하지 못한 검사는 `retainedCheckouts`에 `evidencePath` 기준 상대 경로와 각 체크아웃의 리비전을 남긴다. 실행 중 생성된 빌드 파일도 실제 작업 디렉터리에 남는다. 전후 비교나 반복 검사에서는 전체 체크아웃 여러 개를 보존할 수 있다. 디스크 사용량을 줄이려면 검사 하나를 지정하고, 보존한 디렉터리는 로컬에서 다룬다. 일반 실행과 성공하거나 취소된 검사의 임시 디렉터리는 정리한다. 오래된 증거는 `prune`으로 정리할 수 있다.

검토한 회귀 검사로 이미 재현된 단언 실패는 `verify-change reduce`로 파일 부분집합이나 최초 실패 커밋까지 축소할 수 있다. 같은 단언을 다시 실행할 수 있도록 선택한 테스트 파일을 보관한다. [T-930](work-items/T-930.ko.md)

추적 파일의 변경과 무시되지 않은 새 파일은 임시 체크아웃으로 복사한다. 먼저 Git 인덱스 충돌을 해결한다. 수정된 심볼릭 링크는 지원 범위 밖이다. 보고서는 기준 커밋, 수정본 지문, 정책 해시, 선택한 검사, 관측값과 로그를 남긴다. 기본 저장 위치는 Injector 체크아웃의 `.local/cv/`다. 종료 코드는 증거 확보 시 0, 불완전하거나 실패한 검증은 1, 설정·계획 오류는 2다. CI에서 전체 정책을 적용하려면 `--check`, `--claim-id`, `--affected`를 생략한다.
