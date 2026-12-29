# Devin에서 Injector 사용하기

**[English](devin.md)** · 한국어

플러그인에는 사용자 요청, 저장소 규칙 또는 추가 증거가 필요한 변경에 사용할 [코드 변경 검증 절차](change-verification.ko.md)도 있다. 검토된 정책을 준비하고 독립 Verifier MCP를 등록하거나 기존 sandbox MCP에 연결한다.

## Devin Cloud

Devin 환경에 Injector와 앱을 함께 체크아웃한다. Injector, registry, 앱은 그 세션에서 접근할 수 있는 경로로 지정한다. 해당 머신에서 앱 빌드 도구와 Linux Podman 백엔드를 준비하고, registry의 환경변수 참조는 Devin 세션에 공급한다. 세션 ID와 로컬 증거는 실행을 시작한 머신에 속한다. 다른 VM으로 인계할 때는 팀의 증거 저장 경로에 보고서와 필요한 로그를 남기고 새 VM에서 샌드박스를 시작한다. [Devin 환경 설정](https://docs.devin.ai/onboard-devin/environment)

환경에 Python과 Podman이 준비되면 세션 터미널에서 실행한다.

```bash
export INJECTOR_ROOT="/path/to/injector"
python3 "$INJECTOR_ROOT/scripts/devin_setup.py"
python3 "$INJECTOR_ROOT/scripts/devin_setup.py" --check
```

설치 검사에 `--java-min`, 반복 가능한 `--port`와 `--fixture`, 또는 `--registry`와 `--target`을 추가해 호스트와 실행 대상 진단을 포함할 수 있다. 호스트만 검사하려면 `sandbox doctor --host`를 직접 실행한다. 샌드박스를 띄우지 않고 검증 환경을 확인하려면 [검증 정책 설치 검사](change-verification.ko.md)에 `--change-only --check --project PROJECT --change-policy POLICY`를 사용한다.

설치 명령은 Injector 체크아웃의 가상 환경에 Python 의존성을 설치한다. 검사 명령은 Python 실행 파일, 진입점, Compose provider 버전 또는 차단 이유를 JSON 한 개로 출력한다. 반환된 경로를 [운영 가이드](agent-runtime.ko.md) 명령에 사용한다. 앱을 시작하고 상태를 확인한 뒤 실패한 노드의 로그를 읽는다. 검토된 시나리오나 스위트가 있으면 Verifier로 확인한다. 인계할 때 세션 ID, 검증 판정, 보고서 경로, 정리 결과를 남긴다.

새 Cloud 세션에서 스킬을 쓰려면 **Customize → Plugins → Add plugin → From repository**를 연다. 저장소는 `chochanyeon/injector`, 하위 폴더는 `plugins/injector-sandbox`로 지정한다. 다음 세션에서 `/injector-sandbox:operate-injector-sandbox`를 호출하고 Injector 체크아웃, registry, 앱, 프로필을 전달한다. [Devin 플러그인 설치](https://docs.devin.ai/product-guides/plugins#from-a-repository-a-zip-or-the-editor)

CLI는 Devin VM 안에서 직접 실행된다. Cloud에 MCP 도구를 연결하려면 아래 명령을 VM에서 실행해 STDIO 설정을 생성한다. **Customize → MCPs**에서 **STDIO**를 추가하고 출력의 `command`와 `args`를 입력한다. Devin 세션에서 `sandbox_capabilities` 호출로 연결을 확인한다. [Devin Cloud 사용자 정의 MCP](https://docs.devin.ai/work-with-devin/mcp#setting-up-a-custom-mcp-server)

## 로컬 Devin CLI

Devin이 로컬에서 실행되면 로컬 Injector 체크아웃과 registry를 지정한다. [Injector Sandbox 플러그인](../plugins/injector-sandbox/plugin.json)은 Agent Plugins 형식이다. Devin CLI에서 저장소의 플러그인 폴더를 지정해 설치할 수 있다. [Devin CLI 플러그인 형식과 설치 명령](https://docs.devin.ai/cli/extensibility/plugins/overview)

```bash
devin plugins install chochanyeon/injector#plugins/injector-sandbox
```

기본 설치 범위는 Devin 개인 계정이다. 현재 머신에만 설치하려면 `--local`을 추가한다. [Devin 플러그인 설치 범위](https://docs.devin.ai/product-guides/plugins#from-the-cli)

플러그인은 `/injector-sandbox:operate-injector-sandbox`를 설치한다. MCP 항목은 해당 머신의 체크아웃과 승인 경로로 한 번 생성한다. 출력은 가상 환경 Python의 절대 경로를 사용하므로 macOS에서 `PATH`에 `python3`만 있어도 사용할 수 있다. Windows에서는 환경 설정에 사용한 Python 또는 `.venv/Scripts/python.exe`로 같은 생성기를 실행한다.

`INJECTOR_ROOT`, `INJECTOR_REGISTRY`, `INJECTOR_PROJECT`에 Injector 체크아웃, 검토한 registry, 기본 앱 체크아웃을 지정한다.

```bash
python3 "$INJECTOR_ROOT/scripts/devin_setup.py" --mcp
python3 "$INJECTOR_ROOT/scripts/devin_setup.py" --mcp-config --registry "$INJECTOR_REGISTRY" --project "$INJECTOR_PROJECT"
```

여러 워크트리에서 사용하려면 생성된 `mcpServers` 항목을 macOS의 `~/.config/devin/mcp_config.json` 또는 Windows의 `%APPDATA%\devin\mcp_config.json`에 합친다. 다른 플랫폼과 설정 범위는 [Devin CLI MCP 설정](https://docs.devin.ai/cli/extensibility/mcp/configuration)을 참고한다.

`--project-root <directory>`를 한 번 이상 추가해 다른 체크아웃을 승인할 수 있다. check, start, list, doctor의 `project` 인자로 선택한다. 기본 체크아웃은 항상 포함된다. 검증에 사용할 `--scenario <file>`, `--baseline <file>`도 승인한다. 기본값을 선택하려면 승인 경로를 `--default-scenario` 또는 `--default-baseline`으로 추가한다. 첫 실행 요청에서 MCP 프로세스의 환경으로 브로커를 시작한다. `sandbox_doctor`에서 브로커 연결과 시작 정보를 확인한다. 환경변수 변경을 반영하려면 해당 셸에서 `sandbox broker refresh`를 실행한다. Windows에서 `broker_external_required`가 나오면 그 셸에서 `sandbox broker start`를 실행한 뒤 MCP 도구를 사용한다.

`sandbox broker status`와 `sandbox_doctor`는 시작 당시의 Git 리비전과 실행 소스의 SHA-256을 현재 checkout과 비교한다. `runtime.sourceDigest`는 기동 시점, `checkoutSourceDigest`는 조회 시점의 값이다. `sourceChanged: true`이면 커밋 전 수정도 감지한 것이다. `stale: true`일 때 의도한 환경의 셸에서 `refreshCommand`를 실행한 뒤 다시 조회한다. `null`은 비교할 정보가 부족하다는 의미다. 이전 버전의 브로커는 리비전만 비교한다.

CLI와 MCP의 status에서 `sessionIdentity.scopeId`, sessionId, attempt, 노드 PID와 createdAt을 비교한다. MCP 응답의 `controlPlane.warnings`를 확인한다. `stale_adapter`면 MCP를 다시 연결하고 `stale_broker`면 브로커를 갱신한다. 세션 목록과 상태는 현재 checkout에서 읽는다. 세션이나 프로세스 식별이 달라졌으면 변경 명령 재시도 전에 상태와 소유권을 다시 확인한다.

Windows의 Verifier MCP는 브로커가 실행 중이면 그 환경에서 계획, 실행 상태, 승인 여부를 확인한다. 계획 진단이나 실패 체크아웃 보존을 사용하기 전에 이전 브로커를 갱신한다. 실제로 검증하려는 환경이 설정된 셸에서 브로커를 시작한다.

`sandbox_capabilities` 또는 `sandbox_doctor`에서 `changeVerification.configured: false`가 나오면 [검증 정책](change-verification.ko.md)을 초안으로 만들고 검토한다. 기존 플래그에 `--change-policy POLICY`를 더해 MCP 항목을 다시 생성한다. 샌드박스 기본 프로젝트가 서비스 디렉터리라면 `--change-only --mcp-config --project GIT_ROOT --change-policy POLICY`로 별도 Verifier 항목을 생성한다. Devin이 실행되는 머신에서 생성한 항목을 설정에 합치고 다시 연결한 뒤, 실행 전에 `change_doctor`로 정책을 확인한다.
