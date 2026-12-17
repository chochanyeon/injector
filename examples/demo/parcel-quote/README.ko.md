# 배송 견적 도그푸딩 프로젝트

[English](README.md) · **한국어** · [Injector](../../../README.ko.md)

Gradle은 `:gateway`를 `apps/gateway`, `:pricing`을 `libs/pricing`에 매핑한다. Spring Boot 게이트웨이는 관리형 Python 프로세스 하나에서 합성 토큰을 받아 다른 프로세스의 운임을 조회한다. Injector는 토큰 URL을 환경변수로, 운임 URL을 생성한 Spring YAML로, 지역 값을 JVM 속성으로 전달한다. 세 워크로드는 모두 루프백에 바인딩한다.

## 한 번에 실행하기

[Python 환경](../../../README.ko.md#첫-실행)을 활성화하고 Git, JDK 17 이상, 비어 있는 TCP 포트 19841~19843을 준비한다. 아래 명령은 모두 Injector 저장소 루트에서 실행한다. 첫 실행에는 Gradle과 의존성을 내려받는다. [Spring Boot 시스템 요구 사항](https://docs.spring.io/spring-boot/4.0/system-requirements.html)

```sh
python examples/demo/parcel-quote/seed.py --verify
```

매번 `.local/parcel-dogfood/` 아래에 새 체크아웃을 만든다. 진행 상황은 표준 오류에, 성공 결과는 표준 출력에 JSON으로 기록한다. `httpVerdict`가 `PASS`이면 `baseCents`와 `totalCents`에서 관측한 운임 1200과 합계 1400을 확인한다. `cleanup`이 `reset`이면 세 프로세스를 정리한 상태다. 수정 입증에 성공하면 `verdict`는 `supported`, `currentness`는 `current`다. `project`에 소스, `observation`에 HTTP 기록, `evidencePath`에 JUnit 증거가 남는다. **여기까지 성공하면 아래 수동 절차를 반복할 필요가 없다.**

### 막혔을 때

- `--verify`는 `JAVA_HOME`이 비어 있으면 PATH에서 실행한 Java의 홈을 이번 실행에만 사용한다. 잘못된 JDK가 선택되거나 `missing_execution_input`이 나오면 아래처럼 설정한다. Windows 경로는 설치 위치에 맞춘다.
- `port_in_use`라면 충돌한 포트의 소유자를 확인한다. 자동 실행이 강제로 끊겼다면 출력한 본인 세션의 ID로 아래 상태 확인과 정리 절차를 따른다.
- 기동에 실패하면 `python injector.py sandbox logs --session SESSION_ID --node gateway`로 빌드와 기동 로그를 본다. `INCONCLUSIVE`는 수정 입증에 필요한 증거가 부족하다는 뜻이다.

```sh
# macOS
export JAVA_HOME="$(/usr/libexec/java_home -v 17)"
```

```powershell
# Windows PowerShell
$env:JAVA_HOME = 'C:\Program Files\Java\jdk-25.0.3'
```

## 임시 기준본과 수정본 만들기

여기부터는 직접 단계별로 실행하는 방법이다. 먼저 위와 같이 `JAVA_HOME`을 지정한다. 수동 검증 정책의 필수 입력이다. 아래 생성 명령은 한 번만 실행한다. 이미 만든 폴더를 사용한다면 생성을 건너뛴다. 새 폴더 이름을 선택하면 아래 모든 경로에도 반영한다.

```text
python examples/demo/parcel-quote/seed.py --output .local/parcel-demo
```

스크립트는 검토한 등록 초안을 변환하고 작은 Git 체크아웃을 만든다. 기준 커밋은 소포가 정확히 3개일 때 처리비가 빠진다. 작업 트리에는 수정한 식을 적용하며 이를 수정본으로 사용한다. 출력에서 프로젝트 경로, 기준 커밋, Registry, 정책, 시나리오를 확인할 수 있다.

## 수정본 기동과 요청 관측

```text
python injector.py sandbox check --project .local/parcel-demo --registry .local/parcel-demo/registry.json --target gateway --variant gateway=headless --scenario .local/parcel-demo/quote-scenario.json --spring-source apps/gateway/src/main
python injector.py sandbox start --project .local/parcel-demo --registry .local/parcel-demo/registry.json --target gateway --variant gateway=headless --scenario .local/parcel-demo/quote-scenario.json
```

`springValues`에서 토큰 URL, 운임 URL, 지역 설정 키를 확인한다. `check`의 `ready`는 사전 점검 결과다. `start` 응답의 `sessionId`로 아래 `SESSION_ID`를 바꾼다. `status`가 `queued` 또는 `starting`이면 같은 조회를 반복한다. `gateway`가 `:gateway:bootJar`를 빌드하고 `build/distribution`의 산출물을 실행해 `ready`가 되면 요청을 보낸다.

```text
python injector.py sandbox status --session SESSION_ID --wait-ms 10000
```

```text
python injector.py sandbox verify --session SESSION_ID
python injector.py sandbox verifications --session SESSION_ID --run HTTP_RUN_ID --wait-ms 10000
```

`HTTP_RUN_ID`는 `sandbox verify`가 반환한 `runId`다. `queued` 또는 `running`이면 조회만 반복한다. `complete`와 `PASS`를 확인한다. 시나리오는 운송사 호출과 게이트웨이의 HTTP 200, 총액 1,400센트, 지역 값을 확인한다. 별도로 `/quote?zone=regional&packages=0`을 요청하면 HTTP 400이 반환된다. 결과를 확인한 뒤 실패한 경우에도 해당 세션을 정리한다.

```text
python injector.py sandbox reset --session SESSION_ID --confirm
```

## 수정 입증

`BASE_SHA`는 생성 명령의 `base`다. 생성 후 커밋을 추가하지 않았다면 `git -C .local/parcel-demo rev-parse HEAD`로 다시 확인할 수 있다. `CHANGE_RUN_ID`에는 바로 앞 `verify-change run`이 반환한 `runId`를 넣는다.

```text
python injector.py verify-change run --project .local/parcel-demo --policy .local/parcel-demo/change-policy.json --base BASE_SHA --claim-id handling-threshold
python injector.py verify-change gate CHANGE_RUN_ID --project .local/parcel-demo --policy .local/parcel-demo/change-policy.json --base BASE_SHA --claim-id handling-threshold
```

Verifier는 양쪽에서 지정한 JUnit 케이스를 두 번씩 실행한다. 기준본은 총액이 1,200센트여서 1,400센트를 기대하는 단언에 실패한다. 수정본은 1,400센트로 통과한다. 출력의 `evidencePath`에서 XML과 빌드 로그를 확인한다. 요금 계산을 반복 수정할 때는 `:pricing:test`로 확인한다. [도그푸딩 결과](../../../docs/work-items/T-1040.ko.md)
