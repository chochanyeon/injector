# 에이전트용 환경 실행·진단 가이드

**[English](agent-runtime.md)** · 한국어

Devin Cloud 환경 설정, Devin CLI와 플러그인 연결은 [Devin 가이드](devin.ko.md)에서 시작한다.

## 신뢰 경계

Injector의 샌드박스는 신뢰한 체크아웃, registry, 시나리오의 기동·관측·정리를 관리한다. 호스트 프로세스와 빌드 명령은 실행 계정의 파일시스템·환경·네트워크 권한으로 동작한다. `INJECTOR_SANDBOX_DATA`는 관리되는 스크래치 경로다. 코드는 다른 경로에 쓰거나 네트워크에 연결할 수 있다. 신뢰하지 않는 워크로드에는 별도의 OS 격리 경계를 사용한다. MCP 승인 루트는 체크아웃 선택을 통제한다.

## 호스트 진단과 실행 대상 발견

```text
python <injector>/injector.py sandbox doctor --host --java-min 17 --port tcp:10002 --fixture <path>
python <injector>/injector.py sandbox doctor --host --registry <file> --project <checkout> --target <app> --profile <profile>
python <injector>/injector.py sandbox capabilities --registry <file> --project <checkout>
python <injector>/injector.py sandbox capabilities --registry <file> --project <checkout> --target <app> --profile <profile> --variant <node=variant>
```

`checks`의 Java 항목은 `scope: "host"`로 표시되며 호스트 도구를 설명한다. 대상을 지정하면 `registryCheck.javaRuntimes`에서 직접 실행 프로세스가 사용할 Java 경로와 메이저 버전을 확인할 수 있다. Registry 1.1에서 `execution.javaMajor`에 `21`처럼 정확한 버전을 지정하면 실행 전 검사가 불일치를 차단한다. 버전 조건을 선언하지 않으면 `requiredMajor: null`을 반환한다. 빌드 도구 및 래퍼의 toolchain은 프로젝트에서 확인한다.

호스트 진단은 Java·Javac 버전, Podman 백엔드, Compose provider를 검사한다. 확인할 TCP·UDP 포트와 파일·폴더 fixture를 직접 지정할 수 있다. 체크아웃을 선택하면 상대 fixture 경로는 그 체크아웃을 기준으로 한다. `--java-min`을 넘기면 Java 버전이 필수 조건이 된다. 대상을 지정하면 같은 진단에 registry와 실행 사전 검사가 포함된다. 실행 파일, JAR 경로, 선언한 Compose 읽기 전용 bind 경로와 등록 포트의 점유 상태를 확인한다. 검사 중에는 서비스를 띄우지 않는다. `sandbox_capabilities`에서 승인된 대상, 프로필, registry가 선택한 권장 variant, runner, 엔드포인트와 오류별 조치 방법을 확인한다. 대상을 넘기면 import를 펼친 의존성 계획을 조회할 수 있다. Variant 변경 형식은 `NODE=VARIANT`다.

## 에이전트 세션 시작

Injector 가상 환경의 Python으로 CLI를 실행한다. 다른 체크아웃에서 호출할 때는 절대 경로를 전달한다. start에서 세션 ID를 받으면 백그라운드 작업 프로세스가 환경을 준비한다. 같은 요청 ID와 입력을 반복하면 기존 시도를 반환한다. `failed`, `cancelled`, `interrupted` 시도는 원래 입력과 `--retry`로 같은 세션에서 다시 실행한다. RESET 이후나 독립된 세션에는 새 요청 ID를 사용한다.

```text
python <injector>/injector.py sandbox capabilities
python <injector>/injector.py sandbox check --registry <file> --project <checkout> --target <app> --profile <profile>
python <injector>/injector.py sandbox start --registry <file> --project <checkout> --target <app> --profile <profile> --request-id <request-id>
python <injector>/injector.py sandbox status --session <id>
python <injector>/injector.py sandbox logs --session <id> --node <node> --limit 50 --wait-ms 2000
python <injector>/injector.py sandbox reset --session <id> --preview
python <injector>/injector.py sandbox reset --session <id> --confirm
```

stdout의 JSON 응답 한 개를 읽는다. `check`와 `start`에 같은 프로필, `--variant` 선택, 필요한 경우 `--scenario`를 전달한다. 사전 검사는 세션을 시작하지 않고 `plan`을 반환한다. 실패 시 종료 코드와 `error.code`, 해당하는 경우 `error.node`와 `error.port`를 반환한다. 대표 코드는 `unmanaged_external`, `compose_ownership`, `project_path`, `executable_unavailable`, `port_in_use`다. 현재 설정과 등록한 호스트 포트를 검사하며 빌드와 readiness probe는 실행할 때 진행한다. `queued`, `starting`, `cancelling` 동안 상태를 조회한다. 겹치는 시작은 `waitingForPort`에 프로토콜과 포트를 표시하며, 포트가 겹치지 않는 세션은 동시에 시작할 수 있다. 시작 순서가 돌아온 뒤에도 포트에 리스너가 있으면 `port_in_use`를 반환한다. `failed`나 `degraded`에서는 영향을 받은 노드와 의존성 로그를 확인한다. IntelliJ 대상의 `debug-ready` 결과는 운영자가 사용할 실행 설정 파일 위치를 포함한다.

## 병렬 기동, 실행 환경 재사용 및 데이터 스냅샷

스케줄러는 준비된 의존성을 기본 4개까지 기동한다. `--jobs 1`로 순차 실행하거나 최대 16개까지 선택한다. MCP의 start, reuse, restart에도 `jobs`를 지정한다. 공유 Compose와 Gradle 변경을 조정하며 준비 확인은 중첩 수행한다.

그룹에서는 `sandbox reuse --registry <파일> --target <그룹> --node <앱>` 또는 `sandbox_reuse(target=..., node=...)`를 사용한다. 최초 기동은 그룹 전체를 띄우며 이미 실행 중이면 선택한 앱만 교체한다.

샌드박스 재사용 시 Python 진입 파일과 Compose 읽기 전용 바인드의 내용을 확인한다. 레지스트리 1.1에서는 의존 서비스의 variant에 `"reuseInputs": ["orders/src/main", "shared/prices", "fixtures/orders.json"]`처럼 추가 입력을 지정한다. 경로 기준은 해당 노드의 체크아웃이다. 기동마다 파일을 읽으므로 일반 파일로 구성된 작은 소스·fixture 폴더를 선택한다. 유지할 의존성의 입력이 바뀌면 전체 재시작이 필요하다.

대상만 수정했다면 `sandbox reuse` 또는 `sandbox_reuse(target=..., wait_ms=10000)`를 사용한다. 같은 registry, checkout, 대상, 프로필, variant와 시나리오로 세션을 선택한다. 정지 세션은 기존 데이터를 유지해 재개한다. 활성 세션은 의존성 설정과 준비 상태가 일치할 때 대상만 교체한다. 의존성 소스나 fixture를 변경했거나 서명이 없는 경우 전체 재시작을 한다. 여러 세션이 일치하면 `reuseCandidates`에서 ID를 골라 restart-target을 호출한다.

KR → GVDC 전환은 `sandbox reuse --registry <file> --target both --node main --variant main=global --wait-ms 20000`으로 실행한다. 프로필 기본값으로 돌아갈 때는 `--variant`를 뺀다. 단독 앱은 `--node`를 생략한다. 유지할 노드의 override는 동일하게 전달한다. 활성 세션 중 정확히 일치하는 세션이 우선이며 호환 세션 하나를 전환하면 `reuseDecision=variant-switch`를 반환한다. 다른 앱의 override를 자동 유지하려면 `restart-target --session <id> --node main --variant main=global`을 쓴다.

의존성 서명은 선언된 실제 설정과 상속 환경 변경을 확인한다. 대상이 명시적으로 읽는 환경 참조의 값이 바뀌더라도 의존성 설정과 Compose 구성이 동일하면 재사용할 수 있다. PATH, JAVA_HOME, Gradle, Spring, Podman 등 실행 관련 변수는 계속 검사한다. 공유 환경 입력은 이를 사용하는 모든 의존성에 선언한다. 이전 형식의 서명을 가진 세션은 전체 재시작을 한 번 수행한다.

```text
python <injector>/injector.py sandbox reuse --registry <file> --project <checkout> --target <app> --profile <profile> --jobs 4 --wait-ms 10000
python <injector>/injector.py sandbox stop --session <id>
python <injector>/injector.py sandbox snapshot --session <id> --name seed
python <injector>/injector.py sandbox snapshots --session <id>
python <injector>/injector.py sandbox restore --session <id> --snapshot <snapshot-id>
python <injector>/injector.py sandbox restore --session <id> --snapshot <snapshot-id> --confirm
python <injector>/injector.py sandbox restart --session <id> --wait-ms 10000
python <injector>/injector.py sandbox snapshot-delete --session <id> --snapshot <snapshot-id>
python <injector>/injector.py sandbox snapshot-delete --session <id> --snapshot <snapshot-id> --confirm
```

이름 있는 로컬 볼륨과 관리 작업 공간의 오프라인 스냅샷을 만들기 전에 세션을 정지한다. 익명 볼륨, 임의 호스트 경로, 컨테이너 쓰기 레이어 및 외부 DB는 지원 범위 밖이다. MCP에서는 `sandbox_snapshot`, `sandbox_snapshots`, `sandbox_restore`, `sandbox_snapshot_delete`를 사용한다. 복원 미리보기를 확인한 후 적용하면 체크섬을 검사하고 복구용 스냅샷을 저장한 다음 현재 데이터를 교체한다. 중단되면 스냅샷 목록에서 대기 중인 대상 또는 복구 ID로 복원을 완료한 다음 실행한다. RESET은 스냅샷을 보존하며 확인 후 복원하면 reset 세션을 stopped 상태로 되돌린다. 스냅샷에는 비밀값이 포함될 수 있고 저장 공간이 크게 늘어날 수 있다. 로컬에 보관하고 불필요한 스냅샷은 명시적으로 삭제한다.

MCP 데이터 변경은 백그라운드 작업으로 접수해 기본 10초까지 대기한다. CLI는 대기 시간과 요청 ID를 생략하면 동기 실행한다. `--wait-ms`로 독립 워커의 결과를 지정한 시간까지 기다릴 수 있다. 작업 ID를 보관하고 queued 또는 running이면 `nextAction`의 `sandbox_data_status`로 이어 조회한다. `progress`에서 export, 체크섬 검사, 백업, import, 작업 공간 단계 중 현재 작업을 확인한다.

같은 시도 안에서 같은 요청 ID와 인자를 다시 전달하면 기존 작업을 반환한다. 재시작 후 이전 작업은 작업 ID를 지정해 조회한다. `attempt`가 `currentAttempt`와 다르거나 알 수 없으면 과거 기록이다. 예전 요청 ID를 재사용하면 작업을 적용하지 않고 `data_request_stale`을 반환한다. 현재 세션과 대기 중인 복원을 확인한 뒤 새 요청을 보낼지 결정한다. STOP과 확인된 RESET에도 같은 원칙이 적용된다.

중단된 저장 작업의 불완전한 파일은 `sandbox snapshots`의 `incompleteCaptures`에 ID가 나온다. 워커 종료 이후 삭제 미리보기와 확인으로 불필요한 파일을 정리할 수 있다.

복원은 저장 공간을 변경하기 전에 교체할 작업 공간의 복사본을 검증한다. 중단된 교체 파일은 스냅샷 목록과 RESET 미리보기의 `restoreStaging`에 표시된다. 워커 종료 후 대상 또는 복구용 스냅샷 복원을 재시도한다. RESET은 준비 폴더를 지우고 기록된 스냅샷을 보존한다.

Podman volume export에는 볼륨 루트 폴더의 메타데이터가 빠진다. Injector는 네트워크를 끈 단기 BusyBox 보조 컨테이너로 루트의 숫자 소유자, 그룹, 권한을 별도로 기록하고 복원한다. 기본 이미지는 `docker.io/library/busybox:1.37.0`이다. 제한된 레지스트리 환경에서는 CLI 또는 브로커 환경의 `INJECTOR_SNAPSHOT_HELPER_IMAGE`에 접근 가능한 호환 이미지를 지정한다. 이전 스냅샷 매니페스트는 `rootMetadataComplete: false`로 표시한다. 복원 미리보기의 `legacyRootMetadataMissing`에서 해당 볼륨을 볼 수 있다. 이때 현재 루트 기록이 있으면 보존하고 없으면 새 볼륨의 기본 메타데이터를 사용한다.

```text
python <injector>/injector.py sandbox snapshot --session <id> --name seed --wait-ms 10000 --request-id <request-id>
python <injector>/injector.py sandbox data-status --session <id> --job <job-id> --wait-ms 10000
python <injector>/injector.py sandbox restore --session <id> --snapshot <snapshot-id> --confirm --wait-ms 10000 --request-id <restore-request-id>
```

## 기동 전 Spring 플레이스홀더 조사

`sandbox spring-values --project <checkout> --spring-source <module>/src/main`을 실행하면 리터럴 `@Value` 키와 소스 위치를 확인할 수 있다. 공통 모듈은 `--spring-source`를 반복해서 지정한다. `sandbox check`에도 같은 옵션을 전달하면 실행 전 점검이 차단된 경우에도 스캔 결과를 확인할 수 있다. MCP에서는 `sandbox_spring_values(sources=[...])`와 `sandbox_check(spring_sources=[...])`를 사용한다.

`sandbox check`는 Java 또는 Gradle 기본 리소스 경로를 찾았거나 variant에 `springConfig`가 있으면 노드별 결과를 반환한다. YAML과 기본 형식의 properties import를 검사하며 `classpath:`, 체크아웃 안의 `file:`, 선언 파일 기준 상대 경로를 지원한다. 선택된 설정으로 `${_COUPANG_VDC:VDC_KR}` 같은 Spring 플레이스홀더를 해석하고 가져온 파일도 확인한다. 필수 import가 없으면 빌드나 기동 전에 검사를 차단한다. 검사한 설정이 제공하지 않는 필수 `@Value` 참조는 소스 위치와 함께 보고한다.

한 번의 검사로 현재 환경과 두 지역의 마이그레이션 준비 상태를 확인한다.

```sh
python injector.py sandbox check --registry <registry> --target <app> --spring-vdc VDC_KR --spring-vdc VDC_GLOBAL
```

MCP는 `sandbox_check(target="app", spring_vdcs=["VDC_KR", "VDC_GLOBAL"])`를 호출한다. 현재 설정은 `springConfig`, 시뮬레이션은 `springVdcChecks.VDC_GLOBAL.<노드>`에서 확인한다. 각 지역은 Compose 환경 설정을 합친 뒤 메모리에서 `_COUPANG_VDC` 환경변수를 바꿔 계산한다. JVM 옵션과 앱 인자의 우선순위가 더 높다. Spring 표기는 `${_COUPANG_VDC:VDC_KR}`이다. `$(...)` 구문을 발견하면 `spring_import_placeholder_syntax`를 표시한다.

지역을 최대 16개까지 반복 지정할 수 있다. `imports`에서 필수 파일을, `missingValueReferences.references`에서 소스 파일·줄·키를 확인한다. 지역별 엄격 검사에서는 설정 파일이나 소스 근거가 부족하거나 일부만 확인되면 차단한다. 현재 설정도 통과해야 한다. 시뮬레이션 값은 메모리에서만 쓴다. 실제 기동할 때는 해당 노드의 환경을 지정하고 기본 검사를 다시 실행한다.

Spring 검사로 차단된 경우에도 `snapshotCapability`를 확인한다. 지원 불가 볼륨은 리허설 경고다. 시드 데이터를 넣기 전에 표시된 마운트 경로마다 프로젝트 소유의 이름 있는 볼륨을 지정한다. 소유권 오류에는 문제가 있는 볼륨 이름과 마운트 정보를 함께 표시한다.

모노레포의 디렉터리 구조에 맞춰 registry 1.1 variant에 `springConfig.resourceRoots`와 선택 항목인 `springConfig.sources`를 지정한다. 경로는 해당 노드의 체크아웃을 기준으로 한다. 누락된 키나 부분적으로만 검사된 설정도 차단하려면 `springConfig.requireValueKeys`를 켠다. 원격 설정, 사용자 정의 로더, 컨테이너 내부 파일, 복잡한 프로필 활성화나 설정 위치는 일부만 검사할 수 있다. 앱 코드가 등록하는 설정과 빈 활성화는 실행 후 검사로 확인한다.

`spring.config.additional-location`에 `classpath:/infra/VDC_KR/application.yml`처럼 구체적인 파일을 지정한다. JVM 옵션, 실행 인자, `SPRING_CONFIG_ADDITIONAL_LOCATION` 또는 주입한 Spring 설정을 사용한다. `sandbox check`는 일반 설정을 읽은 뒤 나열 순서대로 추가 파일을 적용하고 `springConfig.<node>.additionalLocations`에 결과를 기록한다. 필수 파일이 없으면 `missing`으로 차단한다. `optional:` 파일이 없으면 `optional-missing`이다. 디렉터리, 와일드카드, `file:`은 `unverified`다. 추가 파일 이름에 활성 프로필을 붙여 형제 파일을 자동 탐색하는 기능은 후속 범위다.

Compose의 `snapshotCapability`는 명시적 익명 마운트와 다른 마운트로 덮이지 않은 이미지 볼륨 선언을 표시한다. 로컬에 있는 이미지를 확인하며 이미지가 없거나 빌드가 필요한 서비스는 `unknown`이다. 스냅샷 리허설 계획 전에 `supported`를 확인한다. `snapshot_volume_ownership` 오류의 `error.volumes`에는 기록이 있는 경우 해당 노드, 서비스와 마운트 경로가 들어간다.

[로컬 상태 예제](../examples/demo/monorepo/README.ko.md#로컬-데이터-복원)는 etcd를 단일 노드로 직접 실행한다. Compose 최상위 volumes에는 빈 설정을 두고 서비스마다 고유한 키를 사용한다. 세션별 접두사는 Injector가 정한다. Redis는 AOF, Kafka는 KRaft 데이터 디렉터리, ZooKeeper는 데이터와 트랜잭션 로그를 함께 보존한다.

스캔은 리터럴 키와 플레이스홀더에 기본값이 있는지를 반환하며 실제 값과 기본값 내용은 생략한다. 활성 프로필, 설정 import, 동적 표현식은 Spring이 실행 중 해석한다. 스캔에서 확인한 설정 후보를 검토하고 readiness로 기동을 확인한다.

## CI에서 Gradle 앱 기동 검증

IntelliJ 등록 초안에 확인한 `execution.gradleBootJar`를 적고 `draft-convert`를 실행한다. `sandbox check`와 `sandbox start`에서 `--variant orders=headless`로 생성된 variant를 선택한다. MCP에서는 해당 도구에 `variants=["orders=headless"]`를 전달한다. 앱의 의존 서비스도 기본값이 IntelliJ이면 해당 노드의 process 또는 Compose variant를 함께 지정한다. [등록 절차](../skills/injector-register-monorepo/references/registration-protocol.ko.md)

사전 점검에서 실행 파일, 작업 디렉터리, 선택한 빌드의 `gradle/wrapper/` 아래 JAR와 properties 파일을 확인한다. 기동 중에는 노드가 `building`을 표시한다. Injector는 선택한 Gradle 태스크의 산출물을 받아 IDE variant와 같은 환경변수, JVM 옵션, Spring 설정으로 JAR를 실행한다. 빌드와 실행에 사용할 JDK는 `JAVA_HOME`으로 지정하거나 PATH에 `java`를 둔다. 빌드 제한 시간은 기본 600초이며 `gradleBootJar.timeoutSeconds`로 조정한다. readiness 검사 제한 시간은 Java 프로세스가 시작한 뒤부터 계산한다.

기존 Dockerfile이 호스트에서 만든 JAR를 사용하는 경우 스키마 1.1의 Compose 실행에도 같은 `gradleBootJar`를 지정한다.

```json
{
  "type": "compose",
  "file": "docker/compose.yaml",
  "service": "orders",
  "projectName": "orders-local",
  "gradleBootJar": {
    "buildRoot": "services/orders",
    "task": ":bootJar"
  }
}
```

`buildRoot`와 Compose 파일은 선택한 소스 체크아웃 기준 상대 경로다. Compose 서비스에 `build`를 선언하고 이미지의 Dockerfile이 지정한 태스크의 실제 아카이브를 빌드 컨텍스트에서 읽도록 설정한다. Injector는 호스트 Wrapper로 태스크를 실행하고 아카이브 산출을 검증한 뒤 `compose up --build`를 수행한다. 호스트 JDK와 Gradle 캐시를 사용하며 빌드 실패·취소 시 이미지 빌드를 시작하지 않는다. 전체 재시작이나 대상 재시작에서 다시 빌드한다. IntelliJ 실행 전 준비에서도 Gradle 빌드가 필요한 의존성을 다시 준비한다. [T-1070](work-items/T-1070.ko.md)

Verifier의 sparse 검사에는 Gradle 빌드 입력과 Compose 빌드 컨텍스트를 검토한 범위에 포함한다.

CI에서는 `ready`를 확인한 뒤 기동 성공으로 판단한다. `gradle_build_failed`나 `gradle_build_timeout`이면 `sandbox logs`를 읽는다. 빌드 도중에는 취소할 수 있고, 검사가 끝나면 세션을 종료해 준비한 JAR와 프로세스를 정리한다.

## 마이그레이션 리허설

기존 세션을 지정해 실행 중인 대상의 variant를 바꾼다. group이면 교체할 멤버 ID를 추가한다. Injector는 유지할 워크로드의 설정, 엔드포인트와 준비 상태를 확인하고 선택한 워크로드만 교체한다. 이전 형식의 group 세션은 멤버 교체 전에 한 번 전체 재시작한다.

```text
python <injector>/injector.py sandbox restart-target --session <id> --variant platform=gvdc --wait-ms 10000
python <injector>/injector.py sandbox restart-target --session <group-id> --node vendor --variant vendor=gvdc --wait-ms 10000
python <injector>/injector.py sandbox spring-values --project <checkout> --spring-source vendor/src/main --spring-source admin/src/main --inventory
```

MCP에서는 `sandbox_restart_target`에 `node`와 `variants=["vendor=gvdc"]`를 전달한다. group의 버전 2 trace 시나리오는 요청을 받을 멤버를 `requestNode`로 지정한다. 인벤토리는 `vdc-kr-default`, `required`, `other-default`별 개수와 소스 위치를 반환한다.

모듈마다 `--spring-source`를 한 번씩 지정한다. `springValues.keysByScope`에서 경로별 `vdc-kr-default`와 `required` 키를 우선 확인한다. 각 값은 소스에 등장한 횟수다. `truncated`는 위치 목록에만 적용된다. 경로가 겹치면 첫 번째 경로에만 집계한다. `issues`가 있으면 누락된 파일을 확인한다.

`JAVA_HOME`은 `fromEnv`로 지정한다. 경로를 합성하려면 `env`, `vmProperties` 또는 registry 1.1의 `springProperties`에 `{"envTemplate":"${INJECTOR_FIXTURES}/truststore.p12"}`를 선언한다. 참조할 변수는 CLI 또는 브로커 환경에 설정한다.

```text
python <injector>/injector.py registry-tools scaffold fixtures.json --project <checkout>
python <injector>/injector.py registry-tools scaffold fixtures.json --project <checkout> --apply
python <injector>/injector.py registry-tools migrate-ports platform --registry <registry> --output <new-sibling-registry>
python <injector>/injector.py verify-matrix matrix.json --registry <registry> --project <checkout> --output <new-report-dir>
```

[로컬 게이트웨이와 Redis](../examples/local-auth/README.ko.md)에 registry 1.1 localPolicy, Redis 파일 쌍, upstream 선택과 HTTP v3 검증 매트릭스 예제가 있다. 리다이렉트의 expect.location에는 현재 서비스의 검토한 절대 경로 하나를 지정한다. 요청을 자동으로 따라가지 않고 Location 헤더 한 개와 정확히 대조한다. 누락·불일치·중복은 실패하며 수신 URL을 저장하지 않는다. 쿼리와 외부 주소는 제외한다.

fixture manifest는 `{"schemaVersion":1,"files":[{"path":".injector-local/config.yml","template":"templates/config.example.yml"}]}` 형식이다. 템플릿은 manifest, 목적지는 체크아웃 기준 상대 경로다. 기존 파일은 보존된다. 공유 템플릿에는 샘플 값만 사용한다.

registry 1.1에서 선택한 process, intellij, compose 또는 group의 `execution`에 `"fixtureManifest":"fixtures/files.json"`을 추가한다. `prepare`와 `sandbox start`는 실행 요건 검사 전에 누락된 파일만 생성한다. `sandbox check`는 파일을 생성하지 않는다. import한 경우에도 manifest는 선언한 registry 기준, template은 manifest 폴더 기준, path는 해당 노드의 소스 checkout 기준이다.

각 모듈의 Java·Kotlin 코드를 `springConfig.sources`에 포함한다. `sandbox check`의 `springConfig.<node>.propertySources`에 선언 위치와 판정이 나온다. `@PropertySource("classpath:pingpong-defaults.properties")`는 설정한 resourceRoots 순서대로 찾은 뒤 선언 모듈의 `src/main/resources`를 확인한다. 주입값과 앱 설정이 기본값보다 우선한다. 필수 파일 누락은 `missing`, 선택 파일 누락은 `optional-missing`, 와일드카드·`classpath*:`·해석되지 않은 경로는 `unverified`다. 엄격 모드에서는 미확인 항목도 사전 검사를 차단한다.

`migrate-ports`에서 `--output`을 생략하면 선택한 variant의 변경을 미리 볼 수 있다. Compose 매핑으로 bind 포트와 이전 bind 포트를 사용한 컨테이너 주소를 고친다. 결과는 로컬 node 파일을 포함하는 새 형제 registry다. import하거나 모호한 매핑은 진단으로 표시한다.

matrix는 `{"schemaVersion":1,"target":"platform","profile":"local","cases":[{"name":"KR","variants":{"platform":"kr"},"scenario":"expect-kr.json"},{"name":"GVDC","variants":{"platform":"gvdc"},"scenario":"expect-gvdc.json"}]}` 형식이다. 시나리오와 선택 항목인 baseline은 matrix 파일 기준 상대 경로다. 각 케이스는 같은 체크아웃으로 새 샌드박스를 만들고 해당 케이스의 기대 동작을 검사한다. 보고서에 검증과 RESET 결과를 기록한다. 종료 코드는 PASS 0, FAIL 1, INCONCLUSIVE 2다. 정리에 실패하면 이후 케이스는 보류한다.

## 실시간 health와 실패 진단

세션이 `debug-ready`에 도달하면 `nextAction`에서 생성된 IntelliJ 실행 설정과 실행 방법을 확인한다. IntelliJ 프로젝트 밖에 저장된 설정은 프로젝트로 가져온다. IDE 없이 앱을 시작하려면 설정된 process 또는 Compose variant를 사용한다.

브로커 시작은 각 Injector 상태 디렉터리에서 직렬화한다. 별도의 운영체제 잠금은 브로커가 응답하는 동안 유지되며 소유자 기록에서 프로세스를 확인할 수 있다. 브로커가 종료되었고 MCP 실행 요청이 접수되기 전에 거부됐다면, Injector가 브로커를 새로 시작하거나 교체된 브로커를 사용해 한 번 재시도한다. 작업 요청의 접수 여부가 불확실하면 다시 보내기 전에 세션이나 검증 실행 상태를 확인한다. 조회 전용 list와 doctor는 브로커를 시작하지 않는다.

브로커 오류에는 로그 경로가 포함된다. 시작에 실패하면 길이를 제한한 `startupLogTail`, 자식이 종료된 경우 `startupExitCode`, 제한 시간을 넘긴 경우 `startupTimedOut`을 확인할 수 있다. 연결 오류에서는 브로커 리비전과 갱신 명령이 함께 나올 수 있다. 세부 내용은 로컬 로그에서 확인한다.

`sandbox check`의 `port_in_use` 응답에서는 `error.portOwnership`을 확인한다. `owners`에 세션 ID가 있으면 대상과 현재 상태를 조회하고 작업에 맞는 세션을 재사용한다. `hasOutOfScopeOwner`는 MCP 범위 밖 샌드박스가 일치하는 리스너나 포트 매핑을 소유한다는 뜻이다. 소유권을 확인할 수 없으면 다른 포트를 선택하거나 doctor에서 점유 상태를 확인한다.

Compose 매핑이 `127.0.0.1:18080:8080`이면 엔드포인트의 `bind.port`는 8080으로, `addresses.host.port`는 18080으로 선언한다. Kafka 내부·외부 리스너처럼 서로 다른 리스너는 각각의 엔드포인트로 선언한다. 사전 검사에서 매핑, 호스트 바인드, 중복 포트 주장을 확인한다. TCP와 UDP는 각 전송 프로토콜별로 검사한다.

`sandbox status`는 각 관리 노드의 기동 시점 readiness를 다시 검사한다. `health`와 `issues`에서 HTTP 응답 코드, TCP 연결 실패, Compose health, 누락된 워크로드를 확인한다. 검사에 실패하면 `degraded`로 표시하고 회복하면 `ready`로 돌아간다. `healthProbeDeferred`가 참이면 진행 중인 검사나 관측이 끝난 뒤 다시 조회한다. 이렇게 하면 상태 조회가 검증에 트래픽을 추가하는 일을 피할 수 있다. readiness 기록이 없는 이전 세션은 다시 시작한다. `diagnostics.workerLog`에서 현재 시도의 워커 출력과 traceback을 읽을 수 있다. `sandbox broker status`는 브로커 로그 경로와 시작 시점 버전·리비전·Python·Podman 정보를 반환한다. 브로커 토큰과 환경변수 값은 응답에서 제외한다.

`sandbox logs`는 크기가 제한된 실시간 커서와 마스킹된 UTF-8 전체 로그의 로컬 경로 `artifacts`를 반환한다. 전체 파일에는 회전된 줄과 길이 때문에 커서에서 생략한 일반 줄도 남는다. `stop`, 재시작, RESET 후에도 파일을 보존하므로 앱이 로그를 남기는 만큼 용량이 늘어난다. `expiredNodes`가 표시되면 전체 파일을 확인한다. 완전성을 판단하기 전에 `captureIssues`를 확인한다. 원본 또는 마스킹된 줄이 1 MiB를 초과하면 생략 이벤트를 남긴다. 전체 파일이나 커서 저장 오류를 개별 보고하며 프로세스 출력 소비는 계속한다. 두 출력 모두 터미널 제어 문자를 제거하고 같은 마스킹을 적용한다.

`sandbox_storage`로 승인된 체크아웃 범위 내 세션의 로컬 파일 용량을 분류별로 측정한다. 단일 세션은 ID로 지정하고 CLI에서는 레지스트리와 프로젝트 필터도 사용할 수 있다. 전체 용량은 일치하는 모든 세션을 포함하며 `limit`은 용량이 큰 세션의 상세 응답 수를 제한한다. `partial`은 생략하거나 읽지 못한 항목을 알린다. 로컬 파일의 논리적 크기를 측정하며 Podman VM의 이미지와 볼륨 용량은 별도다.

중지 또는 RESET 후 `sandbox_prune_logs(session)`으로 노드 로그 삭제를 미리 본다. 확인 시 `confirm=true`와 응답의 `previewToken`을 `token`으로 전달한다. 파일이 바뀌면 미리보기를 다시 요청한다. 삭제 후 기존 로그 커서는 만료된다. 저장된 스냅샷, 검증 보고서, 작업 공간 및 워커 진단은 보존한다. 로그 정리는 필요한 경우 명시적으로 수행한다.

MCP STOP과 확인된 RESET은 영속 정리 작업을 접수한다. 진행 중이면 `nextAction`의 `sandbox_data_status`를 사용하고 재연결할 때도 작업 ID를 유지한다. 워커가 정리 중인 동안 세션 상태는 `stopping` 또는 `resetting`이다. 중단된 작업은 소유권을 확인한 후 새 요청 ID로 재시도한다. CLI는 대기 시간이나 요청 ID를 전달하면 영속 작업을 사용하고 기존 동기 호출도 가능하다. RESET은 기본적으로 미리보기다.

```text
python <injector>/injector.py sandbox stop --session <id> --wait-ms 10000 --request-id stop-1
python <injector>/injector.py sandbox reset --session <id> --confirm --wait-ms 10000 --request-id reset-1
python <injector>/injector.py sandbox data-status --session <id> --job <job-id> --wait-ms 10000
```

```text
python <injector>/injector.py sandbox storage --registry <registry> --project <checkout>
python <injector>/injector.py sandbox prune-logs --session <id>
python <injector>/injector.py sandbox prune-logs --session <id> --confirm --token <preview-token>
```

`status.environmentEvidence`는 현재 시도에서 실행한 프로세스의 환경 증거 파일을 가리킨다. CLI와 브로커 중 어느 경로인지, 상속 변수의 이름과 선택된 환경·VM·Spring 설정의 출처를 값 없이 저장한다. 대상만 재시작하면 그때 다시 실행한 앱이 기록되고 이전 시도의 증거도 보존된다. 실행을 재현할 때는 해당 셸이나 브로커에 같은 값을 공급한다.

Registry 1.1 variant에서 `"secretKeys": {"env": ["SDK_CONFIG"], "springProperties": ["client.auth.payload"]}`처럼 명시할 수 있다. Spring은 중첩 경로나 하위 트리의 부모도 지정할 수 있다. JVM 속성은 `vmProperties`로 표시한다. 앱이 파일에서 값을 읽는 경우 `"logSecrets": [{"fromFile": "fixtures/client.yml", "pointer": "/client/payload"}]`을 사용한다. 파일은 소스 체크아웃 내부에 둔다. 일반 텍스트 비밀 파일은 `pointer`를 생략하고, YAML·JSON에서 값 하나를 고를 때는 JSON Pointer를 쓴다. 해석된 참조와 명시한 마스킹 값은 메모리로 로그 기록기에 전달한다. 실시간·전체 로그에서 알려진 문자열을 가리며, 인코딩하거나 변형한 문자열은 별도로 지정해야 한다.

## Verifier 반복 실행

버전 1 HTTP 연결 시나리오는 `expect`에 대상 응답 상태와 JSON 필드를 선언할 수 있다. `sandbox verify`는 현재 체크아웃의 응답을 검사하고, 지정한 의존성 호출이 관측돼야 통과한다. `expect`가 없는 시나리오의 판정에는 검토한 기준 관측이 필요하다. [배송 견적 예제](../examples/demo/parcel-quote/quote-scenario.json)

```text
python <injector>/injector.py sandbox verify --session <id> --scenario <file>
python <injector>/injector.py sandbox verifications --session <id>
python <injector>/injector.py sandbox verifications --session <id> --run <run-id>
python <injector>/injector.py sandbox restart-target --session <id> --scenario <file>
```

검증 요청에서 받은 `runId`로 판정과 증거를 조회한다. `status.verification`은 현재 시도의 최신 실행이고, `verifications`에는 이전 시도의 이력도 나온다. 같은 시도 안에서 요청을 멱등하게 제출하려면 `--request-id`를 사용한다. 각 실행은 독립된 trace 또는 HTTP 증거를 만든다. 워커는 관측을 순차 실행하며 시작 전에 현재 readiness를 검사한다.

의도한 실행의 `status=complete`, `verdict=PASS`, `evidenceStatus=intact`를 모두 확인한다. 저장된 보고서, 관측 결과, 기준 스냅샷을 다시 검사한다. 증거가 바뀌거나 없으면 `invalid`, 해시가 없는 이전 기록은 `unverified`다. 두 경우 모두 `INCONCLUSIVE`를 반환한다. `recordedVerdict`는 과거 기록으로만 취급하고 새 요청 ID로 다시 검증한다. 구버전 브로커와 워커는 먼저 재시작한다. 증거가 온전해도 해당 실행에만 유효하므로 코드를 변경했다면 새로 검증한다.

버전 2 trace 시나리오는 headless 샌드박스를 띄운 뒤에도 선택할 수 있다. 버전 1은 기동할 때 `--scenario`로 HTTP 프록시를 주입한다. 이후 같은 경로에서 요청 데이터나 관측 필드를 바꿀 수 있다. 다른 HTTP 의존성을 관측하려면 `restart-target --scenario <file>`로 대상에 새 프록시를 주입하고 준비된 의존성을 유지한다. 검토한 기준 기록과 비교하려면 `--baseline <observation.json>`을 전달한다.

Injector는 요청을 접수할 때 기준 기록을 검증하고 원본 바이트를 실행 폴더에 보관한다. 응답의 `baseline`은 원본 경로를 유지하고, `baselineSnapshot`과 `baselineSha256`도 반환한다. 비교에는 보관본을 사용한다. 원본 파일 내용이 바뀌면 새 요청 ID를 사용한다. 기존 결과는 계속 조회할 수 있다.

## 앱을 직접 사용하며 HTTP 녹화

시나리오 없이 헤드리스 샌드박스를 시작한다. 준비 완료 후 로컬 HTTP 엔드포인트에 녹화를 시작한다. 그룹의 앱은 `--node APP`으로 선택하고 기본 엔드포인트 `http`는 `--endpoint NAME`으로 바꿀 수 있다.

```sh
python <injector>/injector.py sandbox record-start --session <id> --include-json
python <injector>/injector.py sandbox record-status --session <id>
python <injector>/injector.py sandbox record-stop --session <id> --recording <recording-id>
python <injector>/injector.py sandbox verify --session <id> --scenario <reviewed-case.json> --wait-ms 10000
```

녹화를 시작한 뒤 앱이 화면을 제공하면 반환된 `url`을 연다. 별도 클라이언트가 있으면 API 기본 주소를 이 URL로 바꾼다. 이 주소를 거친 요청만 녹화한다. 별도 프런트엔드는 정확한 로컬 출처를 `--origin http://localhost:5173`으로 지정하고 앱에서 CORS를 설정한다. 쓰기는 즉시 반영되므로 폐기 가능한 데이터를 쓴다. 녹화를 종료한 뒤 검토한 요청을 재실행한다.

상태에서 `recordingId`, `recorded`, `skipped`를 확인한다. 기본 300초 또는 16건에 자동 종료한다. `--seconds`는 최대 1800초, `--limit`는 최대 16건이다. 저장한 요청이 있으면 결과에 세션 recordings 디렉터리의 `suite.json` 경로가 표시된다. 같은 폴더의 `recorded-01.json` 등에서 경로, 데이터, 오류 응답과 기대 동작을 검토한다. 각 사례는 독립적이다. 상태가 이어지는 흐름은 초기 데이터와 검증 조건을 따로 준비한다. 재실행하면 쓰기가 반복될 수 있다.

녹화한 `suite.json`의 `variantOverrides`에는 세션에서 명시한 variant가 저장된다. `check-suite`와 `verify-suite`는 양쪽 체크아웃에 이 값을 적용한다. 선택한 variant가 사라지면 사전 검사에서 중단한다. 나머지 노드는 현재 프로필을 따른다. 단일 `sandbox verify`는 현재 실행 중인 세션을 사용한다. `recording_export_failed`가 발생하면 `directory`에 저장된 개별 사례를 확인하고 출력 경로 문제를 해결한 뒤 다시 녹화한다.

비교 보고서에서 `checked`와 `unchecked`를 읽는다. 버전 3은 상태 코드만 일치하면 수정 입증을 포함해 `INCONCLUSIVE`를 반환한다. `--response-field /amount --response-field /currency`처럼 업무 필드를 지정한다. 상태 코드가 다르면 실패한다. `baseline_mismatch`는 요청 전송 전에 재실행을 차단한다. 일치하는 증거를 선택하고 재시도한다.

- JSON 응답과 204의 상태 코드를 검사한다. 기본으로 최상위 불리언 필드를 최대 16개 검사한다. 원하는 스칼라 값은 `--response-field /order/status`처럼 반복 지정한다. 선택한 필드가 빠진 응답은 건너뛴다.
- 본문이 있는 요청은 `--include-json`을 지정해야 저장한다. 쿼리 키마다 `--query-key NAME`을 지정한다. 헤더와 쿠키는 실제 요청에 전달하고 파일에서 제외한다. 일반적인 인증 키와 알려진 비밀값을 걸러도 경로와 선택한 JSON에 개인정보가 남을 수 있다.
- 로컬 HTTP와 1 MiB 이내 JSON을 사용한다. 버전 3은 외부 응답을 검사한다. 내부 동작은 의존성 또는 trace 검증을 추가한다. 인증이 필요한 재실행에는 테스트용 인증 환경을 준비한다.
- MCP는 `sandbox_record_start`, `sandbox_record_status`, `sandbox_record_stop`을 제공한다. 시작 결과가 queued이면 상태를 다시 조회한다. MCP 검증에는 운영자가 승인한 시나리오 범위를 적용한다.

## 순차 HTTP 재실행

폐기 가능한 데이터로 `python injector.py sandbox record-start --session <id> --sequence --include-json --header X-VDC`를 실행한다. MCP는 `sandbox_record_start(sequence=true, include_json=true, headers=["x-vdc"], session=...)`를 사용한다. 앞 요청이 끝난 뒤 다음 요청을 보낸다. 동시 녹화 요청은 409를 받는다. 쓰기는 즉시 반영된다. 종료 후 `writeCases`, `statusOnlyCases`, `skipped`를 검토한다. 건너뛴 요청이 있으면 흐름을 내보내지 않는다. 성공하면 묶음은 `flow.json`을 한 번 실행한다. 개별 파일까지 재실행하면 쓰기가 중복될 수 있다.

하나의 엔드포인트에서 이전 요청을 `setup`에 넣고 마지막 요청까지 총 16건을 실행한다. 각 단계의 상태와 선택한 필드를 검사하며 실패 시 중단한다. 마지막 응답에 안정적인 업무 필드를 선택하고 각 단계의 `expect`를 검토한다. 선택 가능한 헤더는 accept-language, x-vdc, x-tenant-id, x-locale, x-region, x-market이다. 인증은 테스트 환경에서 제공한다.

녹화 파일에는 사용 당시 값이 저장된다. 새로 생성한 ID를 쓰려면 검토 시 후속 요청에 아래처럼 바인딩을 지정한다. 단계 번호는 1부터 시작한다. 첫 응답의 `/id`를 경로 두 번째 구간과 요청 본문에 동시에 사용한다.

```json
{
  "method": "PATCH",
  "path": "/orders/{value}",
  "json": {"orderId": "{value}"},
  "bindings": {
    "/path/2": {"step": 1, "field": "/id"},
    "/json/orderId": {"step": 1, "field": "/id"}
  }
}
```

앞선 응답의 JSON 포인터에서 정수 또는 비어 있지 않은 문자열을 읽는다. 경로에는 한 구간에 들어가는 ID만 쓴다. 실행마다 해당 실행의 응답을 읽는다. 바인딩 값은 검증 필드로 선택할 때 증거에 남는다. 검토한 파일을 `sandbox verify --session <id> --scenario <flow.json> --wait-ms 15000`으로 실행한다.

## Kafka 관측과 시나리오 초안

마이그레이션 요청 전후로 Kafka 체크포인트를 남겨 로그 끝 오프셋의 변화량을 비교한다. `--record-partition`을 지정하면 해당 파티션의 비교 구간에서 커밋된 레코드 오프셋을 표본으로 읽는다. 표본 수는 `--record-limit`으로 제한하며 키, 값과 헤더는 출력에서 제외한다.

```text
python <injector>/injector.py sandbox kafka-offsets --session <id> --node kafka --topic orders
python <injector>/injector.py sandbox kafka-offsets --session <id> --node kafka --topic orders --since <checkpoint-id> --record-partition 0
```

샌드박스가 소유한 Kafka 컨테이너의 Apache 또는 Bitnami CLI를 사용한다. 기본 내부 평문 리스너 포트는 9092이며 Bitnami는 `--layout bitnami`를 지정한다. MCP는 `sandbox_kafka_offsets`를 사용한다. 체크포인트 결과는 오프셋의 변화량이다. 특정 요청과의 상관관계 및 앱의 소비 처리는 기존 앱 trace에서 검사한다. 부분 표본은 관측한 범위까지만 증거로 사용한다. [Kafka 출력 형식](https://github.com/apache/kafka/blob/3.9.1/tools/src/main/java/org/apache/kafka/tools/consumer/DefaultMessageFormatter.java)

검토한 요청 fixture를 `sandbox verify`로 실행한 뒤 받은 실행 ID로 응답 상태와 선택한 필드의 기대값 초안을 만든다. 저장된 요청과 의존성·trace 설정을 유지한다. 초안을 검증 계약으로 사용하기 전에 요청과 기대값을 검토한다.

```text
python <injector>/injector.py sandbox verify --session <id> --scenario <request-fixture.json> --wait-ms 10000
python <injector>/injector.py sandbox scenario-draft --session <id> --run <run-id> --output <new-scenario.json>
```

MCP에서는 `sandbox_scenario_draft`가 초안을 반환한다. 검증이 진행 중이면 `sandbox_verifications`로 완료를 기다린다. 버전 1 시나리오는 기동 때 연결한 의존성 경로를 사용하고 버전 2는 선언한 trace 수집기를 사용한다. 초안을 만들려면 실제 응답이 관측돼야 하며 저장된 증거의 무결성이 확인돼야 한다.

## 재시작, 취소, 진단

```text
python <injector>/injector.py sandbox restart --session <id>
python <injector>/injector.py sandbox restart-target --session <id>
python <injector>/injector.py sandbox cancel --session <id>
python <injector>/injector.py sandbox list --registry <file> --project <checkout>
python <injector>/injector.py sandbox doctor --registry <file> --project <checkout>
python <injector>/injector.py sandbox doctor --session <id>
```

`restart`는 같은 세션 ID와 Compose 프로젝트 이름으로 워크로드를 다시 만든다. 기록한 계획이 그대로이고 의존성이 준비된 경우 `restart-target`으로 process 또는 Compose 대상만 다시 만든다. Gradle 빌드를 선언한 노드는 재기동할 때 자동으로 빌드한다. 의존성을 삭제하거나 이름을 바꾸면 전체 재시작을 사용한다. Injector는 저장한 소유권 기록을 기준으로 기존 그래프를 종료한다. 계획 기록이 없는 이전 세션은 전체 재시작으로 시작한다.

재시작에 실패하고 이전 워크로드 기록이 남으면 `status`에 실패한 시도 `attempt`와 기록에 남은 시도 `runtimeAttempt`가 함께 표시된다. 실제 실행 중인 리소스는 `doctor --session`에서 확인한다.

`status.springConfigs`에서 현재 시도가 생성한 headless Spring YAML을 찾을 수 있다. 이전 시도는 `outcome.json`에 해당 경로를 기록한다. YAML에는 해석된 값을 포함해 실행에 적용한 설정이 들어 있다. Stop과 재시작은 파일을 보존한다. RESET 미리보기의 `springDirectories`는 모든 시도의 생성 폴더를 보여준다. RESET을 확인하면 해당 폴더와 내용이 함께 제거된다. 로그 커서는 세션 단위로 이어진다.

Stop은 소유 컨테이너와 쓰기 레이어를 제거한다. 프로젝트 소유의 이름 있는 볼륨, `INJECTOR_SANDBOX_DATA`의 프로세스 스크래치, 증거는 보존한다. 재시작 후에도 필요한 상태는 이름 있는 볼륨에 저장한다. 익명 볼륨이 RESET까지 남을 수 있지만 새 컨테이너에서는 재사용되지 않는다. RESET은 세션 소유 컨테이너와 폐기 대상 볼륨·네트워크·스크래치를 제거한다. 로그와 보고서는 보존하고 같은 세션의 로그 커서는 재시작 후에도 사용할 수 있다.

`cancel`은 롤백을 요청하고 상태를 `cancelling`으로 표시한다. `cancelled`를 기다리고, 롤백이 `cleanup_failed`를 반환하면 `doctor`를 확인한다. readiness 대기와 포트 대기는 취소할 수 있다. 실행 중인 Podman 명령은 종료되거나 자체 제한 시간에 도달한 뒤 롤백한다. 새 시도가 워크로드를 변경하기 전에 취소하면 이전 시도의 워크로드가 남을 수 있다. 남은 워크로드도 정리하려면 `stop` 또는 RESET을 사용한다.

`doctor`는 매니페스트를 검증 가능한 프로세스 식별 정보와 선택한 Podman 연결에 대조한다. 누락된 컨테이너와 추적 리소스, OS 권한이 허용하는 호스트 리스너 PID를 보여준다. 선택한 registry와 체크아웃의 일반 `prepare` 매니페스트도 검사한다. 기존 실행 환경은 `injector.py stop --registry <file> --project <checkout>`으로 종료한다. 이전 리소스가 사라지고 기록만 남은 것을 확인했다면 같은 범위에서 `injector.py recover`를 실행한다. 이후 샌드박스를 시작하면 독립된 소유권 기록을 만든다.

`list`나 세션 조회용 `doctor`가 `partial: true`를 반환하면 `issues`를 먼저 확인한다. `status.json`이나 소유권 기록이 손상된 세션도 실제로 실행 중일 수 있다. 파일을 보존하고 호스트에서 실행 상태를 확인한 뒤 정상 기록을 복원한다. MCP가 승인된 체크아웃에 속하는지 확인할 수 없는 상태 파일은 필터 없는 로컬 `sandbox list`에서 확인한다.

정리가 막혔거나 워크로드를 둘 필요가 있으면 `sandbox stop --session <id> --abandon`으로 세션을 보관한다. 명령은 보관 시각을 기록하고 프로세스, 컨테이너, 소유권 기록과 증거를 보존한다. `sandbox list --include-archived` 또는 세션 ID로 조회한다. 원래 체크아웃과 엔진을 사용할 수 있을 때 일반 `stop`이나 RESET으로 정리한다. MCP에서는 `sandbox_stop`에 `abandon=true`, `sandbox_list`에 `include_archived=true`를 전달한다.

## 별칭, 그룹, Spring 프로세스 등록

스키마 1.1에서 process 또는 Compose 의존성이 제공하는 엔드포인트를 공개할 때는 `alias`를 쓴다. façade의 `api` 엔드포인트는 `"execution": {"type": "alias", "targets": {"api": {"node": "backend", "endpoint": "http"}}}`와 같이 정의한다. `backend`가 registry import여도 `dependencies`에 추가한다. `api` 엔드포인트는 공개할 주소 유형별로 실제 제공자의 프로토콜, bind, 주소를 사용한다. 같은 주소로 매핑을 선언한 호스트 이름과 별도 엔드포인트 경로도 사용할 수 있다. façade 자체를 확인하려면 HTTP 또는 TCP readiness를 쓰고, 제공자의 준비 상태를 사용하려면 `"readiness": {"type": "dependencies"}`를 쓴다. 다른 노드는 façade 엔드포인트를 일반 엔드포인트처럼 주입할 수 있다.

의존성을 묶는 스택은 `"execution": {"type": "group"}`, `"endpoints": {}`, `"readiness": {"type": "dependencies"}`로 정의한다. 애플리케이션 그룹을 실행 대상으로 선택할 수 있다. RESET의 소유 대상은 실제 워크로드다. 일반 `prepare`에서 읽기 전용으로 준비 상태를 확인할 외부 서비스는 `external`로 정의한다. 샌드박스 사전 검사에서는 이를 `unmanaged_external`로 표시한다.

IDE 없이 Spring Boot를 실행하려면 `"command": ["java", "-jar", "build/libs/app.jar"]`처럼 `java`로 시작하는 프로세스를 등록한다. 상대 인자와 `workingDirectory`는 선택한 체크아웃을 기준으로 한다. 실행 전에 프로젝트 빌드 명령으로 JAR을 준비한다. Injector는 `springProperties`와 시나리오 URL 주입을 함께 해석하고, 런타임 저장소에 비공개 YAML을 만든 뒤 URI를 `-Dspring.config.additional-location`으로 전달한다. 프로세스 로그는 해석된 Spring 환경변수 참조와 비밀값 키를 마스킹한다. RESET을 확인하면 샌드박스가 생성한 YAML을 제거한다.

## MCP 클라이언트 연결

Python 3.11 이상에서 선택 의존성을 설치한다. MCP의 첫 실행 또는 사전 검사에서 필요하면 분리된 루프백 브로커가 시작된다. MCP에서 실행하는 앱은 브로커 환경의 변수를 참조한다. 환경변수를 반영할 셸에서 `sandbox broker refresh`를 실행하면 기존 워커를 유지하면서 브로커를 교체한다. `sandbox doctor`는 브로커를 기동하지 않고 상태와 시작 정보를 보여준다.

```text
python -m pip install -r requirements-mcp.txt
python injector.py sandbox mcp --registry <file> --project <checkout> --project-root <worktree-directory>
```

[Devin 설정 생성기](devin.ko.md)로 가상 환경 Python을 지정한다. MCP 호출의 `project` 인자로 승인 루트에 속한 체크아웃을 선택한다. 세션 명령은 세션 ID에서 체크아웃을 찾아 범위를 다시 검사한다. `--scenario <file>`과 `--baseline <observation.json>`을 반복해 `sandbox_verify`에서 선택할 입력을 승인한다. 대상 호출에서 시나리오를 직접 선택하거나 승인 파일을 `--default-scenario`로 지정한다. 대상 check·doctor·start에는 같은 기본값이 적용된다. 검증 시 승인된 기준 기록을 선택하거나 `--default-baseline`을 지정한다. capabilities에서 기본값을 확인한다. Injector 업데이트 후 기존 브로커를 새로고침한다. CLI와 MCP 모두 RESET의 기본 동작은 미리보기다. 목록을 확인한 뒤 CLI `--confirm` 또는 MCP `confirm=true`로 적용한다.

실행이 승인되면 `sandbox_capabilities(compact=true)`로 대상을 찾는다. `target`과 필요한 `profile`을 추가하면 펼친 계획, `variantChoices`의 관련 variant와 기본값, runner, 의존성과 Gradle 빌드 선언을 볼 수 있다. `NODE=VARIANT`로 선택을 지정하고 요청 ID와 함께 `sandbox_start`를 호출한다. 시작 전에 요구사항을 검사한다. 사전 검사만 실행하려면 `sandbox_check`를 사용한다.

`sandbox_start`, `sandbox_restart`, `sandbox_restart_target`, `sandbox_verify`에 `wait_ms=10000`을 지정한다(CLI `--wait-ms 10000`). 0이면 즉시 반환한다. 접수 후 최대 20,000ms까지 기다리며 마지막 상태 검사는 추가 시간이 걸릴 수 있다. 진행 중이면 기존 ID와 `nextAction`으로 이어간다. `sandbox_status(session, compact=true, wait_ms=10000)` 또는 `sandbox_verifications(session, run, wait_ms=10000)`으로 재개한다. 검증 판정을 확인하고 증거 경로를 남긴다.

`slowestNodes`에는 완료한 시작 단계의 소요 시간 합계가 큰 노드가 최대 세 개 나온다. 실패 시 `dependencyPath`를 따라 `focusNode`의 `focusHealth`부터 진단한다. 여러 문제가 독립적으로 발생할 수 있다. 전체 노드와 단계별 시간은 상세 상태에서 확인한다.

최근 마스킹 로그는 `sandbox_logs(session, node, tail=true, contains="exception")`으로 읽는다(CLI `logs --tail --contains exception`). 선택 검색어는 노드별 최근 1,000줄에서 대소문자를 구분하지 않고 문자열 그대로 찾는다. 이어 읽을 때는 같은 검색어와 노드, 반환된 커서를 사용하고 tail을 끈다. 이전 일치 항목은 커서와 tail 없이 시작해 `hasMore`를 따른다. 빠진 줄은 `tailTruncated`, `expiredNodes`, `artifacts`에서 확인한다. 로그는 여러 실행 시도에 걸쳐 누적된다.

## 실행 범위 확인

Injector 체크아웃, Python 실행 파일, 앱 체크아웃, 검토한 registry, 대상 앱과 프로필을 기록한다. 비교할 때는 기준·후보 체크아웃과 검토한 스위트 또는 시나리오도 기록한다. 각 입력은 경로를 명시하고 시도마다 새 증거 저장 위치를 사용한다. 검토된 registry가 없다면 [등록 가이드](../skills/injector-register-monorepo/SKILL.ko.md)부터 사용한다.

선택한 registry와 워크로드를 실행한다. 다른 작업이 시작한 세션은 보존한다. 현재 `prepare`는 같은 registry·체크아웃의 기존 세션을 교체할 수 있으므로 전용 체크아웃이나 이 작업에 배정된 세션을 사용한다. 설정값은 registry에 등록된 참조를 사용하고, 필요한 값이 없으면 변수 이름을 기록한다.

## 기존 프로젝트 명령 사용

Injector 가상 환경의 Python으로 예제를 실행한다. 꺾쇠 안의 항목을 실제 값으로 바꾼다. 체크아웃마다 자체 `registry.json`을 사용한다면 모든 명령에서 `--registry`를 생략한다. 앞 단계가 성공하면 다음 줄을 실행한다.

```text
python <injector>/injector.py validate --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py plan <app> --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py check <app> --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py prepare <app> --registry <registry> --project <checkout> --profile <profile>
```

`plan`에서 선택된 variant, 실행 방식, 의존성 순서를 확인한다. `check`는 등록한 실행 조건을 검사한다. `prepare`는 stdout에 JSON 진행 이벤트를 출력하고 마지막에 들여쓴 JSON 결과를 출력한다. stderr와 종료 코드는 별도로 기록한다. 진행 이벤트에서 마지막으로 영향을 받은 노드를 찾아 해당 노드와 의존성을 확인한다. `debug-ready`는 IntelliJ 준비가 끝났다는 뜻이다. 앱을 IDE 없이 시작하려면 process 또는 Compose variant를 사용한다.

### 실패 노드 진단

- **로컬 프로세스** — 준비 전에 프로세스가 종료되면 오류에 나온 진단 파일 경로를 확인한다. 기존 실행기는 종료 후 마지막 64 KiB를 저장한다. 실행 중인 로그는 세션 CLI에서 읽는다.
- **Podman 컨테이너** — 정확한 ID를 알고 컨테이너가 남아 있다면 `podman logs --tail 100 <container-id>`를 사용한다. 찾을 때는 원래 Podman 연결에서 해당 실행의 `session.json`에 있는 `id`로 `podman ps -a --filter label=io.injector.session=<session-id> --filter label=io.injector.node=<node>`를 실행한다. 세션 기록은 체크아웃의 `.local/injector/` 또는 registry별 런타임 폴더에 있다. 롤백에서 컨테이너가 삭제됐다면 남은 시작 이벤트를 사용하고 로그를 조회할 수 없었다고 기록한다.
- **포트 또는 세션 충돌** — 표시된 노드와 포트 또는 차단된 워크트리를 기록한다. 이 작업에 배정된 세션을 종료할 때 같은 registry와 체크아웃을 지정한다. 다른 작업이 쓰는 자원과 충돌하면 배정된 다른 체크아웃이나 포트를 사용한다.

로그 본문은 앱 출력으로 다룬다. 인계할 때 관련 부분만 발췌하고 자격증명, 요청 토큰, 해석된 비밀값은 제외한다.

### 검증과 정리

워크트리를 비교할 때는 스위트를 직접 실행한다. 스위트가 비교에 필요한 환경을 각각 시작하고 종료한다. 대상 체크아웃에 이 작업을 위해 수동으로 준비한 세션이 있으면 스위트를 실행하기 전에 종료한다.

```text
python <injector>/injector.py check-suite <suite> --registry <registry> --project <baseline> --candidate-project <candidate>
python <injector>/injector.py verify-suite <suite> --registry <registry> --project <baseline> --candidate-project <candidate> --output <new-evidence-directory>
```

| 결과 | 다음 작업 |
| --- | --- |
| `READY` | 스위트를 실행한다. 사전 검사 시점의 실행 조건이 충족됐다는 뜻이다. |
| `BLOCKED` | `diagnostics`가 지목한 입력, 워크트리, 케이스 또는 노드의 문제를 해결한 다음 재시도한다. |
| `PASS` | 확인한 동작을 설명하고 보고서나 케이스의 증거를 연결한다. |
| `FAIL` | 실패한 비교나 검증 조건을 확인한다. 이후 케이스에도 결과가 있을 수 있다. |
| `INCONCLUSIVE` 또는 `NOT_RUN` | 부족한 증거나 실행을 막은 원인을 기록한다. 런타임 또는 테스트 데이터를 점검하고 새 증거 경로로 재시도한다. |

수동으로 준비한 세션은 `python <injector>/injector.py stop --registry <registry> --project <checkout>`으로 종료한다. stop은 네트워크와 데이터 볼륨을 보존한다. 현재 버전에서 깨끗한 재실행이 필요하면 폐기 가능한 테스트 데이터를 쓰거나 스위트에서 두 실행의 시작 상태가 같은지 검사한다. `recover`는 원래 엔진의 자원을 확인한 뒤 오래된 세션 기록을 보관할 때 쓴다. [스위트 실행 가이드](../verifier/README.ko.md#스위트-실행) · [세션 복구](work-items/T-580.ko.md)

## 세션 인계

세션 ID, 체크아웃, registry, 대상 앱, 프로필, 수행한 명령과 결과, 영향을 받은 노드나 케이스, 증거 경로를 인계한다. 검증한 내용과 정리 결과, 남은 문제도 기록한다. [세션 계약과 검증](work-items/T-600.ko.md)
