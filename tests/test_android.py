"""Android 네이티브 수집 (Phase 6) — uiautomator XML 샘플로, 기기 없이."""

import pytest

from autouiqa.checks.engine import check_capture
from autouiqa.collect.android import AndroidError, parse_hierarchy
from autouiqa.config import ProjectConfig
from autouiqa.models import Capture

XML = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
 <node index="0" text="" resource-id="" class="android.widget.FrameLayout" package="com.example.app" content-desc="" checkable="false" checked="false" clickable="false" enabled="true" bounds="[0,0][1080,2400]">
  <node index="0" text="오늘 누가 같이 먹었나요?" resource-id="com.example.app:id/title" class="android.widget.TextView" content-desc="" checkable="false" checked="false" clickable="false" enabled="true" bounds="[66,200][900,280]" />
  <node index="1" text="추가" resource-id="com.example.app:id/add" class="android.widget.Button" content-desc="" checkable="false" checked="false" clickable="true" enabled="true" bounds="[800,400][1014,532]" />
  <node index="2" text="" resource-id="" class="android.widget.ImageButton" content-desc="" checkable="false" checked="false" clickable="true" enabled="true" bounds="[20,40][68,88]" />
  <node index="3" text="" resource-id="" class="android.widget.ImageButton" content-desc="닫기" checkable="false" checked="false" clickable="true" enabled="true" bounds="[80,40][128,88]" />
  <node index="4" text="동의함" resource-id="" class="android.widget.CheckBox" content-desc="" checkable="true" checked="true" clickable="true" enabled="true" bounds="[66,600][400,680]" />
  <node index="5" text="" resource-id="" class="android.view.View" content-desc="" checkable="false" checked="false" clickable="false" enabled="true" bounds="[0,0][10,10]" />
 </node>
</hierarchy>"""


def test_parse_converts_px_to_dp_and_roles():
    els = parse_hierarchy(XML, density=2.75)
    by = {e["text"] or e["name"] or e["selector"]: e for e in els}
    t = by["오늘 누가 같이 먹었나요?"]
    assert t["bbox"] == {"x": 24.0, "y": 72.73, "width": 303.27, "height": 29.09} and t["testid"] == "title"
    assert by["추가"]["role"] == "button" and by["추가"]["name"] == "추가"
    assert by["닫기"]["role"] == "button"
    assert by["동의함"]["form"]["checked"] is True and by["동의함"]["role"] == "checkbox"
    assert not any(e["tag"] == "view" for e in els)  # 글자·id·클릭 없는 빈 View는 뺌


def test_bad_xml_errors():
    with pytest.raises(AndroidError, match="XML"):
        parse_hierarchy("<hierarchy><node", 2.0)


def _android_cap(els):
    return Capture.model_validate({
        "screen_id": "home", "screen_name": "홈", "url": "android://com.example.app", "browser": "android",
        "platform": "Android 16", "emulated": True,
        "viewport": {"name": "device", "width": 393, "height": 873, "device_scale_factor": 2.75, "is_mobile": True},
        "status": "OK", "screenshot": "home/android_device.png",
        "document": {"scroll_width": 393, "scroll_height": 873, "client_width": 393, "inner_width": 393,
                     "inner_height": 873, "device_pixel_ratio": 2.75},
        "elements": els, "started_at": "t", "duration_sec": 0})


def test_existing_checks_run_on_native_capture(tmp_path):
    spec = tmp_path / "s.md"
    spec.write_text('## 1. 홈\n- "오늘 누가 같이 먹었나요?"\n- "추가"\n', encoding="utf-8")
    cfg = ProjectConfig.model_validate({
        "name": "a", "base_url": "http://127.0.0.1:1", "viewports": [{"name": "device", "width": 393, "height": 873}],
        "screens": [{"id": "home", "name": "홈", "url": "/", "spec_refs": ["1. 홈"]}],
        "sources": {"spec_files": [str(spec)]}})
    rs = check_capture(_android_cap(parse_hierarchy(XML, 2.75)), cfg, "c")
    spec_rs = {r.expected: r.status for r in rs if r.check_id == "SPEC-TEXT"}
    assert spec_rs == {"오늘 누가 같이 먹었나요?": "PASS", "추가": "PASS"}
    touch = [r for r in rs if r.check_id == "A11Y-TOUCH-TARGET"]
    # 48px 아이콘 버튼 = 17.5dp, 두 개 중심 간격 21.8dp < 24 → 둘 다 확인 필요(웹과 같은 규칙)
    assert sorted(r.status for r in touch) == ["REVIEW_REQUIRED", "REVIEW_REQUIRED"]
    assert not [r for r in rs if r.status == "FAIL"], [r.message for r in rs if r.status == "FAIL"]


def test_row_cut_by_screen_edge_marked_clipped_and_not_touch_flagged(tmp_path):
    # 에뮬레이터 설정 화면에서 발견: 앱 아래 끝에 잘려 16dp만 보이는 목록 줄이 터치 영역 부족으로 표시됨
    # 스크롤 목록 아래 끝(2337)은 화면 끝(2400)이 아님 — 제스처 바
    xml = """<hierarchy rotation="0"><node class="android.widget.FrameLayout" bounds="[0,0][1080,2400]" text="" resource-id="" content-desc="" clickable="false" checkable="false" package="p">
      <node class="android.widget.ImageButton" bounds="[0,0][147,147]" text="" resource-id="" content-desc="Back" clickable="true" checkable="false"/>
      <node class="androidx.recyclerview.widget.RecyclerView" bounds="[0,300][1080,2337]" text="" resource-id="" content-desc="" clickable="false" checkable="false" scrollable="true">
      <node class="android.widget.LinearLayout" bounds="[0,2100][1080,2295]" text="" resource-id="" content-desc="Sound" clickable="true" checkable="false"/>
      <node class="android.widget.LinearLayout" bounds="[0,2295][1080,2337]" text="" resource-id="" content-desc="Modes" clickable="true" checkable="false"/>
      </node>
    </node></hierarchy>"""
    els = parse_hierarchy(xml, 2.75, screen_h_px=2400)
    by = {e["name"]: e for e in els}
    assert by["Modes"]["clipped"] is True and by["Sound"]["clipped"] is False
    assert by["Back"]["clipped"] is False  # 위 끝에 붙은 상단 버튼은 잘린 게 아님
    cfg = ProjectConfig.model_validate({"name": "a", "base_url": "http://127.0.0.1:1",
                                        "viewports": [{"name": "device", "width": 393, "height": 873}],
                                        "screens": [{"id": "home", "name": "홈", "url": "/"}]})
    touch = [r for r in check_capture(_android_cap(els), cfg, "c") if r.check_id == "A11Y-TOUCH-TARGET"]
    assert [r.status for r in touch] == ["PASS"]  # Modes 제외, Sound·Back은 충분히 큼


def test_popup_window_covering_screen_is_detected():
    # 2026-12-11 실기기(컬리 앱): 광고 팝업이 홈을 덮어 uiautomator가 팝업 창만 줌 → 기획서 문구 24개를 '화면에 없음'으로 잘못 표시
    from autouiqa.collect.android import overlay_reason
    popup = """<hierarchy rotation="0"><node class="android.widget.FrameLayout" bounds="[91,587][989,1766]" text="" resource-id="com.dbs.kurly.m2:id/action_bar_root" content-desc="" clickable="false" checkable="false" package="com.dbs.kurly.m2">
      <node class="android.widget.Button" bounds="[789,1629][957,1755]" text="닫기" resource-id="android:id/button1" content-desc="" clickable="true" checkable="false"/>
    </node></hierarchy>"""
    reason = overlay_reason(popup, 1080, 2400)
    assert reason and "팝업" in reason and "닫기" in reason
    assert overlay_reason(XML, 1080, 2400) is None  # 전체 화면 앱은 정상


def test_screen_changing_between_dumps_is_retried_then_blocked():
    # 2026-12-11 실기기: 앱 시작 직후 스크린샷은 시작 화면, UI 계층은 팝업 — 서로 다른 순간
    from autouiqa.collect.android import stable_snapshot
    seq = iter(["<a/>", "<b/>", "<b/>", "<b/>"])
    shots = []
    xml, png, note = stable_snapshot(lambda: next(seq), lambda: shots.append(1) or b"png", tries=3, wait=0)
    assert xml == "<b/>" and len(shots) == 2 and note is None  # 첫 번은 바뀌어서 다시
    moving = iter(f"<x{i}/>" for i in range(10))
    xml, png, note = stable_snapshot(lambda: next(moving), lambda: b"png", tries=3, wait=0)
    assert note and "계속 바뀜" in note


def test_dump_idle_error_is_retried_then_reported_clearly():
    # 2026-12-11 실기기: 컬리 '리빙' 화면 자동재생 배너 → uiautomator가 "could not get idle state"를 출력하고
    # 파일을 안 만듦 → 예전엔 빈 내용을 읽어 "XML syntax error"라는 엉뚱한 메시지로 중단됨
    from autouiqa.collect.android import dump_hierarchy
    calls = []

    def fake(*args):
        calls.append(args)
        if args[:2] == ("shell", "uiautomator"):
            return "ERROR: could not get idle state.\n"
        if args[0] == "exec-out":
            raise AssertionError("dump 실패 후 파일을 읽으면 안 됨")
        return ""
    with pytest.raises(AndroidError, match="움직"):
        dump_hierarchy(fake, tries=3, wait=0)
    assert sum(1 for a in calls if a[:2] == ("shell", "uiautomator")) == 3

    ok = iter(["ERROR: could not get idle state.\n", "UI hierchary dumped to: /sdcard/autouiqa_dump.xml\n"])

    def flaky(*args):
        if args[:2] == ("shell", "uiautomator"):
            return next(ok)
        return XML if args[0] == "exec-out" else ""
    assert dump_hierarchy(flaky, tries=3, wait=0) == XML  # 한 번 실패 후 성공하면 그대로 사용


def test_lock_screen_or_other_app_is_blocked_not_checked():
    # 2026-12-11 실기기: 수집 중 화면이 꺼져 잠금(충전 완료) 화면이 status OK로 들어옴 — 앱 화면이 아닌데 검사됨
    from autouiqa.collect.android import foreign_window_reason
    assert "잠금" in foreign_window_reason("com.android.systemui", None)
    assert "com.other" in foreign_window_reason("com.other", "com.dbs.kurly.m2")
    assert foreign_window_reason("com.dbs.kurly.m2", "com.dbs.kurly.m2") is None
    assert foreign_window_reason("com.example.app", None) is None  # 설정에 앱 지정 없으면 시스템 화면만 막음
    cfg = ProjectConfig.model_validate({"name": "a", "base_url": "https://a.com", "android_package": "com.dbs.kurly.m2",
                                        "screens": [{"id": "h", "name": "홈", "url": "/"}]})
    assert cfg.android_package == "com.dbs.kurly.m2"


# 2026-12-12: 컬리 앱은 켤 때마다 광고 팝업('닫기' 하나)이 떠서 매번 사람이 닫아야 했음 →
# 설정에 적은 글자와 정확히 같은 버튼만, 검사할 앱의 팝업일 때만 누름(AI가 고르지 않음, 차단 단어는 목록에 있어도 안 누름).
POPUP = """<hierarchy rotation="0"><node class="android.widget.FrameLayout" bounds="[91,587][989,1766]" text="" resource-id="" content-desc="" clickable="false" checkable="false" package="com.dbs.kurly.m2">
  <node class="android.widget.Button" bounds="[789,1629][957,1755]" text="닫기" resource-id="android:id/button1" content-desc="" clickable="true" checkable="false"/>
  <node class="android.widget.Button" bounds="[100,1629][400,1755]" text="오늘 하루 보지 않기" resource-id="" content-desc="" clickable="true" checkable="false"/>
</node></hierarchy>"""

# 전체 화면 앱에도 content-desc '닫기' 버튼이 있음 → 팝업이 없을 때는 누르면 안 됨
XML_PKG = XML.replace("com.example.app", "com.dbs.kurly.m2")


def test_popup_dismiss_target_exact_label_only():
    from autouiqa.collect.android import popup_dismiss_target
    assert popup_dismiss_target(POPUP, ["닫기"], "com.dbs.kurly.m2", ["결제"]) == ("닫기", 873, 1692)
    assert popup_dismiss_target(POPUP, ["보지"], "com.dbs.kurly.m2", []) is None  # 부분 일치는 안 누름
    assert popup_dismiss_target(POPUP, [], "com.dbs.kurly.m2", []) is None  # 설정 없으면 안 누름(기본 읽기 전용)


def test_popup_dismiss_refuses_other_app_and_blocked_words():
    from autouiqa.collect.android import popup_dismiss_target
    assert popup_dismiss_target(POPUP, ["닫기"], "com.other.app", []) is None  # 다른 앱·시스템 대화상자는 안 누름
    assert popup_dismiss_target(POPUP.replace("닫기", "결제하기"), ["결제하기"], "com.dbs.kurly.m2", ["결제"]) is None


def test_capture_dismisses_popup_then_collects(monkeypatch, tmp_path):
    import autouiqa.collect.android as A
    screens = [POPUP, XML_PKG]
    taps = []

    def fake_adb(adb, serial, *args, binary=False, timeout=30, with_stderr=False):
        if args[:2] == ("shell", "input"):
            taps.append(args[3:])
            screens.pop(0)
            return ""
        if binary:
            return b"\x89PNG fake"
        raise AssertionError(args)
    monkeypatch.setattr(A, "_adb", fake_adb)
    monkeypatch.setattr(A, "device_info", lambda adb, s: {"model": "T", "android": "14", "emulator": False,
                                                            "width_px": 1080, "height_px": 2400, "density": 2.625})
    monkeypatch.setattr(A, "dump_hierarchy", lambda run, **k: screens[0])
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    cap = A.capture_android("adb", "home", "홈", tmp_path, expected_package="com.dbs.kurly.m2",
                            dismiss_labels=["닫기"], blocked_words=["결제"])
    assert taps == [("873", "1692")]
    assert cap.status == "OK"
    assert cap.steps and cap.steps[0].action == "tap" and cap.steps[0].target == "닫기"


# 2026-12-12 실기기: 컬리 홈은 배너를 멈춰도 uiautomator가 idle을 못 받음 → Appium(대기 없음) 계층을 같은 형식으로 바꿔 씀
APPIUM_SRC = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy index="0" class="hierarchy" rotation="0" width="1080" height="2194">
  <android.widget.FrameLayout index="0" package="com.dbs.kurly.m2" class="android.widget.FrameLayout" text="" content-desc="" clickable="false" checkable="false" bounds="[0,0][1080,2400]">
    <android.view.View index="0" package="com.dbs.kurly.m2" class="android.view.View" text="" clickable="true" checkable="false" bounds="[653,1026][764,1152]">
      <android.view.View index="0" package="com.dbs.kurly.m2" class="android.view.View" text="" content-desc="일시정지" clickable="false" checkable="false" bounds="[700,1073][732,1105]"/>
    </android.view.View>
    <android.widget.TextView index="1" package="com.dbs.kurly.m2" class="android.widget.TextView" text="전체보기" clickable="false" checkable="false" bounds="[893,1067][1001,1111]"/>
  </android.widget.FrameLayout>
</hierarchy>"""


def test_appium_source_converted_to_uiautomator_form():
    from autouiqa.collect.android import appium_to_uiautomator
    xml = appium_to_uiautomator(APPIUM_SRC)
    assert "<android." not in xml and xml.count("<node") == 4
    els = parse_hierarchy(xml, 2.625)
    assert any(e["text"] == "전체보기" for e in els)


def test_label_inside_clickable_parent_is_tap_target():
    from autouiqa.collect.android import appium_to_uiautomator, label_tap_target
    xml = appium_to_uiautomator(APPIUM_SRC)
    assert label_tap_target(xml, ["일시정지"], "com.dbs.kurly.m2", []) == ("일시정지", 716, 1089)
    assert label_tap_target(xml, ["전체보기"], "com.dbs.kurly.m2", []) is None  # 누를 수 있는 조상이 없으면 안 누름


def test_capture_pauses_autoplay_once(monkeypatch, tmp_path):
    import autouiqa.collect.android as A
    from autouiqa.collect.android import appium_to_uiautomator
    playing = appium_to_uiautomator(APPIUM_SRC)
    screens = [playing, playing.replace("일시정지", "재생")]
    taps = []

    def fake_adb(adb, serial, *args, binary=False, timeout=30, with_stderr=False):
        if args[:2] == ("shell", "input"):
            taps.append(args[3:])
            screens.pop(0)
            return ""
        return b"\x89PNG fake"
    monkeypatch.setattr(A, "_adb", fake_adb)
    monkeypatch.setattr(A, "device_info", lambda adb, s: {"model": "T", "android": "14", "emulator": False,
                                                            "width_px": 1080, "height_px": 2400, "density": 2.625})
    monkeypatch.setattr(A, "dump_hierarchy", lambda run, **k: screens[0])
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    cap = A.capture_android("adb", "home", "홈", tmp_path, expected_package="com.dbs.kurly.m2",
                            pause_labels=["일시정지"], blocked_words=[])
    assert taps == [("716", "1089")] and cap.status == "OK"
    assert [s.target for s in cap.steps] == ["일시정지"]
