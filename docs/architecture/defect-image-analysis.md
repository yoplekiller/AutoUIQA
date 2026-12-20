# Defect Image Analysis — 설계와 구현 계획 (Phase 1 분석 결과, 2026-12-11)

사람이 캡처한 오류 스크린샷만으로 결함을 찾고, 기획서·Figma·정상 이미지와 비교해 결함 리포트를 만드는 기능.
기존 수집기(브라우저·Android)가 화면에 **직접 접근**한다면, 이 기능은 **이미지 파일만** 받는다.

## 1. 핵심 설계: 이미지를 "Capture"로 바꿔 기존 검사를 그대로 쓴다

Android 수집기(Phase 6)가 uiautomator 계층을 웹과 같은 `Capture` 형식으로 바꿔 기존 검사를 돌린 것과 같은 방식이다.
이미지 수집기(`collect/image.py`)는 이미지 파일을 읽어 OCR로 글자 요소(`Element`: 글자·위치·크기·색)를 만든다.
그 결과를 `Capture(platform="image", emulated=False)`로 저장한다.

웹 전용 값(DOM 스타일·폼·axe·콘솔·네트워크)이 없는 검사는 "해당 없음(NOT_APPLICABLE)"으로 처리하며, 이 동작은 이미 구현돼 있다.
이렇게 하면 **스크린샷만으로 확인할 수 없는 항목**(터치 영역·접근성 속성·런타임 오류·API)이 PASS로 나오지 않는다(요구 4·8).

```
오류 이미지(+정상 이미지, 기획서, Figma, 환경 정보)
  → [1] 파일 검사(형식·크기·실제 포맷)  → 실패: BLOCKED
  → [2] 크기·배율 정규화(기준 이미지/시안 폭에 맞춤, 배율 기록)
  → [3] OCR → Element 목록 (글자, bbox, 추정 글자색·배경색)
  → [4] 기존 검사 재사용: SPEC-TEXT · TEXT-BROKEN-CHAR · DESIGN-* · VISUAL-DIFF (+ 이미지 전용 규칙)
  → [5] (선택) AI 보조 — 확인 필요 항목만, 잘라낸 영역만, 기본 꺼짐
  → [6] 결함 묶기 → 표시 이미지(annotated/comparison/diff) → defects.json · report.md · report.html · Jira 초안
```

## 2. 재사용 / 신규 / 수정 대상

| 구분 | 모듈 | 쓰는 방법 |
|---|---|---|
| 재사용 | `models.py` Capture·Element·CheckResult·Evidence | 그대로. 판정 체계 PASS/FAIL/REVIEW_REQUIRED/BLOCKED/NOT_APPLICABLE/SOURCE_CONFLICT 유지 |
| 재사용 | `checks/spec_text.py` | 기획서 문구 추출·대조, NFKC·단어 경계·변수 자리 처리 이미 있음 |
| 재사용 | `checks/design.py` | Figma 매핑(같은 글자 순서 짝 포함)·ΔE 색 비교·알려진 차이 |
| 재사용 | `checks/visual.py` `diff_regions` | 정상 이미지 비교. 배율 정규화 뒤 호출 |
| 재사용 | `checks/rules.py` 깨진 문자 | OCR 글자에 적용(OCR 오독 주의 — 4절) |
| 재사용 | `report/evidence.py`·`report/build.py` | 원본 해시 확인·박스 표시·HTML 리포트 |
| 재사용 | `ai/review.py` | Gemini 호출·JSON 응답 파싱·비용 계산·max_calls·`--dry-run` |
| 재사용 | `export/jira.py`·`export/defectlens.py` | Jira 초안(MD/CSV)·DefectLens 폴더 형식 |
| 재사용 | `sources/design_snapshot.py` | Figma 스냅샷 JSON(MCP·REST) 그대로 |
| 신규 | `collect/image.py` | 파일 검사·정규화·OCR→Capture |
| 신규 | `ocr/` (엔진 인터페이스 + 구현 1개 + 테스트용 가짜) | OCR 엔진 교체 가능하게 |
| 신규 | `checks/image_rules.py` | 이미지 전용 규칙: 이미지 로드 실패 추정(빈 회색 영역·깨진 아이콘), 화면 이탈(글자가 이미지 끝에 잘림), 팝업 덮임 추정 |
| 신규 | `report/annotate.py` | 전체 이미지에 번호 박스(확정 빨강·확인 필요 주황), 설명은 이미지 아래 영역(결함을 가리지 않게) |
| 신규 | `report/markdown.py` | Jira 필수 항목 형식의 report.md |
| 신규 | `ai/cache.py` | 이미지·기준 자료 해시 기반 캐시, 일일 비용 상한 기록 |
| 신규 | `scripts/image_bench.py` + `bench_images/` | 정답 데이터셋 생성(주입 코드)과 채점 — 엔진과 분리 |
| 수정 | `cli.py` | `analyze-image` 명령 추가(기존 명령 변경 없음) |
| 수정 | `config.py` | `image_analysis` 설정 블록(선택, 기본값으로 기존 설정에 영향 없음) |
| 수정 | `ai/review.py` | 캐시·일일 상한 연결(기존 동작 유지, 테스트로 회귀 확인) |

외부 라이브러리는 추가하지 않았다. 이미지 처리는 기존 Pillow·numpy, OCR은 Windows 내장 OCR을 PowerShell로 호출한다(3절).

## 3. OCR 엔진 — Windows 내장 OCR로 결정(2026-12-11, 사용자 선택)

스크린샷에서 글자를 읽는 기능이 이 기능 전체의 바탕이다. 지금 레포에는 OCR이 없다.

| 후보 | 설치 | 비용 | 한국어 | CI(ubuntu) | 비고 |
|---|---|---|---|---|---|
| **Windows 내장 OCR**(PowerShell로 호출) | 없음 — 이 PC에 한국어 인식기 있음 | 0 | 시험: 360px 화면 3배 확대 시 24줄 중 22줄 정확, 제목 "먹은만큼"·"소주" 놓침 | 불가 → CI는 가짜 OCR | pip 패키지 추가 없음. Windows 전용 |
| Tesseract | 프로그램 + 한국어 데이터 설치 | 0 | 미측정 | 가능(apt) | 설치형 외부 도구 추가 |
| Gemini로 글자 읽기 | 없음 | 유료(이미지마다) | 미측정 | 불가 | 요구 10 "AI 없이도 주요 기능 동작"과 충돌 |

OCR 오독(예: "재민"→"자민")은 **오탈자 오탐의 가장 큰 원인**이 된다. 그래서 OCR로 읽은 글자 불일치는 기본을 확인 필요로 둔다.
FAIL은 아래 둘 중 하나일 때만 낸다(측정 후 조정).
- 정상 이미지의 같은 자리를 같은 엔진으로 읽은 결과와 다를 때
- 확대 배율을 바꿔 두 번 읽은 결과가 같을 때

## 4. 판정 원칙 (요구 8과 기존 규칙)

- 기준 자료가 없으면 결함을 확정하지 않는다. 오류 이미지만 있으면 깨진 문자·이미지 전용 규칙만 보고, 그 결과도 대부분 확인 필요다.
- 검사하지 못한 영역은 PASS가 아니다. 검사 범위표에 "이미지로 확인 불가"를 따로 적는다.
- 배율 차이는 결함이 아니다. 정상 이미지나 시안과 폭이 다르면 같은 폭으로 바꾼 뒤 비교하고, 바꾼 배율을 기록한다.
  가로세로 비율이 다르면(다른 기기) 시각 비교는 BLOCKED로 둔다.
- AI 의견은 판정을 바꾸지 않는다. AI가 준 좌표는 이미지 범위와 규칙이 찾은 영역 안일 때만 표시에 쓴다.
- 환경 정보(OS·브라우저·기기 등)는 입력이 없으면 "미확인"으로 둔다. 재현 절차·기대 결과는 입력이나 기획서 인용이 없으면 비워 둔다.
- 개인정보: 마스킹 영역 입력(좌표)을 지원하고, 그 안은 검사·AI 전송·표시 이미지에서 모두 가린다.
  결과 폴더는 git 무시 대상인 `runs/`에 저장한다.

## 5. 구현 순서와 각 단계의 검증

> **진행 상태(2026-12-11)**: Phase 1~8 1차 완료. 각 단계 기록은 `docs/changes/2026-12-11_image-analysis-phase*.md`, 측정 결과는 `docs/benchmark/defect-image-results.md`.
> 2026-12-20 추가: 품질 낮은 이미지(JPEG 압축·흐림) 감지 → FAIL을 확인 필요로 낮춤(`collect/image_quality.py`).
>
> 미완료: AI 3모드 비교(비용 승인 전), 수동 QA 시간 비교(측정 대기), Jira 실제 등록·첨부(승인 필요), 기획서·시안 충돌을 근거 충돌로 보고.

| Phase | 내용 | 완료 기준(실측) |
|---|---|---|
| 2 | `analyze-image`: 파일 검사·정규화·OCR→Capture, 정상 이미지 비교(VISUAL-DIFF 재사용) | 손상 파일·형식 위장 BLOCKED, 배율만 다른 같은 화면 오탐 0, 주입 결함 위치 검출 |
| 3 | 기획서·Figma 대조(SPEC-TEXT·DESIGN 재사용) | 기획서 한 글자 변경 검출, 같은 문구 반복 위치, 오래된 시안 오탐 측정 |
| 4 | annotated·comparison·diff 이미지, 좌표(px + 0~1 정규화) | 박스가 정답 영역과 맞는지 IoU 측정 |
| 5 | report.md·defects.json·Jira 초안, 중복 묶기 | 지어낸 재현 절차·기대 결과 0건(테스트), Jira 실제 등록은 승인 후 |
| 6 | AI 보조 연결·캐시·일일 상한·실패 시 규칙 결과 유지 | Mock 테스트. 실제 호출은 비용 승인 후 |
| 7 | 정답 데이터셋 + 벤치마크(TP/FP/TN/FN, Precision/Recall/F1, IoU, 시간) | 4절 원칙대로 REVIEW·BLOCKED 비율 함께 보고 |
| 8 | 회귀(기존 191개 유지)·CI·문서(README, RESULTS, benchmark 결과) | |

## 6. 정답 데이터셋(Phase 7) 현실적인 범위

- 원천 화면은 자체 앱 3개의 상태들(약 20화면)과 폭 여러 개, 그리고 컬리 개인정보처리방침이다(읽기 전용).
- 결함 주입 코드(`scripts/image_bench.py`)는 브라우저에서 DOM을 바꿔 찍고, 바꾼 요소의 위치를 정답 JSON에 적는다.
  엔진은 정답 파일을 읽지 않는다.
- 요청한 300장(정상 100·단일 100·복합 50·애매 50)은 **서로 다른 화면 수가 약 20개뿐**이다.
  그래서 "같은 화면 반복"과 "다른 화면 일반화"를 나눠 보고하고, 서로 다른 화면 수를 함께 적는다.
  같은 이미지 복제로 수를 늘리지 않는다.
- 사람이 직접 분석·표시·작성하는 시간(수동 QA 대비 효율)은 사용자가 재야 하는 값이다. 측정 전까지 "측정 대기"로 둔다.
- 독립적으로 만든 기획서·시안은 이미 있는 기획서 기반 옛 시안(12-06)을 쓴다. 실제 앱과 다른 시안이라 "오래된 시안 오탐" 측정에 적합하다.

## 7. DefectLens와의 관계

DefectLens(별도 레포)는 사람이 캡처를 붙여 넣어 표시·AI 분석하는 **웹 UI 도구**다. 이 기능과 목적이 겹친다.
- 이 기능은 AutoUI QA의 규칙 엔진(기획서·Figma·기준 이미지 대조)을 **CLI로** 이미지에 적용한다.
- AGENTS 7에 따라 DefectLens는 수정하지 않는다. 연결은 기존 `export --defectlens` 폴더 형식으로만 한다.
- 요구 9의 UI(업로드·편집 화면)는 AutoUI QA에 UI가 없으므로 CLI를 먼저 만든다. UI는 DefectLens 쪽에서 이 결과 폴더를 여는 것이 중복이 적다(DefectLens 작업은 별도 결정).
