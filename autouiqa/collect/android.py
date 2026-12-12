"""Android 네이티브 화면 수집 (Phase 6, 2026-12-10): adb로 지금 떠 있는 화면의 스크린샷 + UI 계층(uiautomator)을 받아
웹 수집과 같은 Capture JSON으로 바꾼다 → 기존 검사(기획서 문구·깨진 문자·터치 영역·글자 겹침·시각 회귀)를 그대로 씀.

원칙
- 읽기 전용: 화면을 누르거나 입력하지 않는다. 사람이(또는 기존 Appium 시나리오가) 화면을 띄워 두면 그 상태를 찍기만.
  예외(2026-12-12): 설정 android_dismiss_labels에 적은 글자와 정확히 같은 팝업 버튼(예: 광고 '닫기')만 누른다 —
  검사할 앱의 팝업일 때만, 차단 단어가 든 글자는 목록에 있어도 안 누름, 최대 3번. AI가 고르지 않는다.
- 좌표: uiautomator bounds는 기기 픽셀 → density(dpi/160)로 나눠 dp(웹 CSS px에 해당)로 저장, dpr=density.
- 실기기/에뮬레이터 구분(ro.kernel.qemu)을 emulated에 기록. 기기 모델·OS 버전은 기기가 알려 주는 값만.
- 웹 전용 값(계산 스타일·스크롤 폭·이미지 원본 크기)은 없음 → 그 값이 필요한 검사는 NOT_APPLICABLE이 되도록 비워 둠.
- 개인정보: 실기기 화면에는 개인정보가 있을 수 있음 — 텍스트는 Capture에 그대로 남으므로 결과 폴더(runs/)는 커밋 금지 규칙 그대로.
"""

import hashlib
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from autouiqa.collect.safety import mask_sensitive
from autouiqa.models import Capture, StepLog

_BOUNDS = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")
CLICKABLE_ROLE = "button"
CLASS_ROLE = {"EditText": "textbox", "CheckBox": "checkbox", "RadioButton": "radio", "Switch": "switch",
              "ImageView": "img", "ImageButton": "button", "Button": "button", "SeekBar": "slider", "Spinner": "combobox"}


class AndroidError(Exception):
    pass


def _role(cls: str, clickable: bool, checkable: bool) -> str | None:
    short = cls.rsplit(".", 1)[-1]
    for k, v in CLASS_ROLE.items():
        if short.endswith(k):
            return v
    if checkable:
        return "checkbox"
    return CLICKABLE_ROLE if clickable else None


def parse_hierarchy(xml_text: str, density: float, screen_h_px: int | None = None) -> list[dict]:
    """uiautomator dump XML → Element dict 목록(dp 좌표). bounds는 보이는 부분만이라
    스크롤 가능한 조상(scrollable="true")의 위·아래 끝에 닿은 요소는 스크롤로 잘린 것 → clipped(크기 검사 제외).
    화면 끝으로 보면 안 됨: 에뮬레이터에서 앱 창 끝(2337px)≠화면 끝(2400px), 상단 버튼은 y=0이어도 안 잘림."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise AndroidError(f"UI 계층 XML 읽기 실패: {e}") from e
    out = []
    scroll_box: dict[int, tuple[int, int]] = {}  # id(node) → 가장 가까운 스크롤 조상의 (위, 아래) px

    def walk(n, box):
        for c in n.findall("node"):
            scroll_box[id(c)] = box
            cm = _BOUNDS.match(c.get("bounds", ""))
            walk(c, (int(cm.group(2)), int(cm.group(4))) if cm and c.get("scrollable") == "true" else box)
    walk(root, None)
    for node in root.iter("node"):
        m = _BOUNDS.match(node.get("bounds", ""))
        if not m:
            continue
        py0, py1 = int(m.group(2)), int(m.group(4))
        box = scroll_box.get(id(node))
        clipped = bool(box) and (py1 >= box[1] or py0 <= box[0])
        x0, y0, x1, y1 = (int(v) / density for v in m.groups())
        text = (node.get("text") or "").strip()
        desc = (node.get("content-desc") or "").strip()
        rid = node.get("resource-id") or None
        cls = node.get("class") or "View"
        clickable = node.get("clickable") == "true"
        checkable = node.get("checkable") == "true"
        if not (text or desc or rid or clickable or checkable or cls.endswith("ImageView")):
            continue
        w, h = max(0.0, x1 - x0), max(0.0, y1 - y0)
        bbox = {"x": round(x0, 2), "y": round(y0, 2), "width": round(w, 2), "height": round(h, 2)}
        role = _role(cls, clickable, checkable)
        idx = len(out)
        out.append({
            "idx": idx, "tag": cls.rsplit(".", 1)[-1].lower(), "role": role,
            "name": desc or (text if role in ("button", "checkbox", "radio", "switch") else None),
            "text": text, "testid": rid.split("/", 1)[-1] if rid else None, "id": rid,
            "selector": f"{cls}[{idx}]" + (f"#{rid}" if rid else ""),
            "bbox": bbox, "visible": node.get("visible-to-user", "true") != "false" and w > 0 and h > 0,
            "scroll": {}, "styles": {},
            "text_rects": [bbox] if text else [],  # 네이티브는 줄 영역을 몰라 요소 영역으로 근사
            "fixed": False, "inline_in_text": False, "clipped": clipped,
            "form": {"type": "checkbox" if checkable else None, "placeholder": None,
                     "disabled": node.get("enabled") == "false",
                     "checked": node.get("checked") == "true" if checkable else None,
                     "value_length": None} if (checkable or cls.endswith("EditText")) else None,
        })
    return out


def overlay_reason(xml_text: str, width_px: int, height_px: int) -> str | None:
    """uiautomator는 맨 위 창만 준다. 그 창이 화면 대부분을 덮지 않으면 팝업·대화상자가 떠 있는 것 →
    아래 화면 요소를 못 읽으므로 수집을 막음(문구가 '없음'으로 잘못 나오지 않게). 누르지 않음 — 사람이 닫고 다시 수집."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    top = root.find("node")
    m = _BOUNDS.match(top.get("bounds", "")) if top is not None else None
    if not m:
        return None
    x0, y0, x1, y1 = (int(v) for v in m.groups())
    if (x1 - x0) >= width_px * 0.95 and (y1 - y0) >= height_px * 0.8:
        return None
    labels = [n.get("text") or n.get("content-desc") for n in root.iter("node")
              if n.get("clickable") == "true" and (n.get("text") or n.get("content-desc"))]
    btn = ", ".join(f"'{mask_sensitive(t)[:20]}'" for t in labels[:3]) or "없음"
    return (f"화면 위에 팝업·대화상자가 떠 있어 아래 화면을 읽을 수 없음(맨 위 창 {x1 - x0}×{y1 - y0}px, 버튼 {btn}) "
            "— 사람이 닫고 다시 수집하거나, 닫는 버튼 글자를 설정 android_dismiss_labels에 넣으면 자동으로 닫음")


def label_tap_target(xml_text: str, labels: list[str], expected_package: str | None,
                     blocked_words: list[str]) -> tuple[str, int, int] | None:
    """누를 버튼 (글자, 중심 x px, 중심 y px). 설정 글자와 정확히 같을 때만(부분 일치 X — '오늘 하루 보지 않기'처럼
    앱 상태를 바꾸는 버튼을 잘못 누르지 않게), 맨 위 창이 검사할 앱일 때만(시스템·다른 앱 대화상자는 안 누름).
    글자가 누를 수 없는 아이콘에 붙고 누르는 영역은 부모인 경우(2026-12-12 컬리 배너 '일시정지')도 → 누를 수 있는 조상이 있을 때만."""
    from autouiqa.collect.safety import blocked_action
    if not labels or not expected_package:
        return None
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None
    top = root.find("node")
    if top is None or top.get("package") != expected_package:
        return None
    wanted = {w.strip() for w in labels if w.strip()}

    def walk(n, clickable_above):
        for c in n.findall("node"):
            label = (c.get("text") or c.get("content-desc") or "").strip()
            clickable = c.get("clickable") == "true"
            if label in wanted and (clickable or clickable_above) and not blocked_action(label, blocked_words):
                m = _BOUNDS.match(c.get("bounds", ""))
                if m:
                    x0, y0, x1, y1 = (int(v) for v in m.groups())
                    return label, (x0 + x1) // 2, (y0 + y1) // 2
            found = walk(c, clickable_above or clickable)
            if found:
                return found
        return None
    return walk(root, False)


def popup_dismiss_target(xml_text: str, labels: list[str], expected_package: str | None,
                         blocked_words: list[str]) -> tuple[str, int, int] | None:
    """팝업 닫기 버튼 — label_tap_target과 같은 규칙(호출하는 쪽이 팝업이 떠 있을 때만 부름)."""
    return label_tap_target(xml_text, labels, expected_package, blocked_words)


def appium_to_uiautomator(xml_text: str) -> str:
    """Appium(UiAutomator2) page source는 태그가 클래스 이름(<android.widget.TextView class=...>) →
    uiautomator dump와 같은 <node class=...> 형식으로 바꿔 기존 파싱·검사를 그대로 씀."""
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise AndroidError(f"Appium 화면 구조 읽기 실패: {e}") from e
    for el in root.iter():
        if el is not root:
            el.set("class", el.get("class") or el.tag)
            el.tag = "node"
    return ET.tostring(root, encoding="unicode")


class AppiumHierarchy:
    """uiautomator dump는 화면이 멈출(idle) 때까지 기다림 → 계속 움직이는 화면(2026-12-12 컬리 홈, 배너를 멈춰도)은 못 받음.
    설정 android_appium_url이 있으면 Appium 세션을 열어 idle을 기다리지 않고(waitForIdleTimeout=0) 계층을 받음.
    앱을 새로 켜거나 데이터를 지우지 않음(noReset, autoLaunch 끔). Appium 서버는 사람이 켜 둠."""

    def __init__(self, url: str, serial: str | None):
        try:
            from appium import webdriver
            from appium.options.android import UiAutomator2Options
        except ImportError as e:
            raise AndroidError("android_appium_url을 쓰려면 Appium-Python-Client 설치 필요(pip install Appium-Python-Client)") from e
        o = UiAutomator2Options()
        if serial:
            o.udid = serial
        o.no_reset = True
        o.auto_launch = False
        o.set_capability("appium:waitForIdleTimeout", 0)
        try:
            self.driver = webdriver.Remote(url, options=o)
            self.driver.update_settings({"waitForIdleTimeout": 0})
        except Exception as e:  # 서버 꺼짐·기기 없음 등
            raise AndroidError(f"Appium 연결 실패({url}): {str(e).splitlines()[0][:200]} — appium 서버를 켰는지 확인") from e

    def fetch(self) -> str:
        return appium_to_uiautomator(self.driver.page_source)

    def close(self):
        try:
            self.driver.quit()
        except Exception:
            pass


def _adb(adb: str, serial: str | None, *args, binary: bool = False, timeout: int = 30, with_stderr: bool = False):
    cmd = [adb] + (["-s", serial] if serial else []) + list(args)
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if r.returncode != 0:
        raise AndroidError(f"adb {' '.join(args[:2])} 실패: {r.stderr.decode(errors='replace').strip()[:200]}")
    if binary:
        return r.stdout
    out = r.stdout.decode("utf-8", errors="replace")
    # uiautomator dump는 실패 문구를 stderr로 내고 종료코드 0(2026-12-11 실기기) → 필요할 때 함께 봄
    return out + r.stderr.decode("utf-8", errors="replace") if with_stderr else out


def device_info(adb: str, serial: str | None) -> dict:
    prop = lambda k: _adb(adb, serial, "shell", "getprop", k).strip()  # noqa: E731
    size = _adb(adb, serial, "shell", "wm", "size").strip().rsplit(" ", 1)[-1]
    dens = _adb(adb, serial, "shell", "wm", "density").strip().splitlines()[-1].rsplit(" ", 1)[-1]
    w, h = (int(v) for v in size.split("x"))
    return {"model": prop("ro.product.model"), "android": prop("ro.build.version.release"),
            "emulator": prop("ro.kernel.qemu") == "1" or prop("ro.boot.qemu") == "1",
            "width_px": w, "height_px": h, "density": int(dens) / 160}


def _signature(xml_text: str) -> str:
    """화면이 같은지 볼 때 쓰는 요약 — 글자·위치·클래스(시계·배터리 같은 상태바는 앱 창 밖이라 안 들어옴)."""
    return re.sub(r'\s(?:focused|selected|scrollable|focusable)="[^"]*"', "", xml_text)


def stable_snapshot(fetch_xml, fetch_png, tries: int = 3, wait: float = 2.0):
    """UI 계층 → 스크린샷 → UI 계층. 앞뒤 계층이 같을 때만 그 스크린샷을 씀(화면이 바뀌는 중이면 둘이 다른 순간을 찍음).
    2026-12-11 실기기: 앱 시작 직후 스크린샷은 시작 화면, 계층은 팝업이었음."""
    before = fetch_xml()
    xml, png = before, b""
    for _ in range(tries):
        png = fetch_png()
        xml = fetch_xml()
        if _signature(xml) == _signature(before):
            return xml, png, None
        before = xml
        time.sleep(wait)
    return xml, png, f"화면이 계속 바뀜({tries}번 확인) — 스크린샷과 요소 정보가 같은 순간이 아닐 수 있어 수집 안 함, 화면이 멈춘 뒤 다시"


SYSTEM_PACKAGES = {"com.android.systemui": "잠금화면·알림창 등 시스템 화면"}


def foreign_window_reason(pkg: str | None, expected: str | None) -> str | None:
    """찍힌 화면이 검사할 앱이 아니면 이유. 2026-12-11 실기기: 수집 중 화면이 꺼져 잠금(충전 완료) 화면이 OK로 들어옴."""
    if pkg in SYSTEM_PACKAGES:
        return f"{SYSTEM_PACKAGES[pkg]}({pkg})이 찍힘 — 화면을 켜고 앱을 띄운 뒤 다시 수집"
    if expected and pkg != expected:
        return f"설정의 앱({expected})이 아닌 {pkg or '알 수 없는 앱'} 화면이 찍힘 — 앱을 띄운 뒤 다시 수집"
    return None


DUMP_PATH = "/sdcard/autouiqa_dump.xml"


def dump_hierarchy(run, tries: int = 3, wait: float = 1.0) -> str:
    """uiautomator dump → 파일 읽기. run(*adb_args) -> str.
    2026-12-11 실기기: 자동재생 배너가 도는 화면은 dump가 "ERROR: could not get idle state."만 출력하고
    파일을 안 만듦(종료코드 0) → 그대로 읽으면 빈 내용/이전 파일. 실패 문구를 보고 다시, 끝내 안 되면 이유를 알려 중단."""
    last = ""
    for i in range(tries):
        out = run("shell", "uiautomator", "dump", DUMP_PATH)
        if "dumped to" in out and "ERROR" not in out:
            try:
                return run("exec-out", "cat", DUMP_PATH)
            finally:
                run("shell", "rm", "-f", DUMP_PATH)
        last = out.strip()
        if i + 1 < tries:
            time.sleep(wait)
    if "idle" in last:
        raise AndroidError(f"화면이 계속 움직여 UI 계층을 못 받음({tries}번 시도: {last}) — 자동재생 배너·영상 등을 "
                           "사람이 일시정지하거나 멈춘 화면에서 다시(도구는 누르지 않음)")
    raise AndroidError(f"UI 계층 dump 실패({tries}번 시도): {last[:200]}")


def capture_android(adb: str, screen_id: str, screen_name: str, out_dir: Path, serial: str | None = None,
                    state: str | None = None, expected_package: str | None = None,
                    dismiss_labels: list[str] | None = None, blocked_words: list[str] | None = None,
                    pause_labels: list[str] | None = None, appium_url: str | None = None) -> Capture:
    started, t0 = datetime.now().astimezone().isoformat(timespec="seconds"), time.perf_counter()
    info = device_info(adb, serial)
    appium = AppiumHierarchy(appium_url, serial) if appium_url else None

    def fetch_xml():
        if appium:
            return appium.fetch()
        return dump_hierarchy(lambda *a: _adb(adb, serial, *a, timeout=60, with_stderr=a[:2] == ("shell", "uiautomator")))
    try:
        return _capture_android(adb, screen_id, screen_name, out_dir, serial, state, expected_package, dismiss_labels,
                                blocked_words, pause_labels, info, started, t0, fetch_xml)
    finally:
        if appium:
            appium.close()


def _capture_android(adb, screen_id, screen_name, out_dir, serial, state, expected_package, dismiss_labels,
                     blocked_words, pause_labels, info, started, t0, fetch_xml) -> Capture:

    def snap():
        return stable_snapshot(fetch_xml, lambda: _adb(adb, serial, "exec-out", "screencap", "-p", binary=True))

    xml_text, png, unstable = snap()
    steps: list[StepLog] = []
    for _ in range(3):  # 팝업이 연달아 뜨는 경우까지, 무한히 누르지 않게 3번까지
        if unstable or not overlay_reason(xml_text, info["width_px"], info["height_px"]):
            break
        target = popup_dismiss_target(xml_text, dismiss_labels or [], expected_package, blocked_words or [])
        if not target:
            break
        label, x, y = target
        _adb(adb, serial, "shell", "input", "tap", str(x), str(y))
        steps.append(StepLog(index=len(steps), action="tap", target=label, status="OK",
                             detail=f"팝업 버튼 자동 닫기({x},{y}px, 설정 android_dismiss_labels)"))
        time.sleep(1.5)
        xml_text, png, unstable = snap()
    # 자동재생 배너 등: 설정한 멈춤 버튼 글자가 보이면 한 번만 누름(누른 뒤엔 '재생'으로 바뀌어 다시 안 누름).
    # 배너가 돌면 앞뒤 계층이 달라 stable_snapshot이 '화면이 계속 바뀜'으로 막음 → 멈춘 뒤 다시 찍음.
    if pause_labels and not overlay_reason(xml_text, info["width_px"], info["height_px"]):
        target = label_tap_target(xml_text, pause_labels, expected_package, blocked_words or [])
        if target:
            label, x, y = target
            _adb(adb, serial, "shell", "input", "tap", str(x), str(y))
            steps.append(StepLog(index=len(steps), action="tap", target=label, status="OK",
                                 detail=f"자동재생 멈춤({x},{y}px, 설정 android_pause_labels)"))
            time.sleep(1.5)
            xml_text, png, unstable = snap()
    if not png.startswith(b"\x89PNG"):
        raise AndroidError("스크린샷이 PNG가 아님(기기 잠금·보안 화면일 수 있음)")
    pkg = re.search(r'package="([^"]+)"', xml_text)
    blocked = unstable or foreign_window_reason(pkg.group(1) if pkg else None, expected_package) or overlay_reason(xml_text, info["width_px"], info["height_px"])
    elements = [] if blocked else parse_hierarchy(xml_text, info["density"], screen_h_px=info["height_px"])

    shot_rel = Path(screen_id) / "android_device.png"
    (out_dir / shot_rel).parent.mkdir(parents=True, exist_ok=True)
    (out_dir / shot_rel).write_bytes(png)
    d = info["density"]
    vw, vh = round(info["width_px"] / d), round(info["height_px"] / d)
    return Capture.model_validate({
        "screen_id": screen_id, "screen_name": screen_name, "state": state,
        "url": f"android://{pkg.group(1) if pkg else 'unknown'}", "browser": "android",
        "browser_version": f"Android {info['android']} · {info['model']}",
        "platform": f"Android {info['android']}", "emulated": info["emulator"],
        "viewport": {"name": "device", "width": vw, "height": vh, "device_scale_factor": d, "is_mobile": True},
        "status": "BLOCKED" if blocked else "OK", "reason": blocked, "screenshot": shot_rel.as_posix(), "screenshot_sha256": hashlib.sha256(png).hexdigest(),
        "title": mask_sensitive(screen_name), "lang": None,
        "document": {"scroll_width": vw, "scroll_height": vh, "client_width": vw, "inner_width": vw,
                     "inner_height": vh, "device_pixel_ratio": d},
        "elements": elements, "steps": [s.model_dump() for s in steps], "started_at": started, "duration_sec": round(time.perf_counter() - t0, 2),
    })


def find_adb() -> str | None:
    import os
    import shutil
    found = shutil.which("adb")
    if found:
        return found
    for base in (os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Android", "Sdk")):
        if base:
            p = Path(base) / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb")
            if p.exists():
                return str(p)
    return None


def collect_android(config, screen_id: str, out_root: Path, run_dir: Path | None = None,
                    serial: str | None = None, config_path: Path | None = None) -> tuple[Path, Capture]:
    """지금 기기에 떠 있는 화면을 설정의 화면 하나로 수집. run_dir를 주면 그 실행에 추가(같은 화면 이름이면 거부)."""
    from autouiqa import __version__
    from autouiqa.models import RunManifest
    screen = next((s for s in config.screens if s.id == screen_id), None)
    if screen is None:
        raise AndroidError(f"설정에 화면 '{screen_id}'가 없음")
    adb = find_adb()
    if not adb:
        raise AndroidError("adb를 찾을 수 없음(Android SDK platform-tools 설치·PATH 확인)")
    if run_dir is None:
        run_dir = out_root / datetime.now().strftime("%Y%m%d_%H%M%S")
        run_dir.mkdir(parents=True, exist_ok=False)
        cfg_hash = hashlib.sha256(config_path.read_bytes()).hexdigest() if config_path and config_path.exists() else ""
        manifest = RunManifest(run_id=run_dir.name, project=config.name, config_sha256=cfg_hash, tool_version=__version__,
                               started_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                               duration_sec=0, captures=[], counts={})
    else:
        manifest = RunManifest.model_validate_json((run_dir / "run.json").read_text(encoding="utf-8"))
    rel = f"{screen_id}/android_device.json"
    if rel in manifest.captures:
        raise AndroidError(f"이 실행에 이미 '{screen_id}' 화면이 있음 — 새 실행으로 수집")
    cap = capture_android(adb, screen.id, screen.name, run_dir, serial=serial, state=screen.state,
                          expected_package=config.android_package, dismiss_labels=config.android_dismiss_labels,
                          blocked_words=config.safety.blocked_action_words, pause_labels=config.android_pause_labels,
                          appium_url=config.android_appium_url)
    (run_dir / rel).write_text(cap.model_dump_json(indent=1), encoding="utf-8")
    manifest.captures.append(rel)
    manifest.counts[cap.status] = manifest.counts.get(cap.status, 0) + 1
    manifest.page_loads = None
    (run_dir / "run.json").write_text(manifest.model_dump_json(indent=1), encoding="utf-8")
    return run_dir, cap
