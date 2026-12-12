# Android 수집: 팝업 자동 닫기·배너 멈춤·Appium 계층 (2026-12-12)

## 왜
- 컬리 앱은 켤 때마다 광고 팝업이 떠서 매번 사람이 '닫기'를 눌러야 했다(사용자 요청: 자동으로 처리).
- 팝업을 닫아도 홈은 자동재생 배너 때문에 `uiautomator dump`가 "could not get idle state"로 실패. **배너를 멈춰도 계속 실패**(홈의 다른 요소가 계속 그려지는 것으로 보임, 원인 미확인) → uiautomator로는 컬리 홈을 못 받음.

## 무엇을
| 설정(기본 꺼짐) | 동작 |
|---|---|
| `android_dismiss_labels: ["닫기"]` | 맨 위 창이 팝업(화면 일부)이고 검사할 앱(`android_package`)일 때, 이 글자와 **정확히 같은** 버튼만 누름. 최대 3번 |
| `android_pause_labels: ["일시정지"]` | 화면에 이 글자가 보이면 한 번 누름(누른 뒤 '재생'으로 바뀜). 글자가 누를 수 없는 아이콘에 있고 부모가 누르는 영역이면 그 위치를 누름 |
| `android_appium_url` | Appium(UiAutomator2) 세션으로 idle을 기다리지 않고 계층을 받아 uiautomator 형식으로 변환. noReset·autoLaunch 끔. 서버는 사람이 켬 |

안전: 부분 일치 안 함(같은 팝업의 '지금 가입하고 즉시 쿠폰 받기'·'오늘 하루 보지 않기'는 안 누름), 다른 앱·시스템 대화상자는 안 누름, `safety.blocked_action_words`(결제·삭제 등) 포함 글자는 목록에 있어도 안 누름, AI가 고르지 않음. 누른 기록은 Capture `steps`에 남음. AGENTS.md 4번에 예외로 명시.

## 검증
- 테스트 6개 추가(수정 전 실패 확인: 팝업 3, Appium·멈춤 3), `python -m pytest -q` 전체 통과.
- 실기기 SM-A325N(Android 13), 컬리 앱 재시작 → 팝업 '닫기'(873,1692) → 배너 '일시정지'(716,1089) → 수집 OK, 요소 122개 → check: PASS 31 · NOT_APPLICABLE 6 · REVIEW_REQUIRED 1('컬리멤버스'가 화면에 없음 — 첫 화면 아래 문구로 보임, 미확인). 결과는 projects/kurly(로컬, git 무시).

## 남은 일
- ~~'컬리멤버스' 확인~~ 12-12 확인: 스크롤 아래가 아니라 앱 바로가기에서 빠짐(Appium으로 가로 끝까지) → 로컬 기획서 v3로 갱신, 재검사 확인 필요 0. 스크롤·다른 탭 화면은 아직 수집 안 함.
- 앱 실행에 `adb shell monkey -p <앱> 1`을 쓰면 실행 후 랜덤 터치 1번이 들어감(12-12 기획전 페이지가 열림) → `am start -n`을 쓸 것.
- uiautomator가 컬리 홈에서 idle을 못 받는 원인은 미확인(Appium으로 우회).
