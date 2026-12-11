# 오류 이미지 분석 샘플 (2026-12-11)

입력 오류 이미지는 벤치마크 합성 결함이다. 먹은만큼(본인 데모 앱) 메뉴 목록에서 세 번째 '수정'만 빨갛게 칠했다.
함께 준 기준 자료는 같은 화면의 정상 캡처, Figma 프레임 8:162, 재현 절차 파일이다.

```
python -m autouiqa analyze-image error-image.png --baseline <정상 이미지> --design <mgmk-snapshot.json> --figma 8:162 \
  --css-width 360 --screen-name "메뉴 목록" --steps-file steps.txt --browser "..." --device "..." --app-version "..."
python -m autouiqa export <실행 폴더> --jira <폴더>
```

| 파일 | 내용 |
|---|---|
| `error-image.png` | 입력 오류 이미지(원본 그대로) |
| `annotated.png` | 결함 위치 번호 상자(빨강 = 확정, 주황 = 확인 필요). 설명은 이미지 아래에 |
| `comparison.png` | 정상 이미지와 오류 이미지(표시)를 나란히 |
| `diff.png` | 정상 이미지와 다른 픽셀(빨강) |
| `report.md` | Jira 필수 17개 항목 리포트. 입력하지 않은 환경은 '미확인'으로 남김 |
| `jira-draft.md` | Jira 티켓 초안(등록하지 않음) |

같은 문구('수정')가 4번 반복되는데, 세 번째 위치만 짚는다. 비슷한 색 차이라도 정상 이미지에 이미 있던 차이는 확정하지 않는다.
