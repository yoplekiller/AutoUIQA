# 오류 이미지 분석 벤치마크 (Defect Image Analysis)

결과: [`docs/benchmark/defect-image-results.md`](../../docs/benchmark/defect-image-results.md)

| 파일 | 하는 일 |
|---|---|
| `configs/*.yaml` | 데모 앱 3개(먹은만큼·오늘뭐입지·얼마까지) 13화면을 폭 320·360·390으로 찍는 수집 설정(로컬 서버 주소만, 비밀값 없음) |
| `make_dataset.py` | 정상 캡처의 픽셀을 바꿔 결함을 넣고 케이스마다 `truth.json`(정답)을 만든다. 시드 고정 |
| `run_benchmark.py` | 케이스의 `inputs`만 엔진(`analyze_image`)에 넘겨 실행하고, 끝난 뒤 정답과 비교해 채점한다 |
| `consistency.py` | 같은 케이스를 N번 분석해 결과가 같은지 센다 |

분리 원칙
- 엔진(`autouiqa/`)은 이 폴더를 import하지 않고 `truth.json`도 읽지 않는다(`tests/test_image_benchmark.py`).
- 실행기는 `truth.json`의 `inputs`만 엔진에 넘긴다. 사람이 실제로 줄 수 있는 것만 들어 있다: 이미지, 정상 이미지, 시안, 기획서, 마스크, 폭.

데이터셋 이미지와 실행 결과는 용량 때문에 레포에 올리지 않는다. 위 스크립트로 다시 만든다.
Windows 내장 OCR이 필요하다. 실제 AI 호출은 하지 않는다.
