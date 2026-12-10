# Phase 2 — Figma 디자인 비교 (2026-12-10)

## 왜
기획서 문구 외에 디자인(Figma) 대비 글꼴·색·크기·문구 차이를 근거와 함께 찾기 위해. 설계: 검사기는 Figma를 직접 부르지 않고 고정된 "디자인 스냅샷 JSON"만 읽는다(재현성, 실행마다 API 호출 없음).

## 무엇을
- `sources/design_snapshot.py`: Figma REST `GET /v1/files/:key/nodes` 응답 → 스냅샷(프레임 기준 좌표, 글자·글꼴 크기/굵기/이름·글자색/채우기·이미지 채우기·모서리, 숨김 레이어 제외, 파일 버전 기록). 네트워크 코드 없음.
- `sources/figma_rest.py` + CLI `figma-snapshot <config> --out`: 토큰은 환경변수 `FIGMA_TOKEN`에서만, GET만, 화면 설정의 `figma.version`이 있으면 그 버전 고정. **아직 실제 호출 안 함**(토큰 없음, 외부 서비스라 승인 후).
- `checks/design.py`:
  - 매핑: 레이어 이름 `#값`/`testid=값` ↔ data-testid·id = high, TEXT 레이어와 같은 글자 요소가 하나 = medium, 여럿(위치 최근접)·유사 글자(0.8+) = low. **low로는 FAIL 안 냄**(REVIEW). 이름 규칙 없는 도형은 매핑 안 함(장식일 수 있음).
  - 디자인 프레임 폭 = viewport 폭일 때만 비교(390 시안을 1280 화면에 대지 않음), 아니면 NOT_APPLICABLE.
  - DESIGN-TEXT(매핑된 요소 글자 차이 FAIL, 디자인 문구가 화면에 없음 REVIEW), DESIGN-FONT(크기 허용치·굵기 100 단위 FAIL, 글꼴 이름 REVIEW — 대체 글꼴 가능), DESIGN-COLOR(ΔE76 > 허용치), DESIGN-SIZE(testid 매핑 비글자 레이어 너비·높이), DESIGN-POSITION(오토 레이아웃≠CSS라 REVIEW만).
  - **SOURCE_CONFLICT**: 디자인 글자 ≠ 화면 글자인데 화면 글자가 기획서 따옴표 문구와 같으면 — 기획서·디자인 중 무엇이 맞는지 사람이 정할 항목.
  - 근거: Evidence(DESIGN) `figma 파일키@버전 #노드 경로/레이어명` + 디자인 원문.
- 리포트: SOURCE_CONFLICT를 별도 카드(보라)·필터·묶음 수로 표시(처음엔 FAIL·REVIEW만 묶어서 충돌이 리포트에서 빠지던 것 수정).
- CLI: YAML 문법 오류를 예외 대신 메시지로.

## 검증
- `python -m pytest -q` 88 passed — REST→스냅샷 변환(상대 좌표·숨김 제외·색), 매핑 신뢰도, 일치 화면 PASS 5종, 글꼴 크기·굵기·글자색·버튼 배경·너비 FAIL, testid 미매핑 문구는 REVIEW, SOURCE_CONFLICT, low 매핑 FAIL 금지, 위치 REVIEW, 폭 불일치 N/A, 색 파싱, REST 토큰·URL·GET·토큰 미저장(가짜 opener), 실제 Chromium 계산 스타일(h1 32px·rgb)과 비교.
- 실제 Figma 파일과의 비교는 **아직 안 함**. 데모 앱 시안이 실제 앱과 많이 달라(기존 기록) 벤치마크로 쓰려면 시안 정리가 먼저 필요.

## 남은 일
- 실제 Figma 연결: (A) FIGMA_TOKEN 발급 후 `figma-snapshot`, 또는 (B) Claude 세션의 Figma MCP로 스냅샷 생성 — 둘 다 외부 서비스, 사용자 결정.
- 매핑 품질 측정(실제 시안 기준), 레이어 이름 규칙(#testid) 안내.
