# AI를 위한 실행용 registry 관리 가이드

[English](runtime-registry-guide.md) · **한국어**

이 가이드는 레포를 탐색해 검토된 실행 등록을 작성·수정할 때 사용한다. 최초 조사 결과에 미확인 값이 많으면 먼저 등록 프로토콜의 초안·findings를 작성한다. 사용자가 등록 파일 관리를 요청한 범위에서는 파일 수정과 무기동 검증을 수행하고, 조사만 요청한 경우 실행 설정 적용으로 범위를 확대하지 않는다.

## 1. 실제 계약 확인

작업 대상 레포와 Injector 소스 레포를 구분한다. Injector 위치를 현재 작업 문맥에서 확인하고 다음을 필요한 부분만 읽는다. 위치를 알 수 없으면 실행 형식을 추정하지 말고 확인한다.

- `docs/index.md`에서 현재 완료한 기능과 관련 T-ID.
- `schemas/registry-v1.schema.json`: v1.0 기본 실행 계약.
- `schemas/registry-v1.1.schema.json`: springProperties·springProperty 주입을 추가한 계약.
- `examples/registry/registry.json`, `examples/spring-config/registry.json`: 실제 검증 예시.
- `injector_core/registry.py`, `resolution.py`, `rendering.py`: 계약만으로 불명확한 해석·제한 사항.

기본 저장 위치는 Injector 저장소의 `registries/<레포-ID>/registry.json`이다. 그 아래 `nodes/`에 앱·인프라별 파일을 두고 `nodeFiles`에는 `nodes/catalog.json`처럼 registry 폴더 기준 상대경로를 나열한다. 워크트리가 달라져도 같은 registry 폴더를 사용하고 `--project`만 바꾼다. 로컬 설정을 넣는 `registries/` 전체는 Injector Git에서 제외한다.

새 모노레포 등록은 Injector 저장소의 `examples/demo/registry.json`에서 데이터 구조를 참고한다. 각 파일은 `id`, `kind`, `variants`를 가진 노드 한 개다. 기존 `nodes` 인라인 등록은 유지하거나 순차적으로 옮긴다. 두 곳에 같은 ID를 정의하지 않는다.

대상과 variant 선택은 `registry.json`의 `profiles`에서 유지한다. 앱의 설정은 그 앱의 variant와 `profileOverrides.<프로필>`에 둔다. 기존 루트 `profiles.<프로필>.overrides.<노드>`는 마지막에 적용되므로 이전할 때 최종 값과 VM 옵션 순서를 확인한다. `workingDirectory`, `projectPath`, Compose 파일의 경로 기준은 대상 소스 폴더다.

Registry만 선택해 불러오려면 확인한 체크아웃을 `projectRoot`에 등록한다. Registry 파일 기준 상대 경로나 운영체제의 절대 경로를 쓴다. 여러 프로필 중 주로 쓰는 프로필이 있으면 `defaultProfile`에 지정한다. IntelliJ XML의 위치가 확인되면 variant의 `execution.runConfigPath`에 `projectPath` 기준 상대 경로를 적는다.

Spring 설정이나 실행별 fixtureManifest가 필요하면 검토 후 v1.1로 올린다. 기존 ID·profile·사용자 확정값을 유지하고 변경 이유를 남긴다. 근거는 registry 폴더의 `onboarding/findings.md`에 기록한다.

로컬 파일이 필요하면 선택한 실행의 `execution.fixtureManifest`를 선언 registry 기준으로 지정한다. 샘플만 manifest 옆에 두고 목적지는 앱 checkout 기준으로 적는다. `registry-tools scaffold` 미리보기로 목적지를 확인한다. `sandbox start`는 없는 파일만 생성한다.

로컬 Redis 클러스터마다 <cluster>.ips와 <cluster>.variables.json을 [두 파일이 포함된 예제](../../../examples/local-auth/fixtures.json)처럼 manifest에 함께 선언한다. 주소 문법과 필수 JSON 키는 로더에서 확인한다. 모르는 키는 검토 대상으로 남긴다. 전용 로컬 variant에서 localPolicy.envEquals로 stage·region·프로필·refresh 설정을, loopbackEndpoints로 주입된 URL과 Redis 호스트를 검사한다. 게이트웨이와 upstream의 최종 설정 출처를 각각 추적해 onboarding/findings.md에 남긴다.

`@Value`가 누락되면 `springConfig.sources`에 `@PropertySource`를 선언한 의존 모듈도 포함한다. `sandbox check`의 `propertySources`에서 발견 경로와 미확인 선언을 확인한 후 필요한 키를 결정한다. [실행 가이드](../../../docs/agent-runtime.ko.md)

IntelliJ의 projectPath는 .run을 읽는 IDE 프로젝트 루트이며 서비스 소스 폴더와 같다고 단정하지 않는다. 모노레포 전체를 하나의 프로젝트로 열면 보통 projectPath는 루트이고 module이 서비스를 구분한다. 서비스를 별도 프로젝트로 여는 흐름이면 그 프로젝트 경로를 지정한다. 실제 IDE 실행 방식을 확인해 XML이 잘못된 하위 폴더에 생성되지 않게 한다.

기존 Gradle Boot registry에 headless 실행을 추가하려면 검토된 IntelliJ variant를 `headless`로 복사하고, 스키마 1.1에서 실행 설정을 `{"type": "process", "workingDirectory": "apps/orders", "gradleBootJar": {"buildRoot": "apps", "task": ":orders:bootJar"}}`처럼 지정한다. 빌드 루트는 소스 체크아웃 기준 상대 경로다. 실행 시 선택한 태스크가 생성한 아카이브를 사용한다. [CI 기동 검증](../../../docs/agent-runtime.ko.md)

Compose variant의 `execution`에도 같은 `gradleBootJar`를 선언할 수 있다. 서비스의 Compose `build`와 Dockerfile이 해당 태스크의 원본 아카이브를 읽는 경로를 확인한다. 실행 전 호스트 Gradle이 산출물을 준비한다.

## 2. 앱의 읽는 방식부터 추적

`rg --files`로 모듈·설정·실행 정의를 찾고 다음 단서를 좁혀 조사한다. 키 이름만 보고 채널을 정하지 않는다.

| 근거 | 등록할 위치 |
|---|---|
| JVM의 -Xmx, -XX, -javaagent 등 | vmOptions 인자 배열 |
| System.getProperty 또는 그 값을 읽는 wrapper | vmProperties의 이름 있는 키. raw -D 문자열은 쓰지 않음 |
| System.getenv 또는 필수 환경변수 계약 | env |
| Spring Environment, @Value, @ConfigurationProperties | v1.1 springProperties 또는 기존 placeholder에 필요한 env |
| YAML 파일을 직접 열어 자체 파싱 | Spring 외부 설정으로 덮어쓸 수 있다고 단정하지 않음. 별도 입력 경로 확인 |
| Vault API 클라이언트 | 요청 경로·응답 키 조사 후 서비스 ID별 대역. 실제 비밀값 조회와 구분 |

Spring 앱의 프로필·import·실행 설정과 직접 읽는 코드는 [Spring 설정 조사 체크리스트](spring-configuration-audit.ko.md)로 대조한다.

## 3. Spring 설정 배치

예시 부분 구조이며 전체 등록 형식은 실제 스키마를 따른다.

```json
{
  "vmOptions": ["-Xmx512m"],
  "vmProperties": {
    "spring.profiles.active": "local",
    "company.runtime.mode": "local"
  },
  "springProperties": {
    "server.port": 18090,
    "clients.payment.timeout": 3000,
    "app.labels": ["local", "isolated"],
    "app.password": {"fromEnv": "LOCAL_APP_PASSWORD"}
  }
}
```

적용 규칙:

- springProperties의 최상위 키는 Spring property 이름이다. 숫자·boolean·리스트·맵은 JSON 타입을 유지한다. 필요한 leaf별 override를 하려면 dotted key로 나눈다.
- Injector는 defaults → 선택 variant → 노드의 profileOverrides → 루트 프로필의 overrides 순서로 같은 최상위 키를 교체한다. 리스트·맵 값은 키 단위로 교체하며, 생성 YAML과 원래 설정의 결합은 해당 버전의 Spring 바인딩 규칙을 따른다.
- env·vmProperties가 같은 Spring 키를 덮지 않는지 확인한다. 도구는 정확한 VM 키와 기본 env 이름 변환의 충돌을 검사하지만, 모든 relaxed binding 별칭·상속 환경·프로그램 인자를 분석하는 것은 아니다.
- System.getProperty 전용 값은 Spring YAML로 옮기지 않는다. YAML 값은 JVM 시스템 속성으로 자동 등록되지 않는다.
- 의존 주소는 literal로 복사하기보다 injections의 springProperty 채널과 node/endpoint/context/component 참조를 사용한다. 이 채널은 v1.1부터 지원한다.
- 원본 application YAML은 수정하지 않는다. render가 별도 YAML을 만들고 VM 속성 spring.config.additional-location으로 그 경로를 연결한다. 기존 additional-location과 충돌하면 임의 제거·교체하지 말고 기존 로딩 목적을 조사한다.
- bootstrap용 spring.config.*와 active/default/include profile 선택은 vmProperties 또는 env에 둔다. 생성 YAML 안에 넣어 읽기 순서를 바꿀 수 있다고 가정하지 않는다.
- 비밀값은 fromEnv 참조로 남긴다. Spring YAML은 ${ENV_NAME} placeholder를 생성한다. 실제 값은 앱 실행 환경에서 제공한다. 등록·진단·커밋에 실제 자격증명을 넣지 않는다.

현재 render는 IntelliJ 타입에만 제공된다. Compose 컨테이너의 YAML 마운트·경로 변환은 아직 없다. env/vmProperties의 fromEnv 실제 값을 XML에 영구 저장하는 경로도 거부한다. 이 경우 준비되지 않은 기능을 스키마 수정으로 우회하지 말고 런타임 주입의 미구현 범위를 기록한다.

소스와 프로필을 registry에 등록하면 `prepare <app-id> --registry <registry-folder>`로 준비한다. 다른 소스와 프로필은 `--project`와 `--profile`로 지정한다. 등록 스킬은 정적 검증을 진행한다. 클릭 화면은 Injector 루트의 `Start-Injector.vbs`, `Start-Injector.command` 또는 `serve --open`으로 열고 registry를 선택한다. process·Compose·external 의존성을 DFS 순서로 준비하고 IntelliJ 대상은 Debug용 구성을 만든다. IntelliJ 타입을 하위 의존성으로 등록하면 자동 실행되지 않으므로 process/Compose variant를 조사한다. Compose에는 env만 합성하며 VM 설정은 Compose 서비스의 명령에서 정의한다. Spring YAML은 IntelliJ 대상만 지원한다. process에 vmOptions/vmProperties가 있으면 실행 파일은 java여야 한다. 기존 프로세스·컨테이너를 포트만 보고 재사용하지 않으므로 전용 Compose projectName과 충돌 없는 호스트 포트를 확인한다. `--mode dummy/real`은 프로필 별칭이다.

스냅샷이 필요한 로컬 서비스는 [복원 예제](../../../examples/demo/monorepo/README.ko.md#로컬-데이터-복원)를 따른다. 이미지의 Config.Volumes와 실제 저장 경로를 모두 확인한다. 서비스 데이터에는 전용 Compose 볼륨 키를 쓰고 name·external·container_name을 생략한다. 스냅샷 전에는 sandbox check 결과와 정지 후 캡처 목록을 대조한다.

## 4. 근거와 갱신 순서

1. 앱 ID·프로필·선택 variant를 정하고 현재 등록의 사용자 확정값을 읽는다.
2. 각 값의 파일:줄, 읽는 코드, 적용 profile, 로컬 변경 목적, 채널을 findings 표에 남긴다. 비밀값 자체는 기록하지 않는다.
3. 앱·인프라 노드와 접속점을 등록하고 의존성은 ID로 연결한다. 공통 DB·브로커를 서비스마다 복제하지 않는다.
4. 로컬 값이 확인된 항목만 등록한다. 미확인 값은 findings의 질문으로 남긴다. 실행용 스키마의 필수값을 null·가짜 포트·임의 mainClass로 채우지 않는다.
5. 변경한 서비스·프로필의 diff를 확인하고 기존 설정을 잃지 않았는지 검증한다. 여러 앱을 갱신하면 영향받는 공유 의존성도 확인한다.

## 5. 검증 명령과 완료 보고

아래 명령의 Injector 경로와 target 경로는 실제 위치로 바꾼다. validate는 구조를 검사하고 plan은 순서를 계산하며 check는 선택한 앱의 등록 설정과 실행 조건을 검사한다. 이 세 명령은 런타임 상태와 소스 파일을 유지한다. resolve는 환경 참조를 읽고 값을 가린 출처를 출력한다. render는 앱 실행 없이 파일을 생성한다.

```text
python <Injector>/injector.py validate --project <target> --registry <registry-folder>
python <Injector>/injector.py plan <app-id> --project <target> --registry <registry-folder> --profile <profile>
python <Injector>/injector.py check <app-id> --project <target> --registry <registry-folder> --profile <profile>
python <Injector>/injector.py resolve --project <target> --registry <registry-folder> --profile <profile> --node <node>
python <Injector>/injector.py render --project <target> --registry <registry-folder> --profile <profile> --node <node>
```

외부 registry를 쓰면 생성물은 registry 폴더의 `.local/injector/<워크트리-ID>/`에 모인다. IntelliJ에서 생성된 실행 구성을 가져와 Debug한다. 생성물은 재생성 시 덮어쓰며 원본 입력으로 역사용하지 않는다.

완료 보고에는 변경한 앱·프로필, 실제 수행한 검증, 미확인 값, 지원하지 않는 읽기 방식, 실제 앱 실행 여부를 구분한다. validate·plan 성공을 실제 앱 기동 성공으로 보고하지 않는다. 회사 레포가 제공되지 않았으면 가상의 근거 경로를 실제 조사 사실로 제시하지 않는다.

필수 `fromEnv` 변수가 없어도 `validate`와 `plan`은 통과할 수 있다. `resolve` 오류에 변수 이름이 없으면 선택된 노드에 실제로 적용되는 설정에서 참조 변수 이름과 출처를 찾는다. 확인 권한이 있으면 최종 실행 환경에서 값의 존재 여부만 확인한다. 현재 셸과 IntelliJ가 사용하는 환경은 다를 수 있다. 남은 변수는 누가 공급하는지 묻고 어떤 검증이 막혔는지 기록한다.
