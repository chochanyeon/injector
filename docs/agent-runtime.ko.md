# 에이전트용 환경 실행·진단 가이드

**[English](agent-runtime.md)** · 한국어

## 실행 범위 확인

Injector 체크아웃, Python 실행 파일, 앱 체크아웃, 검토한 registry, 대상 앱과 프로필을 기록한다. 비교할 때는 기준·후보 체크아웃과 검토한 스위트 또는 시나리오도 기록한다. 각 입력은 경로를 명시하고 시도마다 새 증거 저장 위치를 사용한다. 검토된 registry가 없다면 [등록 가이드](../skills/injector-register-monorepo/SKILL.ko.md)부터 사용한다.

선택한 registry와 워크로드를 실행한다. 다른 작업이 시작한 세션은 보존한다. 현재 `prepare`는 같은 registry·체크아웃의 기존 세션을 교체할 수 있으므로 전용 체크아웃이나 이 작업에 배정된 세션을 사용한다. 설정값은 registry에 등록된 참조를 사용하고, 필요한 값이 없으면 변수 이름을 기록한다.

## 현재 CLI 사용

Injector 가상 환경의 Python으로 예제를 실행한다. 꺾쇠 안의 항목을 실제 값으로 바꾼다. 체크아웃마다 자체 `registry.json`을 사용한다면 모든 명령에서 `--registry`를 생략한다. 앞 단계가 성공하면 다음 줄을 실행한다.

```text
python <injector>/injector.py validate --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py plan <app> --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py check <app> --registry <registry> --project <checkout> --profile <profile>
python <injector>/injector.py prepare <app> --registry <registry> --project <checkout> --profile <profile>
```

`plan`에서 선택된 variant, 실행 방식, 의존성 순서를 확인한다. `check`는 등록한 실행 조건을 검사한다. `prepare`는 stdout에 JSON 진행 이벤트를 출력하고 마지막에 들여쓴 JSON 결과를 출력한다. stderr와 종료 코드는 별도로 기록한다. 진행 이벤트에서 마지막으로 영향을 받은 노드를 찾아 해당 노드와 의존성을 확인한다. `debug-ready`는 IntelliJ 준비가 끝났다는 뜻이다. 앱을 IDE 없이 시작하려면 process 또는 Compose variant를 사용한다.

### 실패 노드 진단

- **로컬 프로세스** — 준비 전에 프로세스가 종료되면 오류에 나온 진단 파일 경로를 확인한다. 실행기는 종료 후 마지막 64 KiB를 저장한다. 실행 중인 로컬 프로세스의 로그 조회는 서비스 설계에 포함되어 있다.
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

## 세션 서비스 사용 흐름

`sandbox` CLI와 MCP는 [서비스 설계](work-items/T-600.ko.md)에 정의되어 있다. 호출 전에 지원하는 기능을 조회한다. start에서 받은 세션 ID를 status, logs, verify와 정리에 계속 사용한다. 실시간 로그는 실패한 노드부터 읽고 반환된 커서로 필요한 범위까지 이어 읽는다. HTTP 기록을 위해 주소 주입이 달라지는 시나리오는 시작할 때 지정한다. 인프라를 초기화할 때는 RESET 대상을 확인하고, 정리 결과를 확인한 뒤 다시 시작한다. 인계할 때 이전 세션 ID, 진단 코드, 증거 위치를 함께 남긴다.

모든 실행에서 체크아웃, registry, 대상 앱, 프로필, 수행한 명령과 결과, 영향을 받은 노드나 케이스, 증거 경로를 인계한다. 검증한 내용과 정리 결과, 남은 문제도 기록한다. 새 에이전트는 저장소와 그 기록을 바탕으로 작업을 이어갈 수 있다.
