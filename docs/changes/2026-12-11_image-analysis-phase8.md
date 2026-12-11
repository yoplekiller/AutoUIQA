# 2026-12-11 Defect Image Analysis Phase 8 — 회귀·CI 확인과 문서화

## 왜
요구서 15~16절의 요구: 기존 테스트를 유지하고, CI는 외부 비용 없이 돌리고, README·설계·벤치마크 결과·변경 기록·결과 모음·샘플을 남긴다.

## 무엇을
- `README.md`: '오류 이미지 분석' 절을 추가했다(사용법, 판정 원칙, 벤치마크 요약, 링크). 머리말에도 추가 사실을 적었다.
- `docs/RESULTS.md`: 한눈에 보기 표에 이미지 분석 행과 이미지 AI 행을 넣었다. 비용·테스트 수를 갱신하고 '아직 없는 것'을 추가했다.
- `docs/architecture/defect-image-analysis.md`: 진행 상태와 미완료 목록을 적었다.
- `docs/benchmark/defect-image-results.md`: Phase 7에서 작성했다(측정 날짜·환경·표본·방법·결과·실패 사례·원인·개선 전후·한계·미완료 포함).
- `docs/samples/image-analysis/`: 샘플 오류 이미지, annotated·comparison·diff, report.md, Jira 초안을 넣었다.
  - 입력은 본인 데모 앱의 합성 결함이고, 로컬 경로나 개인정보는 없다.
- 요구서에 적힌 `RESULTS.txt`는 이 레포에 없다. 같은 역할인 `docs/RESULTS.md`를 갱신했다.

## 검증
- `python -m pytest -q` **235 passed**. 기존 191개는 그대로 통과한다. 이미지 분석 신규 테스트는 44개다.
  - 대상: 입력 검사, 분석, 표시 이미지, 리포트, AI mock·캐시·상한·실패, 벤치마크 분리.
- GitHub Actions(ubuntu)는 Windows OCR 없이 가짜 OCR, 가짜 AI 제공자로만 돈다. 유료 API는 호출하지 않는다.
  - 실제 AI·실제 OCR 벤치마크는 `benchmarks/image_dataset/`에서 따로 실행한다.
- 샘플 리포트에 `C:\`·사용자 이름 같은 로컬 경로가 없는지 확인했다.

## 남은 일
- AI 3모드 비교: 비용 승인이 필요하다(각 약 600~1,000원 추정).
- 수동 QA 대비 시간: 사람 측정이 필요하다.
- Jira 실제 등록·첨부: 승인이 필요하다.
- 품질 낮은 이미지 감지, 기획서·시안 충돌 보고.
- 실기기 캡처·다른 앱으로 일반화 측정.
