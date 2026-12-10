# AutoUI QA (개발 중)

기획서·Figma 디자인·실제 화면을 비교해 텍스트·UI 결함을 **규칙 기반으로** 찾는 Python CLI를 목표로 합니다.
단순 스크린샷 비교가 아니라, 결과마다 기획서·디자인·검증 규칙 근거를 남기는 것이 목적입니다.

> **현재 상태 (2026-12-10): Phase 1-2 — 설정 검증과 화면 수집(스크린샷·DOM·콘솔/네트워크 오류)까지.** 검증 규칙·리포트는 아직 없습니다.
> 탐지율·공수 절감 효과는 측정 전입니다. 설계: [docs/DESIGN.md](docs/DESIGN.md)

## 지금 되는 것
```powershell
python -m pip install -r requirements.txt
python -m autouiqa init projects\myapp          # 예시 설정 만들기
python -m autouiqa validate projects\myapp\config.yaml
python -m playwright install chromium            # 처음 한 번
python -m autouiqa collect projects\myapp\config.yaml   # runs\<시각>\ 에 스크린샷 + 요소 JSON
python -m pytest -q
```
설정 검증: 모르는 키 거부, 허용 도메인 밖 URL 거부, 화면 id·viewport·마스크 참조 확인, 인증은 환경변수 이름만,
AI는 `enabled`와 `send_external`을 둘 다 켜야 사용(기본 꺼짐).

## 계획
Phase 1 수집기·텍스트/레이아웃/이미지 규칙 검사·증빙·HTML 리포트 → Phase 2 Figma 비교 → Phase 3 시각 회귀·반응형·접근성 → Phase 4 AI 보조 → Phase 5 AutoTC·DefectLens 연동 → Phase 6 네이티브 앱.
