# Injector

[English](README.md) · **한국어**　|　[첫 실행](#첫-실행) · [배송 견적 예제](#상자-세-개의-배송비는-얼마일까) · [상세 가이드](docs/local-guide.ko.md) · [개발 현황](docs/status.ko.md)

**디버깅할 앱을 고르면 Injector가 필요한 서비스를 순서대로 준비하고, 앱에 접속 주소와 설정을 넣어 준다.** IntelliJ에서 중단점을 걸거나 IDE 없이 JVM 앱을 실행할 수 있다. 수정 전후의 차이를 입증해야 할 때는 함께 들어 있는 **Verifier**로 테스트 결과와 서비스 호출을 비교한다.

![Injector가 registry.json에서 프로필과 대상을 읽고 의존성과 설정을 준비해 IntelliJ 또는 헤드리스 JVM에 전달한다.](docs/images/injector.svg)

예를 들어 상품 조회 API의 대역을 실제 Catalog 서비스로 바꾸면 데이터베이스가 하나 더 필요하고 API 주소도 바뀐다. 이 관계를 [레지스트리](examples/demo/registry.json)에 한 번 기록하면 팀원과 에이전트가 같은 실행 계획을 확인할 수 있다.

## 첫 실행

저장소 루트에서 **Python 3.10 이상**으로 시작한다. 아래 `plan`은 서비스 기동이나 파일 생성 없이 실행 순서를 JSON으로 보여 준다. JDK, Podman, IntelliJ 설치는 생략해도 된다.

**macOS**

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

**Windows · PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

PowerShell에서 활성화 스크립트가 차단되면 설치와 이후 명령의 `python` 대신 `.\.venv\Scripts\python.exe`를 쓴다.

아래 두 명령으로 Catalog의 실행 방식만 바꿔 보자. **프로필**은 여러 서비스의 기본 조합이고, **variant**는 서비스 하나의 실행 방식이다.

```sh
python injector.py plan platform-service --project examples/demo --profile dummy
python injector.py plan platform-service --project examples/demo --profile dummy --variant catalog=real
```

![실행 순서 비교. dummy에서는 Redis 다음에 Catalog가 온다. real로 바꾸면 둘 사이에 PostgreSQL이 추가되고 Catalog 포트가 19081에서 19082로 바뀐다.](docs/images/catalog.svg)

출력의 `order`는 4단계에서 5단계로 늘어난다. 실제로 준비할 때는 [Catalog의 포트](examples/demo/registry/nodes/catalog.json)에 맞춰 [앱의 CATALOG_URL](examples/demo/registry/nodes/platform-service.json)도 바뀐다. 이번 선택은 레지스트리에 저장되지 않는다.

IDE나 컨테이너 없이 실제 앱을 실행해 보려면 [배송 견적 예제](#상자-세-개의-배송비는-얼마일까)로 바로 이동한다.

## 대시보드에서 디버깅하기

### Podman 사용하기

기본 데모에는 JDK 17 이상과 IntelliJ IDEA, Podman이 필요하다. [Podman 준비](docs/local-guide.ko.md#podman-사용하기)를 마치고 머신이 꺼져 있으면 `podman machine start`로 시작한다. 이어서 대시보드를 연다.

```sh
python injector.py serve --project examples/demo --open
```

**1. 실행 순서를 확인한다.** 프로필에서 `real`, 애플리케이션에서 `platform-service`를 고른다. 오른쪽 목록은 준비 전 상태다.

![대시보드에서 real 프로필과 platform-service를 선택하면 Redis, PostgreSQL, Catalog, Vault 대역, IntelliJ 앱이 차례로 표시된다.](docs/images/launch-plan.png)

**2. PostgreSQL이 왜 필요한지 확인한다.** 의존성 그래프에서 `catalog`를 누른다. 화살표는 앱이 사용하는 서비스 쪽을 가리킨다. Redis는 앱과 Catalog가 공유하므로 한 번만 준비한다.

![Catalog를 클릭한 실제 화면. platform-service에서 Catalog로, Catalog에서 Redis와 PostgreSQL로 이어지는 연결이 강조된다.](docs/images/dependency-graph.png)

**3. 중단점을 건다.** **실행 조건 확인 → 실행 환경 준비**를 누른다. IntelliJ에서 `examples/demo/pom.xml`을 열고 `Injector-real-platform-service`를 Debug로 실행한 뒤 [데모 요청](http://127.0.0.1:19080/demo)을 보낸다. 작업을 마치면 IDE에서 앱을 멈추고 대시보드에서 **의존성 종료**를 누른다. 브라우저를 닫아도 서비스는 계속 실행된다.

[실행 전에 자동 준비하기](docs/local-guide.ko.md#intellij-실행디버그-전에-자동-준비) · [CLI로 같은 작업 하기](docs/local-guide.ko.md#클릭으로-실행-환경-준비하기)

## 상자 세 개의 배송비는 얼마일까?

[배송 견적 예제](examples/demo/parcel-quote/README.ko.md)는 **상자가 세 개 이상이면 200센트를 더한다**는 규칙을 다룬다. 기준본은 정확히 세 개일 때 수수료를 빠뜨린다. 수정본은 얼마를 반환할까?

[첫 실행](#첫-실행)에서 Python 환경만 준비한 뒤 저장소 루트에서 실행한다. Git과 JDK 17 이상이 필요하다. `JAVA_HOME`이 비어 있으면 이번 실행에만 PATH의 Java에서 JDK를 찾는다. TCP 19841~19843 포트를 비워 둔다. 처음에는 Gradle과 의존성을 내려받아 시간이 더 걸릴 수 있다.

```sh
python examples/demo/parcel-quote/seed.py --verify
```

매번 새 Git 체크아웃에서 앱을 기동하고 HTTP 요청을 보낸 뒤 세 프로세스를 정리하고 수정 전후를 비교한다. [Windows와 JDK 25에서 측정한 시간](docs/work-items/T-1060.ko.md#검증)은 첫 실행 56초, 재실행 40초였다.

**성공하면** 마지막 JSON에 `httpVerdict: PASS`, `baseCents: 1200`, `totalCents: 1400`, `cleanup: reset`, `verdict: supported`, `currentness: current`가 나온다. [실패 원인과 수동 실행 방법](examples/demo/parcel-quote/README.ko.md)

**수정본에서 실제 호출이 이어지는가?** Injector가 Spring Boot 게이트웨이와 로컬 HTTP 대역 두 개를 띄운다. 토큰 서버 주소는 환경변수, 운송사 주소는 Spring YAML, 지역은 JVM 속성으로 전달한다.

![게이트웨이가 토큰을 받아 운송사에 지역 요금을 요청한다. 1,200센트에 수수료를 더해 1,400센트를 응답한다.](docs/images/quote.svg)

`sandbox verify`는 운송사 호출이 관측됐는지, 게이트웨이가 HTTP 200과 합계 1,400센트, 지역 `test-lab`을 반환했는지 확인한다. 호출 증거가 빠지면 성공 판정을 보류한다.

**그 한 줄이 버그를 고쳤는가?** `verify-change`는 요금 모듈의 같은 JUnit 테스트를 기준본과 수정본에서 두 번씩 실행한다.

![상자가 세 개일 때 기준본의 조건은 3 초과여서 1,200센트로 두 번 실패했다. 수정본은 3 이상으로 수수료 200센트를 더해 두 번 모두 통과했다.](docs/images/threshold.svg)

[실제 실행 기록](docs/work-items/T-1040.ko.md#검증)에서 기준본은 예상한 이유로 두 번 실패했고 수정본은 두 번 통과했다. 이 결과가 뒷받침하는 범위는 **세 개일 때의 수수료 계산**이다. 평소 요금 로직을 편집할 때는 `:pricing:test`부터 돌리면 된다.

## 내 프로젝트에 적용하기

### 실행용 앱 등록 검증

[앱 등록 가이드](docs/local-guide.ko.md#실행용-앱-등록-검증)에 따라 앱 하나와 직접 사용하는 서비스부터 등록한다. `validate`로 참조를 검사하고 `plan`으로 순서를 확인한 다음 `check`로 실행 조건을 점검한다. 에이전트에게는 [등록 초안 작성](docs/local-guide.ko.md#llm으로-모노레포-등록-준비)을 맡길 수 있다.

### 다른 체크아웃의 등록된 앱 실행

[레지스트리 가져오기](docs/local-guide.ko.md#다른-체크아웃의-등록된-앱-실행)로 다른 저장소의 서비스를 연결한다. 소스 경로는 `--project`, 실행 정의는 `--registry`로 구분한다.

| 확인할 내용 | 따라 해 볼 예제와 가이드 |
|---|---|
| Spring이 어느 설정을 읽는가? | [YAML과 JVM 속성 주입](examples/spring-config/README.ko.md) |
| HTTP 요청이 의도한 서비스에 도착했는가? | [호출 하나를 기록하고 비교하기](examples/demo/http-observation/README.ko.md) |
| 주문부터 Kafka 배송 이벤트까지 달라진 점이 있는가? | [JVM 서비스 6개를 쓰는 쇼핑몰](examples/demo/monorepo/README.ko.md) |
| 에이전트가 IDE 없이 실행하고 정리하려면? | [샌드박스 운영](docs/agent-runtime.ko.md) · [Devin과 MCP](docs/devin.ko.md) |
| 코드 변경의 검증 범위와 결과를 어떻게 해석하는가? | [검증 정책](docs/change-verification.ko.md) · [Verifier](verifier/README.ko.md) |

> 샌드박스는 실행과 정리를 관리한다. 빌드와 프로세스는 로컬 계정의 파일·네트워크 권한을 사용하므로 신뢰할 수 있는 체크아웃과 실행 정의를 사용한다.

## 저장소 check와 verify

Injector 자체를 개발할 때는 [작업 인덱스](docs/index.ko.md)부터 읽는다. 빠른 검사는 Python과 Node.js로 실행한다. 실제 서비스까지 포함하는 전체 검증에는 [추가 준비](docs/local-guide.ko.md#저장소-check와-verify)가 필요하다.

```sh
python verifier/verify_environment.py check
python verifier/verify_environment.py sandbox
python verifier/verify_environment.py verify
```

`requirements-mcp.txt`를 설치하고 `sandbox`로 예제 빌드와 독립적으로 실제 Podman, Gradle, MCP를 검사한다. 세 명령 모두 `.local/` 아래에 `report.json`과 단계별 로그를 남긴다. [설계](docs/design.ko.md) · [검증 이력](docs/validation-history.ko.md)
