"""
프로젝트 설정 모델 (Phase 1-1, 2026-12-10).

설정은 YAML 한 파일(projects/<name>/config.yaml). 오타·잘못된 값은 실행 전에 막는다:
- 모르는 키는 오류(extra="forbid") — "viewprots" 같은 오타가 조용히 무시되면 검증 범위가 몰래 줄어든다.
- 인증 정보는 값이 아니라 **환경변수 이름**만 받는다(설정 파일이 커밋돼도 비밀값이 안 새게).
- 허용 도메인 밖 URL은 거부한다(안전 정책 — 실제 서비스를 실수로 두드리지 않게).
"""

from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Browser = Literal["chromium", "firefox", "webkit"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Viewport(_Strict):
    name: str
    width: int = Field(gt=0, le=7680)
    height: int = Field(gt=0, le=7680)
    device_scale_factor: float = Field(default=1.0, gt=0, le=4)
    is_mobile: bool = False  # Playwright 에뮬레이션일 뿐 실기기가 아님 — 리포트에 그렇게 표기한다


# 요구사항의 기본 해상도 목록. 높이는 흔한 기기 비율 기준(설정으로 바꿀 수 있음).
DEFAULT_VIEWPORTS = [
    Viewport(name="320", width=320, height=568, is_mobile=True),
    Viewport(name="360", width=360, height=800, is_mobile=True),
    Viewport(name="375", width=375, height=667, is_mobile=True),
    Viewport(name="390", width=390, height=844, is_mobile=True),
    Viewport(name="412", width=412, height=915, is_mobile=True),
    Viewport(name="768", width=768, height=1024),
    Viewport(name="1024", width=1024, height=768),
    Viewport(name="1280", width=1280, height=800),
    Viewport(name="1920", width=1920, height=1080),
]


class FigmaRef(_Strict):
    file_key: str
    node_id: str
    version: str | None = None


StepAction = Literal["goto", "click", "fill", "press", "select", "check", "uncheck", "wait_for", "wait",
                     "local_storage", "reload"]


class Step(_Strict):
    """화면 상태를 만드는 사용자 정의 단계(선언형). 사람이 적은 단계만 실행 — 자동 탐색·임의 클릭 없음.

    대상 지정은 하나만: selector / text(정확히 일치) / testid / role(+name). 대상은 정확히 1개여야 한다.
    """
    action: StepAction
    selector: str | None = None
    text: str | None = None
    testid: str | None = None
    role: str | None = None
    name: str | None = None
    value: str | None = None
    value_env: str | None = Field(default=None, pattern=r"^[A-Z_][A-Z0-9_]*$")  # 비밀 입력값은 환경변수 이름으로
    url: str | None = None
    key: str | None = None
    ms: int | None = Field(default=None, ge=0, le=10_000)
    items: dict[str, str] | None = None  # local_storage: 키→값(JSON 문자열 등)
    allow_state_change: bool = False  # 차단 단어가 있는 대상을 누를 때 명시적 허용(read_only=false일 때만 유효)

    @model_validator(mode="after")
    def _check(self):
        targets = [x for x in (self.selector, self.text, self.testid, self.role) if x]
        needs_target = self.action in ("click", "fill", "select", "check", "uncheck")
        if needs_target and len(targets) != 1:
            raise ValueError(f"{self.action}: selector/text/testid/role 중 정확히 하나가 필요합니다")
        if self.action == "wait_for" and len(targets) != 1:
            raise ValueError("wait_for: 기다릴 대상 하나가 필요합니다")
        if self.name and not self.role:
            raise ValueError("name은 role과 함께 씁니다")
        if self.action in ("fill", "select") and (self.value is None) == (self.value_env is None):
            raise ValueError(f"{self.action}: value 또는 value_env 중 하나만")
        if self.action == "goto" and not self.url:
            raise ValueError("goto: url이 필요합니다")
        if self.action == "press" and not self.key:
            raise ValueError("press: key가 필요합니다")
        if self.action == "wait" and self.ms is None:
            raise ValueError("wait: ms가 필요합니다")
        if self.action == "local_storage" and not self.items:
            raise ValueError("local_storage: items가 필요합니다")
        return self


class Screen(_Strict):
    id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    name: str
    url: str  # base_url 기준 상대 경로("/budget") 또는 허용 도메인 안의 절대 URL
    state: str | None = None  # 예: "empty", "error" — 기획서 문구가 어느 상태에서 보이는지 판정에 씀
    viewports: list[str] | None = None  # None이면 프로젝트 전체 viewport
    spec_refs: list[str] = Field(default_factory=list)  # 이 화면에서 검증할 기획서 절·문구 위치
    # 연결된 절의 따옴표 문구 중 이 화면(상태)에서 보여야 하는 것만 고를 때. 비우면 절의 문구 전부.
    # 기획서에 없는 문구를 적으면 NOT_APPLICABLE로 알려 줌(기획서 밖 기대값을 만들지 않음).
    spec_quotes: list[str] = Field(default_factory=list)
    figma: FigmaRef | None = None
    steps: list[Step] = Field(default_factory=list)  # 화면 상태 준비 단계(url 접속 후 순서대로)
    scenario: Path | None = None  # Python 시나리오 파일 — 안전 규칙을 강제할 수 없어 미지원(SKIPPED), steps 사용


class Tolerances(_Strict):
    position_px: float = Field(default=2.0, ge=0)
    size_px: float = Field(default=2.0, ge=0)
    font_size_px: float = Field(default=0.5, ge=0)
    color_delta_e: float = Field(default=2.0, ge=0)
    image_ratio: float = Field(default=0.02, ge=0, le=1)  # 원본 대비 표시 비율 허용 차이
    visual_pixel_threshold: int = Field(default=24, ge=0, le=255)  # 기준 화면 비교: 채널 차이가 이 이하면 같은 픽셀
    visual_min_area_px: float = Field(default=16.0, ge=0)  # 이보다 작은 바뀐 영역(CSS px²)은 잡음으로 무시


class Mask(_Strict):
    selector: str
    reason: str
    screens: list[str] | None = None  # None이면 모든 화면


class Auth(_Strict):
    """비밀값 자체는 받지 않는다 — 환경변수 이름 또는 Playwright storage_state 파일 경로만."""
    storage_state: Path | None = None
    username_env: str | None = Field(default=None, pattern=r"^[A-Z_][A-Z0-9_]*$")
    password_env: str | None = Field(default=None, pattern=r"^[A-Z_][A-Z0-9_]*$")
    login_url_contains: str | None = None  # 열린 주소에 이 글자가 있으면 로그인 화면으로 튕긴 것(세션 만료) → BLOCKED


DEFAULT_BLOCKED_ACTION_WORDS = [
    "결제", "주문", "구매", "삭제", "탈퇴", "로그아웃", "송금", "환불",
    "pay", "checkout", "order", "delete", "remove", "logout", "sign out", "unsubscribe",
]


class Safety(_Strict):
    allowed_domains: list[str] = Field(default_factory=list)  # 비우면 base_url 도메인만
    blocked_action_words: list[str] = Field(default_factory=lambda: list(DEFAULT_BLOCKED_ACTION_WORDS))
    read_only: bool = True
    max_pages: int = Field(default=50, gt=0, le=1000)
    max_depth: int = Field(default=2, ge=0, le=10)


class AIConfig(_Strict):
    enabled: bool = False
    provider: Literal["none", "mock", "gemini"] = "none"  # mock = 네트워크 없는 시험용
    model: str | None = None
    send_external: bool = False  # 외부 AI로 화면·기획서를 보내는 것 자체를 별도로 허용해야 함
    api_key_env: str = Field(default="GEMINI_API_KEY", pattern=r"^[A-Z_][A-Z0-9_]*$")  # 키 값이 아니라 환경변수 이름
    max_calls: int = Field(default=20, ge=1, le=500)  # 한 번 실행에서 부를 최대 횟수(비용 상한)
    est_cost_per_call_krw: float = Field(default=3.0, ge=0)  # 사전 추정용 — 2026-12-10 실측 1회 평균 1.7원(gemini-3.8-flash, 8회), 여유 두고 3원
    price_input_usd_per_mtok: float | None = None  # 실제 사용량으로 비용 계산(미설정이면 토큰 수만 기록)
    price_output_usd_per_mtok: float | None = None
    krw_per_usd: float = 1400.0

    @model_validator(mode="after")
    def _check(self):
        if self.enabled and self.provider == "none":
            raise ValueError("ai.enabled=true 인데 provider가 none 입니다")
        if self.enabled and self.provider != "mock" and not self.send_external:
            raise ValueError("ai.enabled=true 이려면 send_external=true 로 외부 전송을 명시적으로 허용해야 합니다")
        if self.enabled and self.provider == "gemini" and not self.model:
            raise ValueError("provider=gemini 이면 model을 지정해야 합니다(가격·결과가 모델마다 다름)")
        return self


class Sources(_Strict):
    spec_files: list[Path] = Field(default_factory=list)
    design_snapshot: Path | None = None  # Figma를 고정한 JSON(Phase 2)
    baseline_dir: Path | None = None  # 승인된 기준 화면(Phase 3)
    autotc_results: list[Path] = Field(default_factory=list)  # AutoTC 결과 JSON — 요구사항·TC 번호 연결(Phase 5)


class Checks(_Strict):
    # 정상 화면에서 오탐이 나는 규칙은 여기서 끈다(설계: 벤치마크에서 FAIL 나는 규칙은 기본 끔)
    disabled: list[str] = Field(default_factory=list)
    axe_disabled_rules: list[str] = Field(default_factory=list)  # 끌 axe 규칙 id(예: color-contrast) — 끈 이유는 설정 주석에


class ProjectConfig(_Strict):
    name: str
    base_url: str
    browsers: list[Browser] = Field(default_factory=lambda: ["chromium"], min_length=1)
    viewports: list[Viewport] = Field(default_factory=lambda: [v.model_copy() for v in DEFAULT_VIEWPORTS])
    screens: list[Screen] = Field(min_length=1)
    tolerances: Tolerances = Field(default_factory=Tolerances)
    checks: Checks = Field(default_factory=Checks)
    masks: list[Mask] = Field(default_factory=list)
    dictionary: list[str] = Field(default_factory=list)  # 고유명사·의도된 표현(오탈자 아님)
    auth: Auth | None = None
    safety: Safety = Field(default_factory=Safety)
    ai: AIConfig = Field(default_factory=AIConfig)
    sources: Sources = Field(default_factory=Sources)
    android_package: str | None = None  # collect-android: 이 앱이 아닌 화면(잠금화면·다른 앱)이 찍히면 BLOCKED
    android_dismiss_labels: list[str] = Field(default_factory=list)  # collect-android: 이 글자와 정확히 같은 팝업 버튼만 눌러 닫음(예: ['닫기'])
    android_pause_labels: list[str] = Field(default_factory=list)  # collect-android: 자동재생 멈춤 버튼 글자(예: ['일시정지']), 보이면 한 번 누름
    android_appium_url: str | None = None  # collect-android: 있으면 Appium으로 계층을 받음(화면이 안 멈춰도 됨, 예: http://127.0.0.1:4723)

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, v: str) -> str:
        p = urlparse(v)
        if p.scheme not in ("http", "https") or not p.hostname:
            raise ValueError(f"base_url은 http(s) 절대 URL이어야 합니다: {v!r}")
        return v.rstrip("/")

    @model_validator(mode="after")
    def _cross_checks(self):
        host = urlparse(self.base_url).hostname
        if not self.safety.allowed_domains:
            self.safety.allowed_domains = [host]
        if not _host_allowed(host, self.safety.allowed_domains):
            raise ValueError(f"base_url 도메인 {host!r}이 safety.allowed_domains에 없습니다")

        ids = [s.id for s in self.screens]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        if dup:
            raise ValueError(f"screens.id 중복: {dup}")

        vp_names = [v.name for v in self.viewports]
        if len(set(vp_names)) != len(vp_names):
            raise ValueError("viewports.name 중복")
        for s in self.screens:
            for name in s.viewports or []:
                if name not in vp_names:
                    raise ValueError(f"화면 {s.id!r}의 viewport {name!r}가 viewports에 없습니다")
            for st in s.steps:
                if st.action == "goto" and urlparse(st.url).hostname and                         not _host_allowed(urlparse(st.url).hostname, self.safety.allowed_domains):
                    raise ValueError(f"화면 {s.id!r}의 goto 단계 URL이 허용 도메인 밖입니다: {st.url}")
                if st.allow_state_change and self.safety.read_only:
                    raise ValueError(f"화면 {s.id!r}: allow_state_change는 safety.read_only=false일 때만 쓸 수 있습니다")
            url_host = urlparse(s.url).hostname
            if url_host and not _host_allowed(url_host, self.safety.allowed_domains):
                raise ValueError(f"화면 {s.id!r}의 URL 도메인 {url_host!r}이 허용 도메인 밖입니다")
        for m in self.masks:
            for sid in m.screens or []:
                if sid not in ids:
                    raise ValueError(f"mask {m.selector!r}가 없는 화면 {sid!r}를 가리킵니다")
        return self

    def screen_url(self, screen: Screen) -> str:
        if urlparse(screen.url).scheme:
            return screen.url
        return self.base_url + "/" + screen.url.lstrip("/")


def _host_allowed(host: str, allowed: list[str]) -> bool:
    """정확히 같거나 허용 도메인의 하위 도메인이면 허용. "*.example.com" 표기도 받음."""
    host = host.lower()
    for d in allowed:
        d = d.lower().removeprefix("*.")
        if host == d or host.endswith("." + d):
            return True
    return False


def load_config(path: str | Path) -> ProjectConfig:
    path = Path(path)
    with path.open(encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    config = ProjectConfig.model_validate(data)
    # 상대 경로는 설정 파일 위치 기준으로 푼다(어디서 실행해도 같은 결과)
    base = path.parent
    src = config.sources
    src.spec_files = [p if p.is_absolute() else base / p for p in src.spec_files]
    src.autotc_results = [p if p.is_absolute() else base / p for p in src.autotc_results]
    for attr in ("design_snapshot", "baseline_dir"):
        p = getattr(src, attr)
        if p is not None and not p.is_absolute():
            setattr(src, attr, base / p)
    if config.auth and config.auth.storage_state and not config.auth.storage_state.is_absolute():
        config.auth.storage_state = base / config.auth.storage_state
    for s in config.screens:
        if s.scenario and not s.scenario.is_absolute():
            s.scenario = base / s.scenario
    return config
