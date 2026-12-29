# 로컬 게이트웨이와 세션 검증

[English](README.md) · 한국어 · [Injector](../../README.ko.md)

합성 사용자와 루프백 주소로 실행하는 예제다. 게이트웨이와 플랫폼은 Python 예제 프로세스이며 세션 저장소는 Podman의 실제 Redis다. 로컬 오브젝트 대역은 초기화용 GET 한 개에 응답한다. 인증 대역은 브라우저의 로그인 리다이렉트를 재현한다. 검증 범위는 라우팅과 세션 처리다. 실제 인증 제공자와의 교환, 오브젝트 서명, 운영 계정과 권한 정책은 별도 검증이 필요하다.

## 실행

Injector Python 환경과 Podman을 준비하고 127.0.0.1의 19851~19853 포트를 비워 둔다. 저장소 루트에서 아래 명령을 실행한다. 보고서 경로는 실행마다 새로 지정한다.

```text
python injector.py registry-tools scaffold examples/local-auth/fixtures.json --project examples/local-auth
python injector.py sandbox check --registry examples/local-auth/registry.json --target gateway --profile upstream
python injector.py verify-matrix examples/local-auth/matrix.json --registry examples/local-auth/registry.json --project examples/local-auth --output .local/auth-review-01
```

미리보기로 누락된 파일을 확인한다. 기동 시 없는 파일만 생성한다. manifest는 `.injector-local/redis` 아래에 `session.ips`와 `session.variables.json`을 한 쌍으로 둔다. 예제에서는 루프백 호스트 한 줄과 빈 JSON 객체를 가정했다. 포트는 registry에서 주입한다. 클러스터별로 두 항목을 함께 복사하고 소비 앱의 실제 형식에 맞춰 템플릿을 조정한다. 개인 설정은 버전 관리에서 제외한다.

`report.json`에서 각 케이스의 PASS, 증거 무결성과 정리 성공을 확인한다. 매트릭스는 매번 새 세션을 만들고 테스트 후 해당 세션을 RESET한다. 한 세션에서 직접 진단하려면 다음 명령으로 시작한다. 상태가 ready가 될 때까지 조회한 뒤 승인한 파일을 verify에 전달한다.

```text
python injector.py sandbox start --registry examples/local-auth/registry.json --target gateway --profile upstream --wait-ms 20000
python injector.py sandbox verify --session <session-id> --scenario examples/local-auth/approved/session-kr.json --wait-ms 20000
python injector.py sandbox stop --session <session-id>
```

## 검토 범위

[매트릭스](matrix.json)는 [approved](approved)의 HTTP v3 예제 8개를 실행한다. MCP에서 사용할 때는 검토한 파일마다 `sandbox mcp`에 `--scenario`를 반복 등록하고 `sandbox_verify`에 같은 경로를 넣는다. 폴더명만으로는 승인이 부여되지 않는다. 다른 서비스에 연결할 때는 해당 팀의 계약에 맞춰 다시 검토한다.

| 케이스 | 확인하는 동작 |
| --- | --- |
| hello, hello_ops | 공개 경로, HTTP 200, 실제 응답 경로 |
| protected, oidc | 302 응답에 정확히 하나씩 있는 /login과 /oidc/authorize 목적지, 합성 제공자 응답 |
| routes | 경로 5개, 로그인·세션 필터, 로컬 리전 |
| unknown-market | 잘못된 시장 코드에 400 반환 |
| session-kr, session-tw | 로컬 플랫폼 로그인, 서로 다른 합성 역할, 게이트웨이에서 Redis 세션 재조회 |

local 프로필은 고정 응답을 쓰며 upstream 프로필은 Redis를 사용하는 독립 플랫폼 프로세스를 선택한다. 매트릭스에서는 로그인 케이스에 platform=upstream을 지정한다. 플랫폼이 60초짜리 표식을 만들면 이전 단계의 ID를 다음 요청에 바인딩하여 게이트웨이가 조회한다. 보고서에는 선택한 필드만 남는다. Location이 없거나 여러 개면 검증에 실패한다. Verifier는 리다이렉트를 따라가지 않으며 사전 검토한 로컬 경로와 정확히 일치할 때 그 경로만 증거에 남긴다.

## 실제 registry에 적용

1. 앱이 실제로 읽는 설정 키를 찾는다. 로컬 variant와 endpoint 주입을 사용하고, 의존성별로 대역 또는 실제 로컬 upstream을 선택한다. AUTH_BASE_URL은 앱의 인증 주소 설정에 연결한다. REDIS_HOST와 REDIS_PORT는 registry endpoint에서 주입한다. 템플릿의 목적지는 앱 checkout을 기준으로 검토한다.
2. 앱이 지원하는 Spring 설정, 로컬 오브젝트 주소와 전용 no-op provider를 사용한다. stage, region, 활성 프로필, refresh 여부와 설정 출처를 명시한다. 예제는 환경변수를 읽는다. JVM 앱은 Spring 속성이나 시스템 속성 등 실제 읽는 채널에 연결한다. upstream에도 같은 실행 환경을 지정한다.
3. registry 1.1에서 `localPolicy.envEquals`는 해석된 비밀이 아닌 환경 설정을 정확히 대조한다. `loopbackEndpoints`는 숫자로 쓴 루프백 IP 또는 그 IP를 사용하는 HTTP(S) URL만 허용한다. 키가 없거나 값이 다르면 해당 키만 보고하고 설정 해석을 차단한다. 이 검사는 선언한 환경변수 범위에 적용된다. 다른 출처가 더 높은 우선순위를 가지면 앱에서도 최종값을 확인한다. 로컬 variant에만 정책을 선언한다. 원격 통신 격리는 호스트 설정으로 관리한다.
