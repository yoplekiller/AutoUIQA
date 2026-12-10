# 화면 상태 준비 단계(steps) (2026-12-10)

## 왜
첫 화면만 수집할 수 있어 기획서 문구(오류 메시지, 2명 이상일 때 버튼 등)가 대부분 "확인 필요"로 남았다. 사람이 적은 단계로 상태를 만든 뒤 수집해야 기획서 대조가 의미 있다.

## 무엇을
- 설정 `screens[].steps` (선언형): goto, click, fill, press, select, check, uncheck, wait_for, wait(≤10초), local_storage, reload. 대상은 selector / text(정확히) / testid / role(+name) 중 하나, **정확히 1개**여야 실행.
- Python 시나리오 파일은 미지원 유지(SKIPPED) — 임의 코드는 아래 안전 규칙을 강제할 수 없어서.
- 안전:
  - click 전 대상 글자·aria-label·value·title에 차단 단어(결제·삭제·로그아웃 등)가 있으면 누르지 않고 화면을 BLOCKED. 예외는 `read_only: false` + 그 단계 `allow_state_change: true`일 때만(설정 검증에서 강제).
  - `read_only`(기본)이면 허용 도메인 안이라도 GET/HEAD/OPTIONS 외 요청은 abort하고 기록.
  - goto는 허용 도메인 안만(설정 검증 + 실행 시 재확인). fill 값은 기록하지 않고 길이만, 비밀값은 `value_env`(환경변수 이름).
  - 단계 실패(대상 없음·여러 개·시간 초과)면 그 화면은 FAILED → 판정하지 않음(다른 상태 화면을 검사하는 오판 방지). 실행 기록(`steps`)은 capture JSON에 남김.
- `screens[].spec_quotes`: 연결된 절의 따옴표 문구 중 이 상태에서 보여야 하는 것만 고름. 기획서에 없는 문구를 적으면 NOT_APPLICABLE로 알림(기획서 밖 기대값을 만들지 않음).

## 검증
- `python -m pytest -q` 73 passed — 상태 만들기(입력·클릭·역할/이름 지정·대기), localStorage+reload, "결제하기" 클릭 거부, 대상 2개·없음 실패, 읽기 전용 POST 차단, 환경변수 없음 BLOCKED·값 미기록, 설정 검증 10종.
- 실제 앱(먹은만큼 빌드본, 앱 레포 수정 없음) × AutoTC 데모 기획서 MGMK-01, Chromium 390:
  - 단계로 5개 상태 수집(처음, 빈 이름 추가, 중복 이름 추가, 2명 등록, 메뉴 화면) 8.5초.
  - 기획서 오류 문구 "이름을 입력해주세요."·"이미 등록된 이름이에요."가 각 오류 상태에서 PASS (전에는 첫 화면만이라 확인 불가).
  - spec_quotes 없이: REVIEW 8건(한 절에 여러 상태 문구가 섞여서) → spec_quotes 지정 후: 기획서 문구 REVIEW 1건 = "2명 등록 후 '다음' 버튼"(앱은 '메뉴 입력 시작') — 기획서와 앱이 실제로 다른 곳. 나머지 REVIEW 5건은 토스 앱 밖 실행의 SafeAreaInsets console.error.
  - FAIL 0. 화면 5개·1개 기획서라 오탐률로 말할 규모는 아님.

## 남은 일
- 로그인 세션 저장(storage_state 만들기) 명령, 링크 자동 탐색(Phase 3 이후, 설계대로).
- 이 '다음' vs '메뉴 입력 시작' 같은 기획서-앱 차이를 사람이 확정하면 FAIL/기획서 수정으로 넘기는 흐름(Phase 5 연동).
