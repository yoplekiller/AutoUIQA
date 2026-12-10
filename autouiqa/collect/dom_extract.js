// 화면의 DOM 요소 정보를 뽑는다 (Phase 1-2, 2026-12-10). page.evaluate로 실행 — 페이지를 바꾸지 않는다.
// 검사(Phase 1-3)가 브라우저 없이 이 JSON만으로 돌 수 있게, 판정에 필요한 값만 숫자·문자열로 남긴다.
() => {
  const STYLE_KEYS = [
    "display", "visibility", "opacity", "position", "zIndex",
    "fontFamily", "fontSize", "fontWeight", "lineHeight", "letterSpacing",
    "color", "backgroundColor", "borderTopColor", "borderTopWidth", "borderTopLeftRadius",
    "overflow", "overflowX", "overflowY", "textOverflow", "whiteSpace", "objectFit",
    "paddingTop", "paddingRight", "paddingBottom", "paddingLeft", "textAlign",
  ];
  const IMPLICIT_ROLE = {
    A: "link", BUTTON: "button", IMG: "img", H1: "heading", H2: "heading", H3: "heading",
    H4: "heading", H5: "heading", H6: "heading", NAV: "navigation", MAIN: "main",
    HEADER: "banner", FOOTER: "contentinfo", UL: "list", OL: "list", LI: "listitem",
    TEXTAREA: "textbox", SELECT: "combobox", DIALOG: "dialog", FORM: "form", TABLE: "table",
  };
  const INPUT_ROLE = { checkbox: "checkbox", radio: "radio", button: "button", submit: "button",
    range: "slider", search: "searchbox" };
  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "META", "LINK", "HEAD", "TITLE", "BR"]);
  const INTERESTING = new Set(["IMG", "INPUT", "BUTTON", "A", "SELECT", "TEXTAREA", "SVG", "VIDEO", "CANVAS", "IFRAME"]);

  const ownText = (el) => Array.from(el.childNodes)
    .filter((n) => n.nodeType === Node.TEXT_NODE)
    .map((n) => n.textContent).join("").replace(/\s+/g, " ").trim();

  // 화면에 실제로 보이는 연속 공백(nbsp 또는 white-space: pre 계열일 때만 — 일반 공백은 브라우저가 합침)
  const visibleDoubleSpace = (el, ws) => {
    const raw = Array.from(el.childNodes).filter((n) => n.nodeType === Node.TEXT_NODE)
      .map((n) => n.textContent).join("").trim();
    if (!raw) return false;
    if (ws.startsWith("pre") || ws === "break-spaces") return / {2,}/.test(raw.replace(/\n\s*/g, "\n"));
    return /\u00a0[ \u00a0]|[ \u00a0]\u00a0/.test(raw);
  };

  const cssPath = (el) => {
    if (el.id) return `#${CSS.escape(el.id)}`;
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1 && cur !== document.documentElement && parts.length < 6) {
      if (cur.id) { parts.unshift(`#${CSS.escape(cur.id)}`); break; }
      const tag = cur.tagName.toLowerCase();
      const sibs = cur.parentElement ? Array.from(cur.parentElement.children).filter((c) => c.tagName === cur.tagName) : [];
      parts.unshift(sibs.length > 1 ? `${tag}:nth-of-type(${sibs.indexOf(cur) + 1})` : tag);
      cur = cur.parentElement;
    }
    return parts.join(" > ");
  };

  const roleOf = (el) => {
    const explicit = el.getAttribute("role");
    if (explicit) return explicit;
    if (el.tagName === "INPUT") return INPUT_ROLE[(el.type || "text").toLowerCase()] || "textbox";
    return IMPLICIT_ROLE[el.tagName] || null;
  };

  const nameOf = (el, text) => {
    const labelled = el.getAttribute("aria-labelledby");
    if (labelled) {
      const t = labelled.split(/\s+/).map((id) => document.getElementById(id)?.textContent || "").join(" ").trim();
      if (t) return t;
    }
    const aria = el.getAttribute("aria-label");
    if (aria) return aria.trim();
    if (el.tagName === "IMG") return el.getAttribute("alt");
    if (["INPUT", "SELECT", "TEXTAREA"].includes(el.tagName)) {
      if (el.id) {
        const lab = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lab) return lab.textContent.trim();
      }
      const wrap = el.closest("label");
      if (wrap) return wrap.textContent.trim();
      return el.getAttribute("placeholder") || el.getAttribute("title") || null;
    }
    if (["BUTTON", "A"].includes(el.tagName) || roleOf(el) === "button") {
      return (el.textContent || "").replace(/\s+/g, " ").trim() || el.getAttribute("title") || null;
    }
    return el.getAttribute("title") || null;
  };

  const sx = window.scrollX, sy = window.scrollY;

  // 자기 글자가 실제로 그려진 줄 영역(요소 박스보다 정확 — 줄 간격·여백 제외). 겹침 검사(Phase 3-2)용, 20줄까지
  const textRects = (el) => {
    const rects = [];
    for (const n of el.childNodes) {
      if (n.nodeType !== Node.TEXT_NODE || !n.textContent.trim()) continue;
      const rg = document.createRange();
      rg.selectNodeContents(n);
      for (const r of rg.getClientRects()) {
        if (r.width > 0 && r.height > 0) rects.push({ x: r.left + sx, y: r.top + sy, width: r.width, height: r.height });
        if (rects.length >= 20) return rects;
      }
    }
    return rects;
  };
  // 자신이나 조상이 fixed·sticky면 전체 스크린샷에서 다른 내용 위에 겹쳐 보이는 게 정상
  const inFixed = (el) => {
    for (let p = el; p && p !== document.body; p = p.parentElement) {
      const pos = getComputedStyle(p).position;
      if (pos === "fixed" || pos === "sticky") return true;
    }
    return false;
  };
  const CLICKABLE = new Set(["A", "BUTTON", "INPUT", "SELECT", "TEXTAREA"]);
  // 문장 속 링크(WCAG 2.5.8 예외): inline이고 부모 글자가 자기 글자보다 김
  const inlineInText = (el, cs) => cs.display === "inline" && !!el.parentElement &&
    (el.parentElement.innerText || "").trim().length > (el.innerText || "").trim().length + 1;

  const out = [];
  const all = document.body ? document.body.querySelectorAll("*") : [];
  for (const el of all) {
    if (SKIP.has(el.tagName)) continue;
    const text = ownText(el);
    const testid = el.getAttribute("data-testid");
    if (!text && !testid && !INTERESTING.has(el.tagName) && !el.getAttribute("role") && !el.getAttribute("aria-label")) continue;
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    const styles = {};
    for (const k of STYLE_KEYS) styles[k] = cs[k];
    const item = {
      idx: out.length,
      tag: el.tagName.toLowerCase(),
      role: roleOf(el),
      name: nameOf(el, text),
      text,
      double_space: visibleDoubleSpace(el, cs.whiteSpace),
      // 자식 요소에 글자가 나뉜 경우("오늘 <b>누가</b> 먹었나요") 대조용 — 렌더링된 글자(innerText), 300자까지만
      full_text: el.children.length && text !== (el.innerText || "").replace(/\s+/g, " ").trim()
        ? ((el.innerText || "").replace(/\s+/g, " ").trim().slice(0, 300) || null) : null,
      testid,
      id: el.id || null,
      selector: cssPath(el),
      bbox: { x: r.left + sx, y: r.top + sy, width: r.width, height: r.height },
      visible: r.width > 0 && r.height > 0 && cs.visibility !== "hidden" && cs.display !== "none" && parseFloat(cs.opacity) > 0,
      scroll: { scrollWidth: el.scrollWidth, clientWidth: el.clientWidth, scrollHeight: el.scrollHeight, clientHeight: el.clientHeight },
      styles,
      text_rects: text ? textRects(el) : [],
      fixed: inFixed(el),
      inline_in_text: CLICKABLE.has(el.tagName) ? inlineInText(el, cs) : false,
    };
    if (el.tagName === "IMG") {
      item.image = {
        src: el.currentSrc || el.getAttribute("src"),
        has_alt_attr: el.hasAttribute("alt"),
        alt: el.getAttribute("alt"),
        complete: el.complete,
        natural_width: el.naturalWidth,
        natural_height: el.naturalHeight,
      };
    }
    if (["INPUT", "SELECT", "TEXTAREA", "BUTTON"].includes(el.tagName)) {
      item.form = {
        type: el.getAttribute("type"),
        placeholder: el.getAttribute("placeholder"),
        disabled: !!el.disabled,
        checked: el.type === "checkbox" || el.type === "radio" ? !!el.checked : null,
        value_length: typeof el.value === "string" ? el.value.length : null, // 값 자체는 남기지 않음(개인정보)
      };
    }
    out.push(item);
  }
  const de = document.documentElement;
  return {
    title: document.title,
    lang: de.getAttribute("lang"),
    document: {
      scroll_width: de.scrollWidth, scroll_height: de.scrollHeight,
      client_width: de.clientWidth, inner_width: window.innerWidth, inner_height: window.innerHeight,
      device_pixel_ratio: window.devicePixelRatio,
    },
    elements: out,
  };
}
