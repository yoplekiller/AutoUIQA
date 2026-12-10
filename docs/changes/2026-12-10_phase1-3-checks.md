# Phase 1-3 — 규칙 검사 (2026-12-10)

## 왜
수집 JSON만으로(브라우저 없이) 텍스트·레이아웃·이미지 결함을 근거와 함께 판정. 설계 원칙: 확실할 때만 FAIL, 의도일 수 있으면 REVIEW_REQUIRED, 재료 없으면 NOT_APPLICABLE.

## 무엇을
| check_id | FAIL | REVIEW_REQUIRED / 기타 |
|---|---|---|
| SPEC-TEXT | 기획서 해당 절의 따옴표 문구와 유사도 80% 이상인 다른 문구만 있음(가장 가까운 실제 문구 증빙) | 없음(다른 상태 문구일 수 있음), 숨김 요소에만 있음 / 절 없음·문구 없음 NOT_APPLICABLE |
| TEXT-TRUNCATION | 가로 잘림(scrollWidth>clientWidth+허용치, overflow hidden, ellipsis 아님) | 세로 잘림(여러 줄 말줄임 의도 구분 불가) / ellipsis는 PASS |
| LAYOUT-HSCROLL / LAYOUT-OFFSCREEN | 가로 스크롤, 가로 스크롤을 만든 화면 밖 요소 | 가로 스크롤 없이 화면 밖(캐러셀·숨김 메뉴 가능) |
| LAYOUT-MOBILE-VIEWPORT | 모바일인데 레이아웃 폭≠기기 폭(meta viewport 누락 의심) | 데스크톱 NOT_APPLICABLE |
| TEXT-BROKEN-CHAR / TEXT-DOUBLE-SPACE | U+FFFD, UTF-8 깨짐 패턴 2회 이상(예외 사전 제외) | 화면에 보이는 연속 공백 |
| IMAGE-LOAD / IMAGE-RATIO / IMAGE-ALT | 404·원본 크기 0, fill 왜곡>허용치, alt 속성 없음 | 미로드(지연 로딩), 빈 alt / 허용 도메인 밖 이미지 BLOCKED, SVG는 비율 판정 제외 |
| RUNTIME-ERROR | 처리 안 된 JS 오류, 5xx | console.error, 4xx(이미지 제외), 요청 실패 |

- 결과마다 RULE 근거(+기획서 근거는 파일#절·줄·원문), fingerprint로 브라우저·viewport 간 같은 결함 묶음(화면 폭에 따라 바뀌는 기대값은 묶음 키에서 제외).
- 수집 안 된 화면(SKIPPED·BLOCKED·FAILED)은 판정하지 않음. 마스크 영역 안 요소 제외. `checks.disabled`로 그룹·id 단위 끄기.
- 수집기 보강: 연속 공백 표시 여부, 자식 요소까지 포함한 글자(full_text — 문구가 `<b>` 등으로 쪼개진 경우), 마스크 영역 좌표.
- CLI `check <config> <run>`, `run <config>`(수집+검사) → `checks.json`, 종료 코드 FAIL 있으면 1.

## 검증
- `python -m pytest -q` 57 passed(Mock Capture 검사 테스트 26개 포함).
- 결함을 넣은 고정 HTML(Chromium·WebKit × 390·1280): 넣은 7종 전부 FAIL, 묶음 9건(각 4곳).
- **정상 화면 오탐 측정(작음)**: 자체 앱 3개(먹은만큼·오늘뭐입지·얼마까지) 빌드본 첫 화면 × Chromium·WebKit × 320·390·1280 = 18건 → **FAIL 0**, REVIEW는 토스 앱 밖 실행으로 나는 SafeAreaInsets console.error뿐. 첫 화면만이라 규칙을 끌 근거도, "오탐 없음"이라 할 근거도 아직 부족.
- 기획서 대조 실화면 1건: AutoTC 데모 기획서 MGMK-01 "2. 화면 흐름" ↔ 먹은만큼 첫 화면 — 3개 PASS, "다음"·"참여자 관리"는 REVIEW(실제 버튼은 "메뉴 입력 시작", 관리 모드는 다른 상태). 기획서와 앱이 다른 것이 맞으나 상태 확인 전이라 FAIL로 올리지 않은 것이 설계대로.
- 실행 중 고친 것 4개: ① 화면 폭별 기대값이 묶음 키에 들어가 같은 결함이 viewport마다 따로 묶임 ② 브라우저가 찍는 "Failed to load resource" 콘솔이 네트워크 오류와 중복 ③ WebKit이 SVG 원본 크기를 표시 크기로 보고해 왜곡 판정 불가 → SVG 제외 ④ 변수 자리만 있는 따옴표(`"{이름}"`)가 아무 글자와 일치 → 대조에서 뺌. 그리고 자식 요소로 쪼개진 문구가 근접 FAIL로 오탐될 수 있어 full_text 수집, 띄어쓰기만 다른 문구를 일치로 보던 완화 제거.

## 남은 일
- 1-4 증빙 표시 이미지(원본 불변, 별도 파일에 박스) + HTML 리포트(묶음 단위, 재현 정보).
- 상태가 있는 화면(시나리오·로그인)이 없어 기획서 문구 대부분이 REVIEW로 남음 → 시나리오 지원 필요.
- 오탐 측정을 첫 화면 외 화면으로 넓히기(시나리오 지원 후).
