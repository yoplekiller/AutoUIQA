"""수집 결과 데이터 모델 (Phase 1-2, 2026-12-10). JSON으로 저장·로드되고, 검사(Phase 1-3)는 이것만 읽는다."""

from typing import Literal

from pydantic import BaseModel, Field

CaptureStatus = Literal["OK", "FAILED", "SKIPPED", "BLOCKED"]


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
    testid: str | None = None
    id: str | None = None
    selector: str
    bbox: BBox
    visible: bool
    scroll: dict[str, float]
    styles: dict[str, str]
    image: ImageInfo | None = None
    form: FormInfo | None = None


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
    title: str | None = None
    lang: str | None = None
    document: DocumentMetrics | None = None
    elements: list[Element] = Field(default_factory=list)
    console: list[ConsoleMessage] = Field(default_factory=list)
    page_errors: list[str] = Field(default_factory=list)
    network: list[NetworkIssue] = Field(default_factory=list)
    started_at: str
    duration_sec: float


class RunManifest(BaseModel):
    run_id: str
    project: str
    config_sha256: str
    tool_version: str
    started_at: str
    duration_sec: float
    captures: list[str]  # capture JSON 상대 경로
    counts: dict[str, int]
