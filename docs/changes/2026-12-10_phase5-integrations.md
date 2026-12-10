# Phase 5 연동 — AutoTC 요구사항 추적, DefectLens 형식, Jira 초안 (2026-12-10)

## 왜
검증 결과가 AutoUI QA 리포트 안에만 있으면 QA 흐름(요구사항 → TC → 결함 → 티켓)에 이어지지 않는다. 설계대로 파일로만 연동(다른 레포 수정·외부 호출 없음).

## 무엇을
- **AutoTC** (`sources/autotc.py`, 설정 `sources.autotc_results`): AutoTC 결과 JSON의 `requirements[]`·`test_cases[].requirement_refs`만 읽음. 기획서 문구 검사(SPEC-TEXT, 근거 충돌)의 기대 문구가 요구사항 원문에 **따옴표로 인용**돼 있으면 `requirement_ids`(기획서ID/REQ-n)·`tc_ids`를 결과·결함에 붙임. NFKC·공백 정규화, 자리표시자("찜 {n}")는 고정 부분이 따옴표 안에 순서대로 있으면 연결. checks.json에 `traceability`(요구사항별 연결 문구·판정 수), 리포트에 "AutoTC 요구사항 추적" 표. 연결 안 된 요구사항은 "화면 문구로 검증 안 함" — 판정으로 세지 않음.
- **DefectLens** (`export/defectlens.py`): 결함 발생마다 DefectLens 보관 폴더와 같은 구성 — `original.png`(원본 바이트 그대로, 수집 때 해시와 다르면 내보내지 않음), `edited.png`(박스), `annotations.json`(DefectLens `Annotation` 모양: 원본 픽셀 좌표·kind rect·color·strokeWidth·fontSize·text·source), `meta.json`(DefectLens 필드 + `autouiqa` 출처: run·판정·브라우저·에뮬레이션·요구사항). 기존 폴더 덮어쓰기 안 함. 기기 정보는 모름(null) — 추측 안 함.
- **Jira** (`export/jira.py`): 결함 묶음 1건 = 초안 1건, Markdown + CSV(Summary·Issue Type·Priority·Labels·Description, UTF-8 BOM). 제목은 판정 메시지 첫 부분만(120자), 본문에 전체 메시지·규칙·기대/실제·재현 정보·발생 환경(에뮬레이션 명시)·근거·요구사항/TC·증빙 이미지 경로. 우선순위는 심각도에서 기계적으로(사람이 조정). Jira 호출 없음, 같은 이름 파일 있으면 중단.
- CLI `export <run_dir> [--defectlens DIR] [--jira DIR] [--include-review]` — 기본은 결함·근거 충돌만.

## 검증
- `python -m pytest -q` 전체 통과 — 연동 단위 11개(연결 규칙·잘못된 파일·추적표·DefectLens 형식/원본 보존/원본 바뀌면 건너뜀·Jira MD/CSV/덮어쓰기 거부/제목 길이).
- 실제 데이터: 먹은만큼 5상태 수집 + AutoTC 실제 결과(`tc_SPEC-MGMK-01_20261210_155538.json`, 요구사항 23·TC 21, **읽기만**).
  - 처음 규칙(원문에 문구가 있으면 연결)으로는 "참여자 이름"이 평범한 문장("참여자 이름 입력 시 앞뒤 공백 제거", 확인 요청 항목 등)까지 5개 요구사항에 연결됨 → **따옴표 인용만 연결로 수정(실패 테스트 먼저)**.
  - 수정 후: 화면 문구 6개 → 요구사항 8개 연결, 원문과 대조해 모두 맞음(예: "다음" → REQ-4·17·18 모두 "다음" 버튼 인용). 나머지 15개 요구사항은 "화면 문구로 검증 안 함"(계산·저장 동작 등 화면 문구로 볼 수 없는 것).
  - 내보내기: 결함 19건(대부분 axe 명도 대비) → DefectLens 형식 폴더 19개, Jira 초안 19건. edited.png 박스 위치 눈으로 확인(대비 부족 "추가" 버튼).

## 한계·남은 일
- DefectLens에는 보관 폴더를 여는 기능이 없음 — 형식만 맞춤. `source: "rule"`은 DefectLens `Annotation.source` 타입(manual/ai/diff)에 없는 값 → 열기 기능을 만들 때 DefectLens 쪽에 추가 필요(DefectLens 레포는 이번에 수정 안 함).
- 같은 버튼이 여러 상태에 있으면 Jira 초안도 화면마다 따로(결함 묶음 기준이 화면 단위) — 많아지면 사람이 합침.
- DefectBridge(기기 캡처 가져오기)는 설계상 인터페이스만 — 이번 범위 아님.
