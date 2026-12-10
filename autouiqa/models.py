"""수집 결과 데이터 모델 (Phase 1-2, 2026-12-10). JSON으로 저장·로드되고, 검사(Phase 1-3)는 이것만 읽는다."""

from typing import Literal

from pydantic import BaseModel, Field

CaptureStatus = Literal["OK", "FAILED", "SKIPPED", "BLOCKED"]
CheckStatus = Literal["PASS", "FAIL", "REVIEW_REQUIRED", "NOT_APPLICABLE", "SKIPPED", "BLOCKED", "SOURCE_CONFLICT"]
EvidenceType = Literal["SPECIFICATION", "DESIGN", "BASELINE", "RULE", "AI_SUGGESTED"]


class BBox(BaseModel):
    x: float
    y: float
    width: float
    height: float


class ImageInfo(BaseModel):
    src: str | None = None
    has_alt_attr: bool
    alt: str | None = None
    complete: bool
    natural_width: int
    natural_height: int


class FormInfo(BaseModel):
    type: str | None = None
    placeholder: str | None = None
    disabled: bool = False
    checked: bool | None = None
    value_length: int | None = None


class Element(BaseModel):
    idx: int
    tag: str
    role: str | None = None
    name: str | None = None
    text: str = ""
    double_space: bool = False
    full_text: str | None = None  # 자식 요소까지 포함한 렌더링 글자(자기 글자와 다를 때만)
    testid: str | None = None
    id: str | None = None
    selector: str
    bbox: BBox
    visible: bool
    scroll: dict[str, float]
    styles: dict[str, str]
    image: ImageInfo | None = None
    form: FormInfo | None = None
    text_rects: list[BBox] = Field(default_factory=list)  # 자기 글자가 그려진 줄 영역(Phase 3-2)
    fixed: bool = False  # 자신·조상이 fixed/sticky
    inline_in_text: bool = False  # 문장 속 링크·버튼(터치 영역 예외)
    clipped: bool = False  # 네이티브: 화면 위·아래 끝에 걸려 일부만 보이는 요소(스크롤로 잘림) — 크기 검사 제외


class AxeNode(BaseModel):
    target: str  # CSS 선택자(iframe 안이면 " >>> "로 이음)
    html: str = ""  # 마스킹·200자
    summary: str | None = None  # axe가 적은 실패 이유(한국어)
    bbox: BBox | None = None


class AxeRule(BaseModel):
    id: str
    impact: str | None = None  # minor / moderate / serious / critical
    help: str
    help_url: str | None = None
    tags: list[str] = Field(default_factory=list)
    total_nodes: int = 0
    nodes: list[AxeNode] = Field(default_factory=list)


class AxeResult(BaseModel):
    """axe-core 결과(Phase 3-3). error가 있으면 실행 못 한 것."""
    version: str | None = None
    violations: list[AxeRule] = Field(default_factory=list)
    incomplete: list[AxeRule] = Field(default_factory=list)  # axe도 확정 못 한 항목
    error: str | None = None


class DocumentMetrics(BaseModel):
    scroll_width: float
    scroll_height: float
    client_width: float
    inner_width: float
    inner_height: float
    device_pixel_ratio: float


class ConsoleMessage(BaseModel):
    type: str
    text: str
    location: str | None = None


class NetworkIssue(BaseModel):
    url: str
    kind: Literal["failed", "http_error", "blocked"]
    status: int | None = None
    resource_type: str | None = None
    detail: str | None = None


class StepLog(BaseModel):
    index: int
    action: str
    target: str
    status: Literal["OK", "FAILED", "BLOCKED"]
    detail: str | None = None


class ViewportInfo(BaseModel):
    name: str
    width: int
    height: int
    device_scale_factor: float
    is_mobile: bool


class Capture(BaseModel):
    """화면 1개 × 브라우저 1개 × viewport 1개의 수집 결과."""
    screen_id: str
    screen_name: str
    state: str | None = None
    url: str
    final_url: str | None = None
    http_status: int | None = None
    browser: str
    browser_version: str | None = None
    platform: str
    emulated: bool = Field(description="Playwright 에뮬레이션(실제 Safari·실기기 아님) 여부 — 항상 True")
    viewport: ViewportInfo
    status: CaptureStatus
    reason: str | None = None
    screenshot: str | None = None  # run 폴더 기준 상대 경로
    screenshot_sha256: str | None = None
    masked_selectors: list[str] = Field(default_factory=list)  # 촬영 시 가린 영역(설정의 masks)
    masked_regions: list[BBox] = Field(default_factory=list)  # 가린 영역의 위치 — 검사도 이 안은 건너뜀
    title: str | None = None
    lang: str | None = None
    document: DocumentMetrics | None = None
    elements: list[Element] = Field(default_factory=list)
    steps: list[StepLog] = Field(default_factory=list)  # 상태 준비 단계 실행 기록
    console: list[ConsoleMessage] = Field(default_factory=list)
    page_errors: list[str] = Field(default_factory=list)
    network: list[NetworkIssue] = Field(default_factory=list)
    started_at: str
    duration_sec: float
    axe: AxeResult | None = None  # 접근성 자동 검사 결과(꺼져 있으면 없음)
    shared_from: str | None = None  # 같은 페이지를 먼저 수집한 capture(상대 경로) — 페이지 단위 검사는 그쪽에서만


class RunManifest(BaseModel):
    run_id: str
    project: str
    config_sha256: str
    tool_version: str
    started_at: str
    duration_sec: float
    captures: list[str]  # capture JSON 상대 경로
    counts: dict[str, int]
    shared: dict[str, str] = Field(default_factory=dict)  # 공유 capture → 먼저 수집한 capture
    page_loads: int | None = None  # 실제로 페이지를 연 횟수


class Evidence(BaseModel):
    type: EvidenceType
    ref: str  # 규칙 id, 기획서 파일#절, 스크린샷 경로 등
    quote: str | None = None


class CheckResult(BaseModel):
    check_id: str  # 예: TEXT-TRUNCATION
    rule: str  # 사람이 읽는 규칙 설명
    status: CheckStatus
    severity: Literal["high", "medium", "low"] = "medium"
    confidence: Literal["high", "medium", "low"] = "high"
    screen_id: str
    browser: str
    viewport: str
    capture: str  # capture JSON 상대 경로
    expected: str | None = None
    actual: str | None = None
    selector: str | None = None
    bbox: BBox | None = None
    message: str
    evidence: list[Evidence] = Field(default_factory=list)
    fingerprint: str  # 같은 결함을 브라우저·viewport 간에 묶는 키(check_id+화면+대상+기대값)
    requirement_ids: list[str] = Field(default_factory=list)  # AutoTC 요구사항(기획서 ID/REQ-n) — Phase 5
    tc_ids: list[str] = Field(default_factory=list)  # 그 요구사항을 참조하는 AutoTC TC


class CheckReport(BaseModel):
    run_id: str
    config_sha256: str
    config_matches_run: bool
    tool_version: str
    created_at: str
    disabled_checks: list[str]
    counts: dict[str, int]
    results: list[CheckResult]
    traceability: list[dict] = Field(default_factory=list)  # AutoTC 요구사항별 화면 문구 검증 결과(연동 시)
    ai_usage: dict | None = None  # AI 보조를 돌렸으면 호출 수·토큰·비용(Phase 4)
