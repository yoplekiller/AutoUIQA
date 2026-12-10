# AutoUI QA 설계안 v0 (2026-12-10, 사용자 승인)

AutoTC 세션에서 작성·승인된 설계. 원래 요구사항 전문은 사용자가 새 세션에 붙여 넣는다. **구현된 것 없음** — Phase 1-1부터 시작.

## 위치와 차별점
- DefectLens(`Desktop\DefectLens`)와 겹침 주의: DefectLens = 사람이 찍은 캡처 편집 + AI 이미지 비교. **AutoUI = 자동 화면 수집 + DOM·CSS 값 규칙 기반 대량 검증.** AI는 보조, 기본 꺼짐, AI 결과는 항상 REVIEW_REQUIRED.
- DefectBridge는 로컬·GitHub 모두 없음 → 인터페이스만 정의.
- Python CLI. 설치돼 있음: Python 3.13.3, Playwright(Python) 1.58, Pillow, NumPy, Pydantic 2.9, PyYAML, Jinja2. 없음: OpenCV(필요해질 때만), scikit-image.

## 기술 제약
- Windows Playwright WebKit ≠ Safari, 모바일 에뮬레이션 ≠ 실기기 → 리포트에 "에뮬레이션" 표기.
- 폰트 렌더링이 OS마다 다름 → 기준 화면은 OS+브라우저+viewport별 저장.
- Figma: REST는 개인 토큰·플랜별 한도(착수 전 확인), MCP는 Claude 세션 안에서만 → 독립 CLI는 "디자인 스냅샷 JSON"만 읽음. 오토 레이아웃 ≠ CSS.
- 기획서 문구는 화면·상태 지정 없이는 판정 불가(안 보이는 게 결함인지 상태 미진입인지 모름).
- 데모 앱 3개의 Figma 시안이 실제 앱과 많이 다름 → Phase 2 벤치마크용 시안 별도 정리 필요.

## 아키텍처
```
config.yaml ─┐
기획서 ──────┤→ [입력 어댑터] → Expectation ┐
Figma ───────┤   spec/figma/baseline/image   ├→ [매퍼(신뢰도)] → [검사 플러그인] → [판정] → [중복 제거] → [증빙] → [리포트 HTML/JSON]
URL·시나리오 ┘→ [수집기 Playwright] → Capture ┘
```
- 검사마다 필요한 입력 선언, 없으면 NOT_APPLICABLE(추측 FAIL 금지).
- Figma는 스냅샷 JSON으로 고정(REST/MCP/PNG 어떤 경로든) → 재현성, 실행마다 API 호출 안 함.

## 디렉터리
```
AutoUIQA/
  autouiqa/  cli.py config.py models.py
    collect/ (browser.py scenario.py safety.py dom_extract.js)
    sources/ (spec_md.py figma_rest.py design_snapshot.py baseline.py)
    mapping/matcher.py  checks/ (text.py layout.py image.py …)
    judge.py dedupe.py evidence/annotate.py report/(html.py templates/) ai/(Phase 4)
  projects/<name>/ config.yaml dictionary.yaml masks.yaml
  bench/fixtures/  tests/  runs/<run_id>/ (gitignore)
  docs/changes/  .env.example  README.md
```

## 데이터 모델 (Pydantic)
- ProjectConfig: base_url, allowed_domains, screens[], browsers, viewports, tolerances, masks, dictionary, safety, ai{enabled, provider, model, pricing}
- Screen: id, name, url, scenario?, state, auth_state, viewport, figma{file_key,node_id,version}, spec_refs[], test_data
- Capture: screen_id, browser, viewport, platform, screenshot, elements[](role,name,text,testid,bbox,계산 스타일 일부,visible,overflow), console_errors, network_errors, dom_hash
- Expectation: source(SPECIFICATION/DESIGN/BASELINE), locator, expected, quote, origin
- Mapping: element_ref↔expectation, method(testid/name/text/position), confidence
- CheckResult: check_id, rule, status(PASS/FAIL/REVIEW_REQUIRED/NOT_APPLICABLE/SKIPPED/BLOCKED/SOURCE_CONFLICT), severity, confidence, expected, actual, bbox, evidence[], fingerprint
- Evidence: type(SPECIFICATION/DESIGN/BASELINE/RULE/AI_SUGGESTED), ref, quote
- Defect(FAIL 묶음+재현 절차+이미지), Run(run_id, 설정 해시, 입력 버전, 시간, api_usage)

## Phase 1 검사 규칙
| 검사 | 규칙 | 판정 |
|---|---|---|
| 기획서 문구 | 화면에 지정된 따옴표 문구만, 공백·NFC 정규화 후 DOM 텍스트 대조 | 일치 PASS / 근접 문구 존재 FAIL(가장 가까운 실제 문구 증빙) / 없음 REVIEW |
| 텍스트 잘림 | scrollWidth>clientWidth & overflow hidden, ellipsis 아님 | FAIL / 의도된 ellipsis PASS |
| 화면 이탈·가로 스크롤 | bbox가 viewport 밖, documentElement.scrollWidth>innerWidth | FAIL |
| 깨진 문자 | U+FFFD, 인코딩 깨짐 패턴 / 이중 공백 | FAIL / REVIEW |
| 이미지 로딩 | naturalWidth==0 또는 4xx/5xx | FAIL |
| 이미지 왜곡 | 원본 비율 vs 표시 비율 차이>허용치 & object-fit: fill | FAIL / cover·contain PASS |
| alt | alt 속성 없음 FAIL / 빈 alt REVIEW(장식 가능) |

## 매핑 (Phase 2)
data-testid ↔ Figma 레이어 이름 규칙(예: `#submit-btn`) 높음 → 접근 가능한 이름/텍스트 일치 중간 → 역할+유사 텍스트+위치 낮음. 기준 미만 = REVIEW(결함 판정 안 함).

## 수집·안전
초기는 URL 목록 + 사용자 Playwright 시나리오만(로그인 세션 재사용). 링크 자동 탐색은 Phase 3 이후. 결제·주문·삭제·로그아웃 단어 클릭 기본 차단, 허용 도메인 밖 요청 차단, 로그 비밀번호·토큰·이메일 마스킹.

## 오탐 방지
NOT_APPLICABLE 우선, 화면 상태·데이터 불일치 BLOCKED, 동적 영역 마스킹·항목별 허용 오차, 예외 사전, SOURCE_CONFLICT, 브라우저·viewport 간 중복 묶기, 불안정 검사 재확인, **정상 화면 벤치마크에서 FAIL 나는 규칙은 기본 끔.**

## Phase 1 계획
| 단계 | 산출물 | 테스트 |
|---|---|---|
| 1-1 | 설정 모델, CLI 뼈대, .env.example | 설정 검증 단위 테스트 |
| 1-2 | 수집기: 스크린샷 + DOM 요소 JSON + console/network 오류 | 로컬 정적 HTML 통합 테스트 |
| 1-3 | 검사 6종 | DOM JSON Mock 테스트(브라우저 없이) |
| 1-4 | 판정·중복 제거·증빙(원본 불변, 별도 표시 이미지) | 원본 해시 불변 |
| 1-5 | HTML+JSON 리포트 | 스냅샷 테스트 |
| 1-6 | 벤치마크: 정상·결함 HTML 픽스처 + 데모 앱 1개 | 정밀도·재현율 첫 측정 |

## 비용
Phase 1~3 0원(LLM 없음, Figma REST 무료 범위, axe-core 무료). Phase 4 추정: Gemini Flash 이미지 1회 약 9원(DefectLens 실측 $0.0063) — REVIEW만 AI면 화면 100×2 viewport에 실행당 약 200원, 전부면 약 1,800원(2027 2배). 실측 전.

## 벤치마크
직접 만든 앱(오늘뭐입지·얼마까지·먹은만큼) 로컬 실행 + **AutoUI 스크립트가 런타임에 DOM·CSS를 바꿔 결함 주입**(앱 레포 수정 금지). 결함 없는 같은 화면으로 오탐 측정. 지표: 유형별 정밀도·재현율·F1, 정상 화면 오탐, 소요 시간. 공수 절감률은 실측 전 기록 금지. 주입 결함은 실제보다 쉬움 → 실제 앱 캡처로 별도 측정.

## 연동 (파일로만)
- AutoTC: 결과 JSON `requirements[]`(requirement_id, original_text) 읽기 → 검증 결과에 REQ ID
- DefectLens: 원본 PNG + DefectLens `annotations.json`·`meta.json` 형식으로 내보내기
- DefectBridge: 기기 캡처 폴더(PNG+meta.json) 가져오기 — 인터페이스만
- Jira: 티켓 초안 Markdown/CSV, 등록 안 함

## 규칙
실측 안 한 수치·미구현 기능을 완료로 쓰지 않음, 유료 API·외부 서비스는 비용·필요성 설명 후 승인, 비밀값 커밋 금지, 다른 프로젝트 레포 수정 전 그 프로젝트 규칙 확인.
