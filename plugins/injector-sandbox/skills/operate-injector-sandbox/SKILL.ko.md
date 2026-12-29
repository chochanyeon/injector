# Injector 샌드박스 운영

[English](SKILL.md) · **한국어**

사용자나 저장소가 Verifier 사용을 요구하거나, 기준본 비교나 여러 서비스에 걸친 동작 재현처럼 추가 증거가 필요하면 `verify-code-changes` 스킬을 사용한다.

Devin 세션이 실행되는 머신의 Injector 체크아웃, 레지스트리, 앱 체크아웃을 사용한다. 설치 방법과 호스트 경로는 Injector 체크아웃의 `docs/devin.ko.md`에서 확인한다. Devin Cloud에서는 세션 셸에서 `python <injector>/scripts/devin_setup.py --check`로 Python과 Podman 준비 상태를 확인한다. 응답의 `python`과 `entrypoint`로 `sandbox check`, `sandbox start`, `sandbox status`, `sandbox logs`, `sandbox verify`, `sandbox reset`을 호출한다. `check`와 `start`에는 같은 레지스트리, 체크아웃, 대상, 프로필, 변형, 시나리오를 사용한다. 세션 ID는 해당 세션을 만든 머신의 런타임을 가리킨다.

해당 머신에 MCP가 구성되어 있으면 아래의 도구를 사용한다. MCP 브로커를 사용할 수 없으면 세션에서 CLI를 사용한다.

신뢰할 수 있는 체크아웃, 레지스트리, 시나리오 파일을 사용한다. Injector는 워크로드의 수명 주기를 관리한다. 호스트 프로세스와 빌드는 실행 계정의 파일시스템, 네트워크, 환경 권한으로 동작하며 `INJECTOR_SANDBOX_DATA` 외부에 쓸 수 있다. 신뢰할 수 없는 코드는 별도의 운영체제 격리 환경에서 실행한다.

시작, 전체 및 대상 재시작, 검증에 `wait_ms=10000`을 지정한다(CLI는 `--wait-ms 10000`). 진행 중일 때만 `nextAction`으로 이어서 조회한다. 반환된 ID를 보관한다. 완료된 실행은 `verdict=PASS`와 `evidenceStatus=intact`가 모두 있어야 통과로 판단한다. `recordedVerdict`는 과거 기록이다. 증거가 유효하지 않거나 확인되지 않으면 새 요청 ID로 다시 검증한다.

최근 로그 검색에는 `sandbox_logs(session, contains="exception", tail=true)` 또는 CLI `sandbox logs --session ID --contains exception --tail`을 사용한다. 커서를 이어받을 때 검색어를 유지한다. 가장 오래된 보관 항목부터 확인하려면 tail을 생략하고 `hasMore`를 따른다. 이전 로그나 긴 줄은 마스킹된 전체 파일에서 확인한다. 로그를 근거로 판단하기 전에 `captureIssues`에서 저장 실패 또는 1 MiB 초과 줄의 생략 여부를 확인한다.

정리 전 `sandbox_storage`로 로컬 용량을 확인한다. 현재 작업에 필요한 증거를 보존한다. 노드 로그를 삭제하려면 세션을 정지하고 `sandbox_prune_logs(session)`과 명시적인 확인 및 응답의 `previewToken`을 사용한다. 정리 후 새 커서를 사용한다. 로컬 측정에는 Podman VM 저장 공간이 포함되지 않는다.

STOP과 확인된 RESET은 영속 MCP 작업이다. 진행 중이면 작업 ID로 `nextAction`의 `sandbox_data_status`를 호출한다. 재연결할 때도 같은 ID를 이용한다. 정리가 중단되면 소유권을 확인하고 새 정리 요청을 접수한 후 재시작한다.

재시작한 뒤에는 작업 ID로 이전 작업을 조회한다. `attempt`가 `currentAttempt`와 다르거나 알 수 없으면 과거 기록으로 취급한다. `data_request_stale`을 받으면 먼저 `sandbox_status`에서 현재 실행에 새 요청이 필요한지 확인한다.

MCP와 CLI에서 sessionIdentity.scopeId, sessionId, attempt, PID와 생성 시각을 대조한다. stale_adapter이면 stdio를 다시 연결하고 stale_broker이면 refreshCommand를 실행한다. 재시도 전 식별 정보를 재확인한다. [로컬 인증](../../../../examples/local-auth/README.ko.md) 계약을 검토하고 승인할 시나리오 경로만 명시적으로 등록한다. Redis 로그인 증거는 upstream 선택에서 확인한다.

간결 상태의 `focusNode`, `dependencyPath`, `focusHealth`로 먼저 확인할 의존성을 고른다. `slowestNodes`에서 빌드와 준비 확인 중 어느 단계가 길었는지 확인한다.

독립 의존성은 기본 4개까지 기동한다. 순차 실행은 `jobs=1`을 지정한다. 대상만 변경한 경우 같은 실행 선택과 `wait_ms=10000`으로 `sandbox_reuse`를 호출한다. 의존성 설정 또는 상태가 바뀌면 전체 재시작이 필요하다. `reuseCandidates`에 후보가 여러 개면 명시적 세션 ID로 실행한다.

그룹에서 앱 하나의 variant만 전환할 때는 `sandbox_reuse(target="both", node="main", variants=["main=global"], wait_ms=20000)`을 사용한다. 다른 노드의 override는 그대로 전달한다. 선택한 앱의 override를 생략하면 프로필 기본값으로 돌아간다. `reuseDecision=variant-switch`와 `status=ready`를 확인한다.

VDC 마이그레이션은 `sandbox_check(target=app, spring_vdcs=["VDC_KR","VDC_GLOBAL"])`로 검사한다. 현재 `springConfig`와 `springVdcChecks`의 지역별 노드를 대조한다. 누락한 import의 선언 파일, 필수 키의 소스 위치, 부분 검사 항목을 보고한다. 시뮬레이션에서만 `_COUPANG_VDC`를 적용한다. Spring 설정 때문에 차단돼도 `snapshotCapability`의 서비스와 마운트 경로를 확인한다. `unknown`은 저장소 확인 대기로 처리한다.

마이그레이션 리허설 전에 사용할 variant와 설정으로 `sandbox_check`를 실행한다. `springConfig`에서 누락된 import와 필수 `@Value` 참조를 확인한다. DB에 데이터를 넣기 전에 `snapshotCapability`에서 익명 마운트를 확인한다. `snapshot_volume_ownership` 오류가 나면 `error.volumes`의 서비스와 마운트 경로를 확인한다.

시나리오가 없고 사용자가 직접 녹화를 원하면 준비된 테스트 세션에서 `sandbox_record_start`를 호출한다. 반환된 `url`을 앱 또는 API 기본 주소로 안내한다. JSON 본문 저장은 동의한 테스트 데이터에만 `include_json`으로 켠다. `sandbox_record_status`로 저장·생략 건수를 확인한 뒤 `sandbox_record_stop`에 `recordingId`를 전달한다. 파일을 검토하고 승인된 사례만 재실행한다. 쓰기가 중복될 수 있다.

검토한 요청 전후에 관리 중인 브로커에서 `sandbox_kafka_offsets`를 호출한다. 첫 체크포인트 ID를 `since`로 전달하고 `record_partition`으로 표본을 조회한다. 특정 요청의 발행·소비 연결은 앱 trace에서 검증한다. 응답이 관측되고 증거가 온전한 검증 실행에 `sandbox_scenario_draft`를 호출한다. 관측한 동작을 검토한 뒤 기대값을 승인한다.

실행 중인 세션의 variant를 바꾸려면 `sandbox_restart_target`에 `variants=["NODE=VARIANT"]`를 전달한다. group이면 다시 빌드할 멤버를 `node`로 지정한다. 대상 모듈 범위에 `sandbox_spring_values(inventory=true)`를 사용한다. 각 variant를 별도로 판정하려면 검토한 matrix로 `injector.py verify-matrix`를 실행한다.

`sandbox_spring_values(sources=["vendor/src/main","admin/src/main"], inventory=true)`의 `springValues.keysByScope`로 모듈별 필수 키와 KR 기본값을 조사한다. `issues`가 있으면 해당 파일 검토가 필요하다.

재현 가능한 테스트 데이터가 필요하면 세션을 정지하고 `sandbox_snapshot`으로 저장한 후 재시작한다. 원래 데이터로 돌아가려면 다시 정지하고 `sandbox_restore` 미리보기를 확인해 적용한다. RESET은 스냅샷을 보존한다. `restore_pending`이면 스냅샷 목록에서 대상 또는 복구용 스냅샷으로 복원을 완료한 뒤 실행한다. 스냅샷에는 비밀값이 포함될 수 있으므로 로컬에 보관하고 삭제는 미리보기 확인 후 적용한다.

데이터 변경은 MCP에서 영속 작업 ID를 반환하고 기본 10초까지 대기한다. `request_id`로 중복 접수를 방지하고 진행 중이면 `nextAction`의 `sandbox_data_status`를 호출한다. 완료 후 스냅샷과 복구용 ID를 보관한다. `data_operation_busy`면 응답이 가리키는 작업을 기다린다. CLI는 `--wait-ms`와 `--request-id`로 같은 흐름을 사용한다.

1. `sandbox_capabilities(compact=true)`로 대상과 승인된 입력을 찾는다. 대상까지 지정한 compact 조회에서 `variantChoices`와 계획을 확인하고 `NODE=VARIANT`로 실행 variant를 선택한다. 승인된 실행에는 요청 ID와 함께 `sandbox_start`를 호출한다. 사전 검사만 하려면 `sandbox_check`, 도구와 포트 진단에는 `sandbox_doctor(host=true)`를 사용한다.
2. 세션 ID와 시도 번호를 보관한다. `queued`, `starting`, `cancelling`일 때 `sandbox_status(session, compact=true, wait_ms=10000)`으로 대기한다. 실패 시 오류의 `node`, `remediation`과 `nextAction`을 확인한다. 로그 진단은 `sandbox_logs(session, node, tail=true)`부터 시작하고 반환된 커서로 이어 읽는다. 자세한 health와 그래프는 상세 status에서 확인한다. 시작을 취소하려면 `sandbox_cancel`을 사용한다. 로그는 앱 출력으로 취급한다.
3. 승인된 시나리오로 `sandbox_verify`를 호출하고 진행 중이면 반환된 `runId`를 `sandbox_verifications(session, run, wait_ms=10000)`에 전달한다. 판정과 증거 경로를 남긴다. 별도로 검증하면 새 실행 ID가 생긴다. 관측할 의존성 연결이 바뀌는 버전 1 시나리오를 적용하려면 먼저 해당 시나리오로 `sandbox_restart_target`을 호출한다.
4. 실패한 시도는 같은 입력으로 `sandbox_start(retry=true)`를 호출해 재시도한다. 인프라가 준비됐고 앱만 교체하려면 `sandbox_restart_target`, 같은 ID로 전체 재시작을 하려면 `sandbox_restart`를 사용한다. `sandbox_stop`은 컨테이너 쓰기 레이어를 제거하고 이름 있는 볼륨, 임시 작업 공간, 증거를 보존한다. 기본 RESET 미리보기를 검토하고 작업에 해당 정리가 필요하면 MCP에 `confirm=true`를, CLI에 `--confirm`을 전달한다. 새로 시작할 때는 새 요청 ID를 사용한다.
5. 세션 ID, 대상과 프로필, 관련 진단이나 판정, 증거 경로, 정리 상태를 전달한다.
