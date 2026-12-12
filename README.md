# AutoUI QA (개발 중)

기획서·Figma 디자인·실제 화면을 비교해 텍스트·UI 결함을 **규칙 기반으로** 찾는 Python CLI를 목표로 합니다.
단순 스크린샷 비교가 아니라, 결과마다 기획서·디자인·검증 규칙 근거를 남기는 것이 목적입니다.

> **현재 상태 (2026-12-10): Phase 1(수집·규칙 검사·리포트) + Phase 2(디자인 비교) + Phase 3-1(시각 회귀) + 3-2(반응형: 글자 겹침·터치 영역) + 3-3(접근성: axe-core) + Phase 4(AI 보조 — 기본 꺼짐, 첫 실제 호출 8회에서 효과 미확인) + Phase 5(AutoTC·DefectLens·Jira 파일 연동) + Phase 6(Android 화면 수집, 에뮬레이터로 확인).** 화면 상태는 설정의 단계(steps)로 만듭니다. Figma 디자인 비교는 스냅샷 JSON 기준으로 구현했고, 실제 Figma 파일 연결은 아직 검증 전입니다.
> **2026-12-11 추가: 오류 이미지 분석(`analyze-image`)** — 아래 "오류 이미지 분석" 참고.
> 일부러 넣은 결함 12종 기준 검출 결과는 아래 "벤치마크"에 있습니다(실제 결함 탐지율이 아님). 공수 절감 효과는 측정 전입니다. 설계: [docs/DESIGN.md](docs/DESIGN.md)

## 지금 되는 것
```powershell
python -m pip install -r requirements.txt
python -m autouiqa init projects\myapp          # 예시 설정 만들기
python -m autouiqa validate projects\myapp\config.yaml
python -m playwright install chromium            # 처음 한 번
python -m autouiqa collect projects\myapp\config.yaml   # runs\<시각>\ 에 스크린샷 + 요소 JSON
python -m autouiqa run projects\myapp\config.yaml       # 수집 + 검사 + 리포트 → runs\<시각>\report.html
python -m pytest -q
```
설정 검증: 모르는 키 거부, 허용 도메인 밖 URL 거부, 화면 id·viewport·마스크 참조 확인, 인증은 환경변수 이름만,
AI는 `enabled`와 `send_external`을 둘 다 켜야 사용(기본 꺼짐).

## 규칙 검사 (Phase 1-3)
기획서 문구(따옴표 문구만), 텍스트 잘림, 가로 스크롤·화면 이탈, 모바일 viewport, 깨진 문자, 이미지 로드·비율·alt, JS·네트워크 오류.
확실할 때만 FAIL, 의도일 수 있으면 REVIEW_REQUIRED, 판단 재료가 없으면 NOT_APPLICABLE. 같은 결함은 브라우저·화면 크기가 달라도 한 묶음.
측정은 아직 작습니다 — 결함을 넣은 고정 페이지 7종 검출, 자체 앱 3개 첫 화면 18건에서 FAIL 0(상세 docs/changes/2026-12-10_phase1-3-checks.md).

화면 상태 준비(steps) 예 — 사람이 적은 단계만 실행하고, 결제·삭제·로그아웃 같은 단어가 있는 대상은 누르지 않습니다(읽기 전용이면 POST 등도 차단):
```yaml
screens:
  - id: dup-error
    name: 중복 이름 오류
    url: /
    spec_refs: ["3. 입력값 유효성 규칙"]
    spec_quotes: ["이미 등록된 이름이에요."]   # 이 상태에서 보여야 하는 기획서 문구만
    steps:
      - {action: fill, role: textbox, value: 재민}
      - {action: click, role: button, name: 추가}
      - {action: fill, role: textbox, value: " 재민"}
      - {action: click, role: button, name: 추가}
```

로그인이 필요한 화면: 설정에 `auth: {storage_state: auth/storage_state.json}`을 적고 `python -m autouiqa login <설정> --url /login`을 실행하면 브라우저 창이 열립니다. **사람이 직접 로그인**한 뒤 터미널에서 Enter를 누르면 세션이 저장되고, 이후 수집은 그 세션으로 합니다(도구는 아이디·비밀번호를 받지 않음). 파일이 git 무시 대상이 아니면 저장을 거부합니다. `auth.login_url_contains: login`처럼 적어 두면 세션이 만료돼 로그인 화면으로 튕긴 화면은 검사하지 않고 BLOCKED로 표시합니다.

디자인 비교(Phase 2): `figma-snapshot`(환경변수 FIGMA_TOKEN)으로 Figma 프레임을 JSON으로 고정한 뒤, 화면 설정에 `figma: {file_key, node_id}`와 `sources.design_snapshot`을 지정합니다.
레이어 이름을 `#testid값`으로 지으면 화면 요소와 확실하게 짝지어집니다. 글자만 비슷하게 짝지어진 경우는 결함으로 단정하지 않고 "확인 필요"로 둡니다.
기획서와 디자인 문구가 서로 다르면 "근거 충돌(SOURCE_CONFLICT)"로 따로 표시합니다.

시각 회귀(Phase 3-1): 리포트를 사람이 확인한 실행을 기준 화면으로 승인하면, 다음 실행부터 픽셀로 비교해 바뀐 영역을 표시합니다.
```powershell
python -m autouiqa approve projects\myapp\config.yaml runs\<시각>     # 설정의 sources.baseline_dir에 저장(기존 기준은 --overwrite 때만 _history로 옮기고 교체)
```
바뀐 영역은 의도된 변경일 수 있어 항상 "확인 필요"이고, 증빙 이미지는 기준(왼쪽)·이번(오른쪽)을 나란히 보여 줍니다.
OS가 다르거나(글꼴 렌더링 차이) 화면 폭이 바뀌었으면 비교하지 않습니다. 채널 차이 24 이하의 아주 옅은 색 변화는 잡음으로 보고 무시합니다(`tolerances.visual_pixel_threshold`).
측정은 작습니다 — 자체 앱 3개 17개 상태를 같은 조건으로 두 번 더 수집해 바뀐 영역 0건, 앱 복사본에 넣은 글자·글자색 변경은 찾고 옅은 글자색 변경은 놓침(docs/changes/2026-12-10_phase3-1-visual.md).

반응형(Phase 3-2): 화면 폭마다 서로 다른 요소의 **글자 줄이 겹치는지**(요소 박스가 아니라 실제 글자 줄 영역, 고정 헤더 제외)와 **터치 영역이 24×24px보다 작은지**(WCAG 2.2 2.5.8 — 문장 속 링크·간격 예외·라벨 있는 체크박스 제외)를 봅니다. 의도된 배치나 자동으로 확정할 수 없는 예외가 있어 둘 다 "확인 필요"입니다.
측정은 작습니다 — 결함을 넣은 고정 페이지에서 Chromium·WebKit 모두 겹침 1건·작은 버튼 2개만 찾고 예외 4종은 통과, 자체 앱 3개(4개 폭 × 2 브라우저, 56회)와 컬리 개인정보처리방침 페이지에서 표시 0건(docs/changes/2026-12-10_phase3-2-responsive.md).

접근성(Phase 3-3): 레포에 함께 넣은 [axe-core](https://github.com/dequelabs/axe-core) 4.14.1(MPL-2.0, `autouiqa/vendor/axe-core/`)을 스크린샷·DOM 수집 뒤 페이지에서 실행합니다(네트워크로 받지 않음, 실행 전 파일 해시 확인). WCAG 2.0/2.1/2.2 A·AA 규칙만, 메시지는 한국어.
axe가 확정한 위반은 FAIL(axe 심각도 따름), axe도 확정 못 한 항목은 "확인 필요". 자체 검사와 겹치는 규칙(image-alt)은 한 번만 세고, 프로젝트에서 끌 규칙은 `checks.axe_disabled_rules`에 적습니다. 끄려면 `checks.disabled: [A11Y]`.
측정은 작습니다 — 결함을 넣은 고정 페이지에서 Chromium·WebKit 모두 넣은 위반 4개만 찾음. 자체 앱 3개와 컬리 개인정보처리방침에서는 명도 대비·확대 금지·이름 없는 링크 등 실제 WCAG 위반이 나왔습니다(도구 오탐은 아님, 디자인 의도일 수는 있음 — docs/changes/2026-12-10_phase3-3-a11y.md).

연동(Phase 5, 파일로만 — 다른 도구를 호출하지 않음):
- **AutoTC**: `sources.autotc_results`에 AutoTC 결과 JSON을 적으면, 기획서 문구 검사 결과에 요구사항(`SPEC-MGMK-01/REQ-2`)·TC 번호가 붙고 리포트에 "요구사항 추적" 표가 생깁니다. 문구가 요구사항 원문에 **따옴표로 인용**돼 있을 때만 연결합니다(평범한 단어로 쓰인 건 연결 안 함). 연결 안 된 요구사항은 "화면 문구로 검증 안 함"일 뿐 통과·실패로 세지 않습니다.
- **DefectLens·Jira**: 결함을 DefectLens 보관 폴더 형식(original/edited/annotations.json/meta.json)과 Jira 티켓 초안(Markdown + 가져오기용 CSV)으로 내보냅니다. 기본은 결함·근거 충돌만, `--include-review`로 확인 필요까지.
```powershell
python -m autouiqa export runs\<시각> --defectlens out\defectlens --jira out\jira
```
DefectLens에는 아직 보관 폴더를 여는 기능이 없어 형식만 맞춘 상태입니다.

AI 보조(Phase 4, 기본 꺼짐): "확인 필요" 결과마다 결함 주변을 잘라낸 이미지와 판정 메시지를 AI에 보내 **참고 의견**만 받습니다. 판정(상태)은 바꾸지 않고 근거에 `AI_SUGGESTED`로 붙습니다. 같은 결함 묶음은 한 번만, 실행당 `ai.max_calls` 상한, 기획서 원문·전체 화면은 보내지 않습니다. 키는 환경변수 이름(`ai.api_key_env`)만 설정에 씁니다.
```powershell
python -m autouiqa ai-review projects\myapp\config.yaml runs\<시각> --dry-run   # 호출 수·추정 비용·보내는 내용만
python -m autouiqa ai-review projects\myapp\config.yaml runs\<시각>             # ai.enabled + send_external 필요
```
2026-12-10 첫 실제 호출(gemini-3.8-flash, 자체 앱, 8회, 토큰 기준 13.6원): **판정 보조로는 아직 쓸모가 작습니다.** 일부러 바꾼 글자 색(실제 결함) 5건 중 "결함 가능성 높음" 0건 — 변화는 정확히 설명했지만 4건 "판단 어려움", 1건 "의도된 것"(틀림). 같은 종류의 명도 대비 항목 두 개에 반대 의견을 냈고, 이미지에 없는 근거("디자인 시스템 규격에 맞춰")를 쓴 경우도 있었습니다. 표본이 작아 일반화는 못 하며, 상세는 docs/changes/2026-12-10_ai-first-real-run.md.
Figma 스냅샷에 프레임 이미지(`image`)가 있으면 "시안 | 실제"를 나란히 보냅니다. 자체 앱(먹은만큼) 시안으로 해 보니 시안이 실제 앱과 많이 달라 AI가 그 차이에 끌려가 색 변화를 놓쳤습니다(2건, docs/changes/2026-12-11_ai-design-pair.md) — 시안이 최신일 때만 의미가 있습니다. 실제 앱 기준으로 다시 그린 시안으로는 같은 결함 2건을 모두 "결함 가능성 높음"으로 봤습니다(2건뿐). 정상 화면 확인 필요 5건(전부 글자 굵기 차이)에는 5건 모두 "의도된 것으로 보임"(오탐 0, 8.5원) — 같은 종류뿐이고 근거 4건이 규칙 메시지 문구를 따라 해 메시지에 기댔을 수 있음(docs/changes/2026-12-11_ai-normal-false-positive.md).
시안이 오래됐을 때를 위해 디자인 비교는 기준 화면과 함께 봅니다: 기준 화면 승인 때부터 같은 값으로 달랐던 항목은 "알려진 차이"(확인 필요)로 낮추고, 새로 생기거나 값이 바뀐 차이만 FAIL. 먹은만큼에서 정상 화면 디자인 FAIL 20→0, 제목 색을 바꾼 화면은 그 2건만 FAIL(docs/changes/2026-12-11_design-known-diff.md).
같은 글자가 여러 개(목록의 '수정' 버튼 등)면 시안 레이어 수와 화면 요소 수가 같을 때만 읽는 순서대로 짝지어 FAIL까지 냅니다. 수가 다르면 짝을 알 수 없어 확인 필요로만 둡니다. 먹은만큼 6화면에서 버튼 색을 바꾼 결함 FAIL 1→9, 정상 화면 FAIL 0 유지(docs/changes/2026-12-11_design-repeated-text-order.md).

Android(Phase 6): adb로 연결된 기기·에뮬레이터에 **지금 떠 있는 화면**의 스크린샷과 UI 계층(uiautomator)을 받아 웹과 같은 형식으로 바꾸고, 기존 검사(기획서 문구·깨진 문자·터치 영역·시각 회귀 등)를 그대로 돌립니다. 화면을 누르거나 입력하지 않습니다 — 화면 이동은 사람이 하거나 기존 Appium 시나리오로.
```powershell
python -m autouiqa collect-android projects\myapp\config.yaml --screen home --out runs
python -m autouiqa collect-android projects\myapp\config.yaml --screen detail --run runs\<시각>   # 같은 실행에 추가
python -m autouiqa check projects\myapp\config.yaml runs\<시각>
```
좌표는 dp(기기 픽셀 ÷ 밀도)로 저장. 웹 전용 값(계산 스타일·이미지 원본 크기·axe)은 없어 해당 검사는 "해당 없음". 에뮬레이터(Android 16) 설정 화면 1개와 실기기(갤럭시 A32)의 컬리 앱으로 확인했습니다. 실기기에서는 앱을 켤 때 뜨는 광고 팝업, 잠금화면, 자동으로 넘어가는 배너 때문에 엉뚱한 화면을 검사하던 문제를 찾아 "검사 안 함(BLOCKED)"으로 막았습니다. 2026-12-12: 설정에 적은 글자와 정확히 같은 버튼만 누르는 방식으로 팝업 '닫기'와 배너 '일시정지'를 자동으로 누르게 했고(`android_dismiss_labels`, `android_pause_labels` — 같은 팝업의 '지금 가입하고 쿠폰 받기'는 안 누름), 컬리 홈은 배너를 멈춰도 화면이 idle이 되지 않아 Appium으로 계층을 받는 옵션(`android_appium_url`)을 추가했습니다. 실기기 컬리 홈 첫 실제 검사: PASS 31 · 해당 없음 6 · 확인 필요 1('컬리멤버스'가 화면에 없음). 확인해 보니 스크롤 아래가 아니라 12-10 캡처 뒤 앱의 바로가기에서 빠진 항목(가로 끝까지 확인)이라, 관찰 기반 기획서를 최신 앱 기준으로 고친 뒤 같은 수집본 재검사: PASS 31 · 해당 없음 6 · 확인 필요 0.

## 오류 이미지 분석 (Defect Image Analysis, 2026-12-11)
사람이 캡처한 오류 스크린샷 한 장을 분석해 결함 위치 표시 이미지와 Jira 형식 리포트를 만듭니다. 브라우저·앱에 접근하지 않습니다.
정상 이미지, 기획서, Figma 시안, 환경 정보는 있으면 같이 씁니다.
```powershell
python -m autouiqa analyze-image error.png --baseline normal.png --design figma-snapshot.json --figma 8:162 `
  --spec spec.md --spec-ref "MGMK-02 4. 분배" --css-width 360 --os "Android 14" --steps-file steps.txt --mask 0,0,360,40
```
- 결과 파일: `annotated.png`(빨강 = 확정, 주황 = 확인 필요, 번호), `comparison.png`, `diff.png`, `report.md`(Jira 필수 17개 항목), `defects.json`(픽셀·정규화 좌표), `report.html`.
- 글자는 **Windows 내장 OCR**로 읽습니다(설치·비용 없음, Windows 전용). 그래서 OCR 글자 불일치는 정상 이미지로 확인될 때만 결함입니다.
- 정상 이미지와 달라진 부분은 '확인 필요'까지만 올립니다. 결함 확정은 시안·기획서 근거가 있을 때만 합니다. 이미지로 볼 수 없는 항목(터치 영역, 콘솔 오류, 접근성 속성 등)은 통과로 쓰지 않습니다.
- 재현 절차·기대 결과는 지어내지 않습니다. 입력이 없으면 '입력 없음'이나 '기준 자료 없음'으로 적습니다.
- 파일 형식을 검사합니다(확장자, 실제 형식, 손상, 크기). `--mask`로 지정한 영역은 표시 이미지와 AI 전송 이미지에서 검게 가립니다.
- AI(Gemini)는 `--ai --ai-provider gemini --ai-allow-external`로 켭니다. 기본은 꺼져 있습니다.
  - AI 의견은 확인 필요 항목에 참고로만 붙고 판정을 바꾸지 않습니다.
  - 같은 질문은 캐시해서 다시 묻지 않고, 호출 수와 하루 비용 상한이 있습니다.
- **벤치마크**(엔진과 분리된 정답 데이터셋 306케이스, 앱 3개·13화면·폭 3가지, 픽셀로 합성한 결함, Windows OCR 규칙 단독):

  | 항목 | 결과 |
  |---|---|
  | 정상 이미지 FAIL | **0/103** |
  | 결함 이미지 | 의심 포함 재현율 100%, 확정 재현율 3.9% |
  | 결함 위치 | 229개 중 219개 찾음, 평균 IoU 0.924 |
  | 분석 시간 | 평균 1.45초 |
  | 같은 이미지 100회 | 결과 동일 |

  - 확정 재현율이 낮은 이유: 정상 이미지만 있으면 확정하지 않는 설계이고, 시안은 6화면에만 있습니다.
  - 합성 결함 기준이라 실제 서비스 탐지율이 아닙니다.
  - AI 모드 비교와 수동 QA 대비 시간은 측정 전입니다.
- 상세: [결과](docs/benchmark/defect-image-results.md) · [설계](docs/architecture/defect-image-analysis.md) · [샘플](docs/samples/image-analysis/)

## 벤치마크 (일부러 넣은 결함 기준)
`scripts/bench.py`가 자체 앱 3개(먹은만큼·오늘뭐입지·얼마까지, 화면 7개)를 띄워 정상 수집 → 기준 화면 승인 → 결함 12종을 **런타임에 주입**(앱 레포는 수정 안 함)해 다시 수집·검사합니다. 결함 위치에 표시를 달아, 기대한 검사가 **그 위치를** 지목해야 검출로 셉니다. 정상 화면에 이미 있던 결과는 빼고 셉니다.

2026-12-10, 390px 모바일 에뮬레이션(Chromium·WebKit — 실제 Safari·실기기 아님): 12종 모두 적용된 곳에서 검출(14/14, 기획서 문구 6/6), 주입한 곳 밖의 새 결과 0건.
이 숫자는 **검사가 노리는 결함을 그 모양대로 넣었을 때** 잡히는지일 뿐이라, 실제 서비스 결함 탐지율이 아닙니다. 더 미묘한 경우(예: 색 차이 11 수준의 시각 변화는 앞선 측정에서 놓침)는 이 표에 없습니다. 상세: docs/changes/2026-12-10_benchmark.md

실측 결과 모음(비용·오탐·표본·한계): [docs/RESULTS.md](docs/RESULTS.md)

결과: `report.html`(결함 묶음·증빙 이미지·검사 범위표), `defects.json`, `checks.json`. 증빙 이미지는 원본 스크린샷을 수정하지 않고 별도 파일로 만듭니다.

## 계획
Phase 1 수집기·텍스트/레이아웃/이미지 규칙 검사·증빙·HTML 리포트 → Phase 2 Figma 비교 → Phase 3 시각 회귀·반응형·접근성 → Phase 4 AI 보조 → Phase 5 AutoTC·DefectLens 연동 → Phase 6 네이티브 앱. 전부 1차 구현됨.
남은 것: Android 실기기 컬리 홈 외 화면(스크롤 아래·다른 탭), AI 의견 정확도(표본 확대·메시지 없이 이미지만 보낸 비교), iOS(맥 필요 — 미착수). 먹은만큼 Figma 시안은 8화면 모두 실제 앱 기준으로 추가함(docs/changes/2026-12-11_mgmk-figma-6screens.md).
