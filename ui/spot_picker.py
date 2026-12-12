"""CCv2 interactive square-box abnormality picker for Abnormality questions."""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path
from typing import Any

import streamlit as st

_SPOT_HTML = """
<div class="spot-shell">
  <div class="spot-stage" id="stage">
    <img id="img" alt="Abnormality target image" draggable="false" />
    <div class="spot-target" id="target" hidden style="display:none;"></div>
    <div class="spot-pin" id="pin" hidden style="display:none;"></div>
  </div>
  <div class="spot-hint" id="hint">Click on the image to place the abnormality box</div>
</div>
"""

_SPOT_CSS = """
.spot-shell {
  font-family: var(--st-font, sans-serif);
  color: var(--st-text-color, #1f1a14);
}
.spot-stage {
  position: relative;
  display: inline-block;
  max-width: 100%;
  border-radius: 0.75rem;
  overflow: hidden;
  cursor: crosshair;
  border: 1px solid var(--st-border-color, rgba(128, 128, 128, 0.25));
  user-select: none;
}
.spot-stage img {
  display: block;
  max-width: 100%;
  max-height: 280px;
  width: auto;
  height: auto;
  pointer-events: none;
}
.spot-pin[hidden],
.spot-target[hidden] {
  display: none !important;
}
.spot-pin {
  position: absolute;
  width: 11%;
  min-width: 28px;
  max-width: 42px;
  aspect-ratio: 1 / 1;
  border-radius: 2px;
  background: rgba(239, 68, 68, 0.08);
  border: 2px solid #ef4444;
  transform: translate(-50%, -50%);
  pointer-events: none;
  box-sizing: border-box;
}
.spot-target {
  position: absolute;
  border-radius: 2px;
  border: 2px solid #22c55e;
  background: rgba(34, 197, 94, 0.14);
  transform: translate(-50%, -50%);
  pointer-events: none;
  box-sizing: border-box;
}
.spot-hint {
  margin-top: 0.35rem;
  font-size: 0.8rem;
  opacity: 0.78;
  text-align: center;
}
"""

_SPOT_JS = """
export default function (component) {
  const { data, parentElement, setStateValue } = component;
  const stage = parentElement.querySelector("#stage");
  const img = parentElement.querySelector("#img");
  const pin = parentElement.querySelector("#pin");
  const target = parentElement.querySelector("#target");
  const hint = parentElement.querySelector("#hint");
  if (!stage || !img || !pin || !target || !hint) return;

  if (data && data.image_url && img.getAttribute("src") !== data.image_url) {
    img.setAttribute("src", data.image_url);
  }

  const placePin = (pt) => {
    if (pt && typeof pt.x_pct === "number" && typeof pt.y_pct === "number") {
      pin.style.left = `${pt.x_pct}%`;
      pin.style.top = `${pt.y_pct}%`;
      pin.hidden = false;
      pin.style.display = "block";
      hint.textContent = "Abnormality box placed — click Submit to check";
    } else {
      pin.hidden = true;
      pin.style.display = "none";
      hint.textContent = "Click on the image to place the abnormality box";
    }
  };

  placePin(data ? data.point : null);

  const tgt = data ? data.target : null;
  if (tgt && typeof tgt.x_pct === "number" && typeof tgt.y_pct === "number") {
    const r = typeof tgt.radius_pct === "number" ? tgt.radius_pct : 6.5;
    const boxPct = Math.min(16, Math.max(10, r * 1.6));
    target.style.left = `${tgt.x_pct}%`;
    target.style.top = `${tgt.y_pct}%`;
    target.style.width = `${boxPct}%`;
    target.style.aspectRatio = "1 / 1";
    target.hidden = false;
    target.style.display = "block";
  } else {
    target.hidden = true;
    target.style.display = "none";
  }

  stage.onclick = (e) => {
    const rect = img.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const rawX = ((e.clientX - rect.left) / rect.width) * 100;
    const rawY = ((e.clientY - rect.top) / rect.height) * 100;
    const xPct = Math.round(Math.max(0, Math.min(100, rawX)) * 10) / 10;
    const yPct = Math.round(Math.max(0, Math.min(100, rawY)) * 10) / 10;
    const nextPt = { x_pct: xPct, y_pct: yPct };
    placePin(nextPt);
    setStateValue("point", nextPt);
  };
}
"""

_SPOT_COMPONENT = st.components.v2.component(
    "spot_image_picker",
    html=_SPOT_HTML,
    css=_SPOT_CSS,
    js=_SPOT_JS,
)


@st.cache_data(ttl=600, max_entries=64, show_spinner=False)
def _image_to_data_url(path_str: str, mtime: float) -> str:
    del mtime
    p = Path(path_str)
    mime = mimetypes.guess_type(p.name)[0] or "image/png"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def spot_image_picker(
    image_path: str,
    *,
    key: str,
    point: dict[str, float] | None = None,
    target: dict[str, float] | None = None,
) -> dict[str, float] | None:
    """Render an interactive image that captures normalized (x_pct, y_pct) clicks."""
    p = Path(image_path)
    if not p.exists():
        return point
    data_url = _image_to_data_url(str(p), p.stat().st_mtime)
    comp_state = st.session_state.get(key)
    current_pt = (
        comp_state.get("point")
        if isinstance(comp_state, dict) and isinstance(comp_state.get("point"), dict)
        else point
    )
    res = _SPOT_COMPONENT(
        key=key,
        data={"image_url": data_url, "point": current_pt, "target": target},
        on_point_change=lambda: None,
    )
    res_point = getattr(res, "point", None)
    return res_point if isinstance(res_point, dict) else current_pt
