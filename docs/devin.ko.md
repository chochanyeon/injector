# Devin에서 Injector 사용하기

**[English](devin.md)** · 한국어

## Devin Cloud

Devin 환경에 Injector와 앱을 함께 체크아웃한다. Injector, registry, 앱은 그 세션에서 접근할 수 있는 경로로 지정한다. 해당 머신에서 앱 빌드 도구와 Linux Podman 백엔드를 준비하고, registry의 환경변수 참조는 Devin 세션에 공급한다. 세션 ID와 로컬 증거는 실행을 시작한 머신에 속한다. 다른 VM으로 인계할 때는 팀의 증거 저장 경로에 보고서와 필요한 로그를 남기고 새 VM에서 샌드박스를 시작한다. [Devin 환경 설정](https://docs.devin.ai/onboard-devin/environment)

환경에 Python과 Podman이 준비되면 세션 터미널에서 실행한다.

```bash
export INJECTOR_ROOT="/path/to/injector"
python3 "$INJECTOR_ROOT/scripts/devin_setup.py"
python3 "$INJECTOR_ROOT/scripts/devin_setup.py" --check
```

설치 명령은 Injector 체크아웃의 가상 환경에 Python 의존성을 설치한다. 검사 명령은 Python 실행 파일, 진입점, Compose provider 버전 또는 차단 이유를 JSON 한 개로 출력한다. 반환된 경로를 [운영 가이드](agent-runtime.ko.md) 명령에 사용한다. 앱을 시작하고 상태를 확인한 뒤 실패한 노드의 로그를 읽는다. 검토된 시나리오나 스위트가 있으면 Verifier로 확인한다. 인계할 때 세션 ID, 검증 판정, 보고서 경로, 정리 결과를 남긴다.

새 Cloud 세션에서 스킬을 쓰려면 **Customize → Plugins → Add plugin → From repository**를 연다. 저장소는 `chochanyeon/injector`, 하위 폴더는 `plugins/injector-sandbox`로 지정한다. 다음 세션에서 `/injector-sandbox:operate-injector-sandbox`를 호출하고 Injector 체크아웃, registry, 앱, 프로필을 전달한다. [Devin 플러그인 설치](https://docs.devin.ai/product-guides/plugins#from-a-repository-a-zip-or-the-editor)

CLI는 Devin VM 안에서 직접 실행된다. Devin Cloud에 MCP 도구를 연결할 때는 Python 3.11 이상에서 `devin_setup.py --mcp`로 선택 의존성을 설치한다. 앱을 시작할 계정과 환경이 적용된 세션 셸에서 `sandbox broker start`를 실행한다. **Customize → MCPs**에서 **STDIO**를 추가한다. 명령은 VM의 가상 환경 Python으로 지정하고, 인자는 VM의 `injector.py` 경로 뒤에 `sandbox mcp --registry <file> --project <checkout>`를 붙인다. Devin 세션에서 `sandbox_capabilities` 호출로 연결을 확인한다. [Devin Cloud 사용자 정의 MCP](https://docs.devin.ai/work-with-devin/mcp#setting-up-a-custom-mcp-server)

## 로컬 Devin CLI

Devin이 로컬에서 실행되면 로컬 Injector 체크아웃과 registry를 지정한다. [Injector Sandbox 플러그인](../plugins/injector-sandbox/plugin.json)은 Agent Plugins 형식이다. Devin CLI에서 저장소의 플러그인 폴더를 지정해 설치할 수 있다. [Devin CLI 플러그인 형식과 설치 명령](https://docs.devin.ai/cli/extensibility/plugins/overview)

```bash
devin plugins install chochanyeon/injector#plugins/injector-sandbox
```

기본 설치 범위는 Devin 개인 계정이다. 현재 머신에만 설치하려면 `--local`을 추가한다. [Devin 플러그인 설치 범위](https://docs.devin.ai/product-guides/plugins#from-the-cli)

Devin을 실행하는 환경에 `INJECTOR_ROOT`와 `INJECTOR_REGISTRY`를 절대 경로로 지정한다. 다른 워크트리를 쓰려면 `INJECTOR_PROJECT`를 지정한다. 플러그인은 `PATH`에 있는 `python`으로 런처를 실행한다. 런처는 기본적으로 Injector의 가상 환경 Python을 사용한다. `INJECTOR_PYTHON`, `INJECTOR_SCENARIO`, `INJECTOR_BASELINE`도 선택해 지정할 수 있다. 그 가상 환경에 MCP 의존성을 설치하고 Devin 세션을 열기 전에 브로커를 시작한다. 이후 `/injector-sandbox:operate-injector-sandbox`를 호출한다.

MCP를 직접 등록하려면 서버를 적용할 프로젝트에서 아래 명령을 실행한다. `$INJECTOR_PYTHON`에는 설정 스크립트가 반환한 Python 경로를 넣는다.

```bash
"$INJECTOR_PYTHON" "$INJECTOR_ROOT/injector.py" sandbox broker start
devin mcp add -s local injector-sandbox -- "$INJECTOR_PYTHON" "$INJECTOR_ROOT/injector.py" sandbox mcp --registry "$INJECTOR_REGISTRY"
```

워크트리를 따로 지정하려면 `--project`를 추가한다. MCP에서 검증을 사용하려면 검토된 `--scenario`와 필요한 경우 `--baseline`을 지정한다. 앱이 참조할 환경변수를 바꾼 뒤에는 해당 셸에서 `sandbox broker stop`을 실행한 다음 `sandbox broker start`를 실행한다. [Devin CLI MCP 설정](https://docs.devin.ai/cli/extensibility/mcp/configuration)
