# Phase 1-1 — 설정 모델·CLI 뼈대 (2026-12-10)

## 왜
설계안(docs/DESIGN.md) 승인 후 첫 단계. 이후 수집기·검사가 모두 이 설정을 읽으므로, 잘못된 설정(오타, 허용 도메인 밖 URL, 비밀값 직접 기입)을 실행 전에 막는 것부터.

## 무엇을
- `autouiqa/config.py`: Pydantic 설정 모델 — 화면·viewport(기본 9종)·브라우저(chromium/firefox/webkit)·허용 오차·마스크·예외 사전·인증(환경변수 이름/storage_state 경로만)·안전(허용 도메인, 차단 동작 단어, 읽기 전용, 최대 페이지·깊이)·AI(기본 꺼짐, 켜려면 provider+send_external)·입력 소스. 모르는 키 거부, 상대 경로는 설정 파일 기준으로 풂.
- `autouiqa/cli.py`: `init`(예시 설정, 덮어쓰기 안 함), `validate`(오류를 위치별로 출력, 종료 코드 0/1/2).
- `pyproject.toml`, `requirements.txt`, `.gitignore`, `.env.example`, `AGENTS.md`, `CLAUDE.md`, `README.md`, CI 워크플로(pytest).

## 검증
- `python -m pytest -q` 16 passed. `python -m autouiqa init projects/sample` → `validate` 통과 확인.
- GitHub 원격 저장소는 아직 없음 → CI는 미실행.

## 남은 일
- Phase 1-2 수집기(Playwright: 스크린샷 + DOM 요소 JSON + console/network 오류), 로컬 정적 HTML 통합 테스트.
