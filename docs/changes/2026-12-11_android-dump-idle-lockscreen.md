# 2026-12-11 Android 수집: 움직이는 화면 dump 실패 · 잠금화면 수집 막기

## 왜
실기기(SM-A325N) 컬리 앱 재수집 중 도구 버그 2개.
1. 자동재생 배너가 도는 화면(컬리 '리빙' 카테고리)에서 `uiautomator dump`가 `ERROR: could not get idle state.`를
   **stderr**로 내고 종료코드 0, 파일은 안 만듦 → 도구가 빈 내용을 읽어 `UI 계층 XML 읽기 실패: syntax error`라는
   원인과 무관한 메시지로 중단.
2. 수집 중 폰 화면이 꺼져 잠금(충전 완료) 화면(`com.android.systemui`)이 찍혔는데 status **OK**로 저장됨 → 앱 화면이
   아닌 것을 검사하게 됨.

## 무엇을
- `dump_hierarchy()`: dump 출력(stdout+stderr)에 `dumped to`가 있을 때만 파일을 읽음. 실패면 최대 3번 다시,
  끝내 `idle` 실패면 "화면이 계속 움직여 … 사람이 일시정지하거나 멈춘 화면에서 다시(도구는 누르지 않음)"로 중단.
- `_adb(..., with_stderr=True)`: dump 호출에만 stderr 포함.
- `foreign_window_reason()`: `com.android.systemui`(잠금화면·알림창)은 항상 BLOCKED, 설정에 `android_package`가
  있으면 다른 앱 화면도 BLOCKED. 설정 필드 `android_package` 추가(선택).

## 검증
- 실패 테스트 먼저 2개(`test_dump_idle_error_is_retried_then_reported_clearly`,
  `test_lock_screen_or_other_app_is_blocked_not_checked`) → 수정 후 통과. `python -m pytest -q` 186 passed.
- 실기기: 잠금화면 상태로 다시 수집 → `[BLOCKED] 잠금화면·알림창 등 시스템 화면(com.android.systemui)이 찍힘`.
- 움직이는 화면에서 새 메시지가 나오는지는 실기기로 아직 확인 안 함(폰 화면이 꺼진 뒤라). 단위 테스트로만 확인.

## 남은 일
- 컬리 **홈**(추천 탭) 실기기 수집: 폰 화면 켜기 → 홈 탭으로 이동 → 배너가 자동재생이면 일시정지 → 재수집.
- 홈도 배너 자동재생이면 dump가 계속 실패할 수 있음. 그 경우 대안(접근성 서비스 기반 수집 등)은 별도 검토.
