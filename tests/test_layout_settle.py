"""촬영 전 레이아웃 안정 대기 — 브라우저 없이 가짜 측정값으로."""

from autouiqa.collect.browser import wait_layout_stable


def test_waits_until_two_samples_match():
    # 2026-12-11 먹은만큼 확인창: JS 애니메이션이 덜 끝나 실행마다 위치가 0.02~0.04px 달라짐 → 시각 비교 REVIEW 오탐
    seq = iter(["y=420.30", "y=420.28", "y=420.27", "y=420.27", "y=420.27"])
    waits = []
    assert wait_layout_stable(lambda: next(seq), waits.append, interval_ms=50, max_ms=1000) is True
    assert len(waits) == 3  # 세 번 기다린 뒤 앞뒤가 같아짐


def test_gives_up_on_endless_motion_without_failing():
    # 자동으로 넘어가는 배너처럼 계속 움직이는 화면은 최대 시간까지만 기다리고 그대로 찍는다
    n = iter(range(1000))
    waits = []
    assert wait_layout_stable(lambda: f"y={next(n)}", waits.append, interval_ms=100, max_ms=500) is False
    assert sum(waits) <= 500


def test_screenshot_turns_off_will_change_layers():
    # 2026-12-11 먹은만큼 확인창: 버튼이 will-change: scale 레이어라 페이지를 열 때마다 두 가지로 그려짐(10회 중 8:2)
    # → 촬영 순간에만 will-change를 끄면 10/10 같음. 화면 내용·위치는 그대로(그리는 방식만 고정).
    import inspect
    from autouiqa.collect import browser
    assert "will-change: auto !important" in browser.SCREENSHOT_STYLE
    assert "style=SCREENSHOT_STYLE" in inspect.getsource(browser)
