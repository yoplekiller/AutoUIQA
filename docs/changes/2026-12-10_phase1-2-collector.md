# Phase 1-2 — Playwright 화면 수집기 (2026-12-10)

## 왜
검사(Phase 1-3)가 브라우저 없이 판정할 수 있게, 화면마다 "증빙 원본 + 판정에 필요한 사실"을 한 번에 남긴다.

## 무엇을
- `collect/browser.py`: 화면 × 브라우저 × viewport마다 전체 페이지 스크린샷(sha256 기록, 이후 수정 안 함) + DOM 요소 JSON + 콘솔 error/warning · 페이지 오류 · 네트워크 실패/4xx·5xx 저장. `runs/<run_id>/`(기존 실행 덮어쓰기 거부) + `run.json`.
- `collect/dom_extract.js`: 요소별 태그·role·접근성 이름·텍스트·data-testid·selector·위치/크기·표시 여부·scroll/client 크기(잘림 판정)·스타일 26종·이미지(원본 크기, alt 유무, 로드 여부)·폼(placeholder, disabled; **입력값 자체는 저장 안 함, 길이만**).
- `collect/safety.py`: 허용 도메인 밖 요청은 route에서 차단·"blocked" 기록. 로그의 토큰·이메일·전화번호·쿼리 비밀값 가림. 차단 동작 단어 판정(시나리오용, 아직 클릭 기능 없음).
- 설정 `masks`는 촬영 시 Playwright mask로 가림(마젠타), 가린 selector 기록.
- 시나리오(`screen.scenario`)가 있는 화면은 **SKIPPED** — 다른 상태 화면을 찍어 비교하는 오판 방지. 결과 전체에 `emulated=True`(실기기·실제 Safari 아님).
- CLI `collect`, CI에 chromium 설치 추가.

## 검증
- `python -m pytest -q` 31 passed(브라우저 통합 테스트 포함: 로컬 정적 HTML을 127.0.0.1에서 띄워 Chromium 수집 + Firefox·WebKit 같은 사실 수집 확인).
- 고정 HTML의 일부러 넣은 상태를 수집 결과로 재현: 잘린 텍스트(scrollWidth>clientWidth), 말줄임 의도(text-overflow), 화면 밖 요소·가로 스크롤, 깨진 이미지(natural 0, 404), 늘어난 이미지(100×100→200×50, fill), alt 없음, 숨은 요소, 외부 추적 요청 차단, 콘솔 비밀값 가림.
- CLI로 3엔진 × 2 viewport 6건 OK, 9.8초.
- 테스트 중 버그 2개: "Authorization: Bearer x"에서 Bearer만 가리고 토큰이 남음 → 수정. 고정 HTML에 meta viewport가 없어 모바일 폭이 980 기준으로 잡힘(실제 브라우저 동작) → 고정 HTML에 추가, 이 상황 자체는 Phase 1-3 검사 대상으로.

## 남은 일
- 화면 상태 준비(사용자 시나리오·로그인), 상태 변경 동작 차단을 실제 클릭 경로에 연결.
- Phase 1-3 규칙 검사(텍스트·레이아웃·이미지) → 1-4 증빙 표시 이미지·HTML 리포트.
