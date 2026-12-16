# 배송 견적 도그푸딩 프로젝트

[English](README.md) · **한국어** · [Injector](../../../README.ko.md)

Gradle은 `:gateway`를 `apps/gateway`, `:pricing`을 `libs/pricing`에 매핑한다. Spring Boot 게이트웨이는 관리형 Python 프로세스 하나에서 합성 토큰을 받아 다른 프로세스의 운임을 조회한다. Injector는 토큰 URL을 환경변수로, 운임 URL을 생성한 Spring YAML로, 지역 값을 JVM 속성으로 전달한다. 세 워크로드는 모두 루프백에 바인딩한다.

Injector Python 환경, Git, JDK를 사용한다. `JAVA_HOME`을 지정하면 Verifier 정책의 실행 입력으로 기록된다. 첫 실행에는 Gradle Wrapper가 배포판과 의존성을 내려받는다. [Spring Boot 시스템 요구 사항](https://docs.spring.io/spring-boot/4.0/system-requirements.html)

## 임시 기준본과 수정본 만들기

Injector 체크아웃에서 실행할 때마다 새 디렉터리를 지정한다.

```text
python examples/demo/parcel-quote/seed.py --output .local/parcel-demo
```

스크립트는 검토한 등록 초안을 변환하고 작은 Git 체크아웃을 만든다. 기준 커밋은 소포가 정확히 3개일 때 처리비가 빠진다. 작업 트리에는 수정한 식을 적용하며 이를 수정본으로 사용한다. 출력에서 프로젝트 경로, 기준 커밋, Registry, 정책, 시나리오를 확인할 수 있다.

## 수정본 기동과 요청 관측

```text
python injector.py sandbox check --project .local/parcel-demo --registry .local/parcel-demo/registry.json --target gateway --variant gateway=headless --scenario .local/parcel-demo/quote-scenario.json --spring-source apps/gateway/src/main
python injector.py sandbox start --project .local/parcel-demo --registry .local/parcel-demo/registry.json --target gateway --variant gateway=headless --scenario .local/parcel-demo/quote-scenario.json
```

`springValues`에서 토큰 URL, 운임 URL, 지역 설정 키를 확인한다. 세 노드는 TCP 19841~19843을 사용한다. 시작 응답에서 세션 ID를 받은 뒤 `sandbox status --wait-ms 10000`으로 `ready`를 확인한다. `gateway` 노드는 `:gateway:bootJar`를 빌드하고 사용자 지정 경로 `build/distribution`의 산출물을 실행한다.

```text
python injector.py sandbox verify --session SESSION_ID
python injector.py sandbox verifications --session SESSION_ID --run RUN_ID --wait-ms 10000
python injector.py sandbox reset --session SESSION_ID --confirm
```

`RUN_ID`는 `sandbox verify` 응답에서 받는다. 시나리오는 게이트웨이의 HTTP 200, 총액 1,400센트, 주입된 지역 값을 확인한다. 관측 결과에는 운임 1,200센트가 남는다. `/quote?zone=regional&packages=0` 요청은 HTTP 400을 반환한다. 검증 후 RESET으로 세 포트를 해제한다.

## 수정 입증

시드 명령 출력의 `base` SHA를 사용한다.

```text
python injector.py verify-change run --project .local/parcel-demo --policy .local/parcel-demo/change-policy.json --base BASE_SHA --claim-id handling-threshold
python injector.py verify-change gate RUN_ID --project .local/parcel-demo --policy .local/parcel-demo/change-policy.json --base BASE_SHA --claim-id handling-threshold
```

Verifier는 양쪽에서 지정한 JUnit 케이스를 두 번씩 실행한다. 기준본은 총액이 1,200센트여서 1,400센트를 기대하는 단언에 실패한다. 수정본은 1,400센트로 통과한다. 출력의 `evidencePath`에서 XML과 빌드 로그를 확인한다. 요금 계산을 반복 수정할 때는 `:pricing:test`로 확인한다. [도그푸딩 결과](../../../docs/work-items/T-1040.ko.md)
