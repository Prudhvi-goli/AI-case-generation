"""Native Streamlit UI components, badge helpers, and drawer/preview layout styles."""

from __future__ import annotations

from typing import Any

import streamlit as st

VIEWPORT_LOCK_CSS = """
<style id="studio-viewport-lock">
.st-key-dev_bar_trigger {
    position: fixed !important;
    top: 0.45rem !important;
    right: 9.25rem !important;
    width: auto !important;
    z-index: 999992 !important;
    margin: 0 !important;
}
div:has(> .st-key-dev_bar_trigger) {
    height: 0 !important;
    min-height: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
    overflow: visible !important;
    flex: 0 0 0 !important;
}
[role="dialog"]:has(.st-key-drawer_composer) {
    display: flex !important;
    flex-direction: column !important;
    height: 100% !important;
    max-height: 100% !important;
    min-height: 0 !important;
    overflow: hidden !important;
}
[role="dialog"]:has(.st-key-drawer_composer) > div:has(.st-key-drawer_composer) {
    display: flex !important;
    flex-direction: column !important;
    flex: 1 1 0% !important;
    min-height: 0 !important;
    height: auto !important;
    overflow: hidden !important;
    padding-top: 0.25rem !important;
    padding-bottom: 0.75rem !important;
}
[role="dialog"]:has(.st-key-drawer_composer) > div:has(.st-key-drawer_composer) div:has(.st-key-chat_pane):has(.st-key-drawer_composer) {
    display: flex !important;
    flex-direction: column !important;
    flex: 1 1 0% !important;
    min-height: 0 !important;
    height: 100% !important;
    max-height: 100% !important;
    overflow: hidden !important;
    gap: 0.35rem !important;
}
[role="dialog"]:has(.st-key-drawer_composer) [data-testid="stDialogContentEndPad"] {
    display: none !important;
    height: 0 !important;
    flex: 0 0 0 !important;
}
.st-key-chat_pane {
    overflow-y: auto !important;
    overflow-x: hidden !important;
    scrollbar-gutter: stable !important;
    padding-top: 0.85rem !important;
    padding-bottom: 1.25rem !important;
    -webkit-mask-image: linear-gradient(to bottom, transparent 0%, black 22px, black calc(100% - 22px), transparent 100%);
    mask-image: linear-gradient(to bottom, transparent 0%, black 22px, black calc(100% - 22px), transparent 100%);
}
[role="dialog"]:has(.st-key-drawer_composer) div:has(.st-key-chat_pane):not(:has(.st-key-drawer_composer)):not(.st-key-chat_pane) {
    flex: 1 1 0% !important;
    min-height: 0 !important;
    height: 100% !important;
    max-height: 100% !important;
    overflow: hidden !important;
    display: flex !important;
    flex-direction: column !important;
}
[role="dialog"]:has(.st-key-drawer_composer) .st-key-chat_pane {
    flex: 1 1 0% !important;
    min-height: 0 !important;
    height: 100% !important;
    max-height: 100% !important;
}
[role="dialog"]:has(.st-key-drawer_composer) div:has(.st-key-drawer_composer):not(:has(.st-key-chat_pane)):not(.st-key-drawer_composer),
[role="dialog"]:has(.st-key-drawer_composer) .st-key-drawer_composer {
    flex: 0 0 auto !important;
    height: auto !important;
    margin-top: auto !important;
}
.st-key-chat_pane .stChatMessage > div:first-child:not([data-testid="stChatMessageContent"]) {
    display: none !important;
}
.st-key-chat_pane .stElementContainer:has([data-scroll-token]) {
    height: 0 !important;
    min-height: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
    overflow: hidden !important;
}
.st-key-chat_pane .stChatMessage {
    background: transparent !important;
    border: none !important;
    gap: 0 !important;
}
.st-key-chat_pane .stChatMessage:has([aria-label="Chat message from user"]) {
    justify-content: flex-end !important;
    padding: 0.25rem 0 !important;
}
.st-key-chat_pane .stChatMessage:has([aria-label="Chat message from user"]) > [data-testid="stChatMessageContent"] {
    flex: 0 1 auto !important;
    width: fit-content !important;
    max-width: 78% !important;
    margin: 0 0 0 auto !important;
    padding: 0.65rem 1rem !important;
    border-radius: 1.15rem 1.15rem 0.25rem 1.15rem !important;
    background-color: rgba(91, 75, 219, 0.14) !important;
    background-color: color-mix(in srgb, var(--primary-color, #5B4BDB) 14%, transparent) !important;
    border: 1px solid rgba(91, 75, 219, 0.28) !important;
    border-color: color-mix(in srgb, var(--primary-color, #5B4BDB) 28%, transparent) !important;
}
.st-key-chat_pane .stChatMessage:has([aria-label="Chat message from user"]) > [data-testid="stChatMessageContent"] > .stVerticalBlock,
.st-key-chat_pane .stChatMessage:has([aria-label="Chat message from user"]) > [data-testid="stChatMessageContent"] .stElementContainer,
.st-key-chat_pane .stChatMessage:has([aria-label="Chat message from user"]) > [data-testid="stChatMessageContent"] .stMarkdown {
    width: fit-content !important;
    max-width: 100% !important;
}
.st-key-chat_pane .stChatMessage:has([aria-label="Chat message from assistant"]) {
    justify-content: flex-start !important;
    padding: 0.3rem 0 !important;
}
.st-key-chat_pane .stChatMessage:has([aria-label="Chat message from assistant"]) > [data-testid="stChatMessageContent"] {
    flex: 1 1 100% !important;
    max-width: 100% !important;
    margin: 0 !important;
    background: transparent !important;
    border: none !important;
    padding: 0.1rem 0.2rem !important;
}
.st-key-case_preview_page {
    max-width: 1120px !important;
    margin: 0 auto !important;
}
.st-key-preview_header_card,
.st-key-preview_slide_card {
    border-radius: 1rem !important;
}
.st-key-preview_header_card {
    padding: 0.65rem 1.1rem !important;
}
.st-key-preview_header_card [data-testid="stColumn"] {
    min-width: 0 !important;
    overflow: hidden !important;
}
.st-key-preview_header_card h1,
.st-key-preview_header_card h2,
.st-key-preview_header_card h3,
.st-key-preview_header_card h4,
.st-key-preview_header_card [data-testid="stMarkdownContainer"] p {
    margin-top: 0 !important;
    margin-bottom: 0 !important;
    line-height: 1.32 !important;
    overflow-wrap: anywhere !important;
}
.st-key-preview_thumb img {
    border-radius: 0.6rem !important;
    object-fit: cover !important;
    aspect-ratio: 1 / 1 !important;
}
.st-key-preview_desc_clamp [data-testid="stMarkdownContainer"] p {
    display: -webkit-box !important;
    -webkit-line-clamp: 2 !important;
    -webkit-box-orient: vertical !important;
    overflow: hidden !important;
    text-overflow: ellipsis !important;
    font-size: 0.875rem !important;
    line-height: 1.35 !important;
}
@keyframes pvSlideFadeIn {
    from {
        opacity: 0.45;
        transform: translateY(4px);
    }
    to {
        opacity: 1;
        transform: translateY(0);
    }
}
@keyframes pvActiveTabPulse {
    from {
        opacity: 0.65;
        transform: translateY(-1px);
    }
    to {
        opacity: 1;
        transform: translateY(0);
    }
}
[class*="st-key-preview_slide_body_"] {
    animation: pvSlideFadeIn 0.24s cubic-bezier(0.22, 1, 0.36, 1);
}
.st-key-preview_slide_tabs button {
    background: transparent !important;
    border: none !important;
    box-shadow: none !important;
    color: #8A909E !important;
    font-weight: 500 !important;
    padding: 0.2rem 0.55rem !important;
    min-height: 0 !important;
    border-radius: 0.4rem !important;
    transition: color 0.18s ease, background-color 0.18s ease, transform 0.16s ease !important;
}
.st-key-preview_slide_tabs button:hover {
    color: #5B4BDB !important;
    background: rgba(91, 75, 219, 0.06) !important;
}
.st-key-preview_slide_tabs .st-key-pv_slide_tab_active button {
    color: var(--primary-color, #5B4BDB) !important;
    background: transparent !important;
    font-weight: 600 !important;
    animation: pvActiveTabPulse 0.22s ease-out;
}
</style>
"""


def inject_viewport_lock_css() -> None:
    """Inject developer trigger positioning, blurry chat pane fade, and preview card polish."""
    st.html(VIEWPORT_LOCK_CSS)


def scroll_chat_to_bottom(scroll_token: str) -> None:
    """Snap the AI drawer chat container to the latest message when opened or updated."""
    st.html(
        f"""
        <div data-scroll-token="{scroll_token}" style="display:none;height:0;margin:0;padding:0;"></div>
        <script>
        (() => {{
          const snap = () => {{
            document.querySelectorAll(".st-key-chat_pane").forEach((pane) => {{
              pane.scrollTop = pane.scrollHeight;
            }});
          }};
          snap();
          requestAnimationFrame(snap);
          setTimeout(snap, 60);
          setTimeout(snap, 180);
        }})();
        </script>
        """,
        unsafe_allow_javascript=True,
    )


CATEGORY_ICONS = {
    "image": ":material/image:",
    "pdf": ":material/picture_as_pdf:",
    "docx": ":material/description:",
    "pptx": ":material/slideshow:",
    "excel": ":material/table_chart:",
    "text": ":material/data_object:",
    "unsupported": ":material/warning:",
}

CATEGORY_COLORS = {
    "image": "blue",
    "pdf": "orange",
    "docx": "violet",
    "pptx": "primary",
    "excel": "green",
    "text": "gray",
    "unsupported": "red",
}


def render_empty_hero() -> None:
    """Render centered onboarding card when a conversation thread has no messages."""
    with st.container(border=True, gap="small"):
        st.subheader(
            "Create a case with AI",
            anchor=False,
            text_alignment="center",
        )
        st.markdown(
            ":gray[Attach **Images, PDFs, Word (.docx), PowerPoint (.pptx), Excel/CSV, or ZIP** files below "
            "or describe your case. Use **Preview** anytime to open the case preview.]",
            text_alignment="center",
        )


def render_file_pills(attachments: list[dict[str, Any]]) -> None:
    """Render compact native badges for files attached to a message."""
    if not attachments:
        return
    with st.container(horizontal=True, gap="xsmall"):
        for item in attachments:
            category = str(item.get("category", ""))
            icon = CATEGORY_ICONS.get(category, ":material/attach_file:")
            color = CATEGORY_COLORS.get(category, "gray")
            name = str(item.get("filename", "file"))
            st.badge(name, icon=icon, color=color)


def render_cms_card(record: dict[str, Any]) -> None:
    """Render a native bordered card for one CMS article record."""
    data = record.get("data", {})
    status = str(record.get("status", "draft")).lower()
    badge_color = "green" if status == "published" else "orange"
    title = str(data.get("title", record.get("title", "Untitled")))
    slug = str(data.get("slug", ""))
    cat = str(data.get("category", "General"))
    summary = str(data.get("summary", ""))
    tags = str(data.get("tags", ""))

    with st.container(border=True, gap="xsmall"):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.caption(f"/{slug} • {cat}")
            st.badge(status.title(), color=badge_color)
        st.markdown(f"**{title}**")
        if summary:
            st.markdown(summary)
        st.caption(f"Tags: {tags or 'none'}")
