"""CCv2 drag-and-drop and click-to-swap Jumbling board matching left and right columns."""

from __future__ import annotations

from typing import Any

import streamlit as st

_JUMBLE_HTML = """
<div class="jb-shell">
  <div class="jb-rows" id="rows"></div>
  <div class="jb-hint" id="hint">Drag any right card (or click two cards) to reorder and match the left</div>
</div>
"""

_JUMBLE_CSS = """
.jb-shell {
  font-family: var(--st-font, sans-serif);
  color: var(--st-text-color, #1f2937);
}
.jb-rows {
  display: flex;
  flex-direction: column;
  gap: 0.55rem;
}
.jb-row {
  display: grid;
  grid-template-columns: 1.08fr 0.92fr;
  gap: 0.75rem;
  align-items: stretch;
}
.jb-card {
  display: flex;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 0.65rem 0.85rem;
  min-height: 2.85rem;
  border-radius: 0.55rem;
  background: var(--st-background-color, #ffffff);
  border: 1px solid var(--st-border-color, rgba(128, 128, 128, 0.22));
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
  font-size: 0.86rem;
  line-height: 1.35;
  overflow-wrap: anywhere;
  box-sizing: border-box;
}
.jb-left {
  color: var(--st-primary-color, #5b4bdb);
  font-weight: 500;
}
.jb-right {
  color: var(--st-primary-color, #5b4bdb);
  font-weight: 600;
  cursor: grab;
  user-select: none;
  transition: border-color 0.14s ease, transform 0.12s ease, background-color 0.14s ease;
}
.jb-right:hover {
  border-color: var(--st-primary-color, #5b4bdb);
}
.jb-right.is-dragging {
  opacity: 0.45;
}
.jb-right.is-over {
  border: 2px dashed var(--st-primary-color, #5b4bdb);
  background: var(--st-secondary-background-color, #f4f4f5);
}
.jb-right.is-selected {
  border: 2px solid var(--st-primary-color, #5b4bdb);
  background: var(--st-secondary-background-color, #f4f4f5);
}
.jb-hint {
  margin-top: 0.45rem;
  font-size: 0.78rem;
  opacity: 0.72;
}
"""

_JUMBLE_JS = """
export default function (component) {
  const { data, parentElement, setStateValue } = component;
  const rowsEl = parentElement.querySelector("#rows");
  if (!rowsEl) return;

  const leftItems = Array.isArray(data?.left_items) ? data.left_items.map(String) : [];
  let rightItems = Array.isArray(data?.right_items) ? data.right_items.map(String) : [];
  let dragIdx = null;
  let pickedIdx = null;

  const commitOrder = (nextOrder) => {
    rightItems = nextOrder;
    pickedIdx = null;
    dragIdx = null;
    renderRows();
    setStateValue("order", nextOrder);
  };

  const renderRows = () => {
    const nodes = [];
    const total = Math.max(leftItems.length, rightItems.length);
    for (let i = 0; i < total; i++) {
      const row = document.createElement("div");
      row.className = "jb-row";

      const leftCard = document.createElement("div");
      leftCard.className = "jb-card jb-left";
      leftCard.textContent = leftItems[i] ?? "";

      const rightCard = document.createElement("div");
      rightCard.className = "jb-card jb-right" + (pickedIdx === i ? " is-selected" : "");
      rightCard.textContent = rightItems[i] ?? "";
      rightCard.setAttribute("draggable", "true");
      rightCard.setAttribute("role", "button");
      rightCard.setAttribute("tabindex", "0");
      rightCard.dataset.idx = String(i);

      rightCard.ondragstart = (e) => {
        dragIdx = i;
        rightCard.classList.add("is-dragging");
        if (e.dataTransfer) {
          e.dataTransfer.effectAllowed = "move";
          e.dataTransfer.setData("text/plain", String(i));
        }
      };

      rightCard.ondragend = () => {
        dragIdx = null;
        rowsEl.querySelectorAll(".jb-right").forEach((el) => {
          el.classList.remove("is-dragging", "is-over");
        });
      };

      rightCard.ondragover = (e) => {
        e.preventDefault();
        if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
        if (dragIdx !== null && dragIdx !== i) {
          rightCard.classList.add("is-over");
        }
      };

      rightCard.ondragleave = () => {
        rightCard.classList.remove("is-over");
      };

      rightCard.ondrop = (e) => {
        e.preventDefault();
        rightCard.classList.remove("is-over");
        const from = dragIdx !== null ? dragIdx : Number(e.dataTransfer?.getData("text/plain"));
        if (!Number.isInteger(from) || from < 0 || from >= rightItems.length || from === i) return;
        const nextOrder = rightItems.slice();
        const [moved] = nextOrder.splice(from, 1);
        nextOrder.splice(i, 0, moved);
        commitOrder(nextOrder);
      };

      rightCard.onclick = () => {
        if (pickedIdx === null) {
          pickedIdx = i;
          renderRows();
          return;
        }
        if (pickedIdx === i) {
          pickedIdx = null;
          renderRows();
          return;
        }
        const nextOrder = rightItems.slice();
        const tmp = nextOrder[pickedIdx];
        nextOrder[pickedIdx] = nextOrder[i];
        nextOrder[i] = tmp;
        commitOrder(nextOrder);
      };

      row.appendChild(leftCard);
      row.appendChild(rightCard);
      nodes.push(row);
    }
    rowsEl.replaceChildren(...nodes);
  };

  renderRows();
}
"""

_JUMBLE_COMPONENT = st.components.v2.component(
    "jumble_match_board",
    html=_JUMBLE_HTML,
    css=_JUMBLE_CSS,
    js=_JUMBLE_JS,
)


def jumble_match_board(
    left_items: list[str],
    right_items: list[str],
    *,
    key: str,
) -> list[str]:
    """Render side-by-side cards with drag-and-drop and click-to-swap on the right column."""
    comp_state = st.session_state.get(key)
    existing_order = (
        comp_state.get("order")
        if isinstance(comp_state, dict) and isinstance(comp_state.get("order"), list)
        else None
    )
    current_right = (
        [str(x) for x in existing_order]
        if existing_order is not None and len(existing_order) == len(right_items)
        else [str(x) for x in right_items]
    )
    res: Any = _JUMBLE_COMPONENT(
        key=key,
        data={"left_items": [str(x) for x in left_items], "right_items": current_right},
        on_order_change=lambda: None,
    )
    res_order = getattr(res, "order", None)
    if isinstance(res_order, list) and len(res_order) == len(right_items):
        return [str(x) for x in res_order]
    return current_right
