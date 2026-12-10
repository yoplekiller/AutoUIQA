# 2026-12-10 Phase 4 — AI 보조 (Mock으로만)

## 왜
"확인 필요"가 많으면 사람이 다 봐야 함. AI 의견을 참고로 붙이면 순서를 정하는 데 도움이 될 수 있음 — 단 AGENTS 2·6(AI는 판정 안 바꿈, 비용 먼저).

## 무엇을
- `autouiqa/ai/review.py`: 확인 필요 결과 중 위치 있는 것을 결함 묶음(fingerprint)마다 하나씩, 결함 주변 잘라낸 증빙 이미지 + 규칙·판정 메시지(마스킹)를 보냄.
  답은 `likely_defect / likely_intended / unsure` + 이유. 약속 밖 형식은 unsure로.
  **상태는 그대로**, 근거에 `AI_SUGGESTED`("AI 참고 의견: …")만 추가. 리포트에 "AI는 판정을 바꾸지 않았습니다" 안내.
- 제공자: `mock`(네트워크 없음, 시험용), `gemini`(REST, 키는 `x-goog-api-key` 헤더로만 — 주소·오류 메시지에 안 남김).
- 설정 `ai`: `provider`, `model`(gemini면 필수), `send_external`(외부면 필수), `api_key_env`(환경변수 **이름**), `max_calls`(기본 20), `est_cost_per_call_krw`(사전 추정, 기본 9원 — DefectLens Gemini Flash 이미지 1회 실측 $0.0063 기준), `price_*_usd_per_mtok`(있으면 실제 토큰으로 비용 계산).
- CLI `ai-review <config> <run> [--dry-run]`: 호출 수·추정 비용·보내는 내용 표시, dry-run이면 호출 안 함. 끝나면 호출 수·토큰·비용을 `checks.json`의 `ai_usage`에.
- 보낸 이미지 임시 파일은 끝나면 지움.

## 검증
`tests/test_ai.py` 7개 — 기본 꺼짐, 계획(묶음·상한·추정 비용), Mock으로 상태 불변·근거 추가·리포트 안내, 가짜 HTTP로 Gemini 요청 모양·키 헤더만·토큰 비용 계산, 오류에 키 안 섞임, 키 환경변수 없음, 응답 파싱.

## 하지 않은 것
- **Gemini 실제 호출 0회.** 비용 승인 전(AGENTS 6). AI 의견이 맞는지(사람 판정과 일치율)도 측정 전.
- 실제 호출 시 예상: 자체 앱 1회 실행의 확인 필요 묶음 수 × 약 9원(추정치, 모델·이미지 크기에 따라 다름).

> 후속(같은 날): 사용자 승인 후 실제 호출 8회 — docs/changes/2026-12-10_ai-first-real-run.md
