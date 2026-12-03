# Gradle 업그레이드 리뷰

**[English](SKILL.md)** · 한국어

업스트림 변경과 저장소 위치를 연결해 우선순위대로 검토 항목을 제공한다. 대상 체크아웃과 승인된 산출물을 읽는다. Git 읽기, 텍스트 검색, 보조 명령을 사용한다. Gradle·레시피·서비스·테스트 실행과 패키지 변경은 별도 작업으로 다룬다.

1. **버전 관리 빌드와 소비 모듈을 찾는다.** 좌표 또는 플러그인 ID, 기준·목표 버전, 빌드 루트와 소비 프로젝트를 확인한다. `settings.gradle(.kts)`에서 사용자 지정 프로젝트 경로와 복합 빌드를 확인하고, 소유 빌드별로 `gradle` 보조 명령을 사용한다. 별칭·번들·convention 빌드·플러그인 관리·BOM·제약·선택 규칙을 추적한다. Wrapper, Gradle 실행 JVM, 프로젝트 Java 툴체인을 각각 확인한다. [Gradle 근거 가이드](references/evidence.ko.md#gradle-버전-근거-추적)
2. **프로젝트와 configuration별로 버전 근거를 남긴다.** 요청 버전과 rich version 제약을 그대로 기록한다. 잠금 기록과 기존 보고서의 실제 선택 버전을 구분한다. 확인할 수 있는 리비전·프로젝트 경로·configuration·선택 이유를 함께 적는다. 플러그인과 애너테이션 프로세서는 해당 빌드타임 클래스패스를 확인한다. 자료가 부족하면 어느 프로젝트와 configuration의 산출물이 필요한지 적는다.
3. **업그레이드 구간의 공식 근거를 확인한다.** 업데이트 PR에서 공식 릴리스·마이그레이션·호환 자료를 찾는다. 관련 릴리스·패치와 계열이 겹치는 경우 게시일도 확인한다. BOM의 관리 변경은 조사 대상 프로젝트가 사용하는 의존성을 우선한다. 사내 출처와 사내 좌표는 로컬에서만 사용한다.
4. **변경 사항을 코드에 연결한다.** 바뀐 API·설정·기본값과 Gradle·플러그인 호환성, 빌드타임·런타임 계약을 확인한다. [도구 근거 가이드](references/evidence.ko.md#기존-도구-결과-활용)에 따라 기존 보고서와 레시피 정의를 활용한다. 각 문자열 위치의 주변 문맥과 소비 프로젝트를 확인한다. 확인된 사용, 가능한 영향, 근거 있는 제외를 구분한다.
5. **보고서를 작성한다.** 검토 항목마다 우선순위, 관련 프로젝트와 configuration, 소스 위치, 공식 또는 도구 근거, 다음 확인 사항을 적는다. [보고서 형식](references/evidence.ko.md#보고서-형식)에 맞춰 저장된 JSON을 확인한다. 자료 공백은 런타임 판정 없이 남긴다.

보조 명령은 Git과 Python을 사용한다. 카탈로그는 Python 3.11 이상의 `tomllib`로 읽는다. 사용자 지정 카탈로그나 이름이 바뀐 카탈로그는 `--catalog tools=gradle/tools.toml`로 지정한다. 플러그인은 `--coordinate` 대신 `--plugin-id`를 사용한다. `--scope`를 반복해 소비 프로젝트와 convention 로직을 지정한다. Git이 없으면 파일을 직접 확인한 뒤 `check`로 보고서를 검사한다.

```text
python scripts/review_evidence.py gradle --root /path/to/repo --build . --scope app --scope build-logic --coordinate com.fasterxml.jackson.core:jackson-databind
python scripts/review_evidence.py check --root /path/to/repo /path/to/review.json
```
