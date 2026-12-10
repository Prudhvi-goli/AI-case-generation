"""Native Streamlit UI components, badge helpers, and viewport-lock layout styles."""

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
@media (min-width: 641px) {
    .stMain:has(.st-key-studio_workspace) {
        overflow: hidden !important;
        height: 100dvh !important;
    }
    .stMain:has(.st-key-studio_workspace) > div:not(.stMainBlockContainer):not(.stBottom) {
        display: none !important;
        flex: 0 0 0 !important;
    }
    .stMain:has(.st-key-studio_workspace) > .stMainBlockContainer {
        flex: 1 1 0% !important;
        min-height: 0 !important;
        height: auto !important;
        padding-top: 3.75rem !important;
        padding-bottom: 0 !important;
        overflow: hidden !important;
        display: flex !important;
        flex-direction: column !important;
    }
    .stMain:has(.st-key-studio_workspace) > .stMainBlockContainer > .stVerticalBlock {
        flex: 1 1 0% !important;
        min-height: 0 !important;
        height: 100% !important;
        gap: 0.25rem !important;
        display: flex !important;
        flex-direction: column !important;
    }
    .stMain:has(.st-key-studio_workspace) > .stMainBlockContainer > .stVerticalBlock > div:has(> .st-key-dev_bar_trigger) {
        flex: 0 0 auto !important;
        height: auto !important;
    }
    .stMain:has(.st-key-studio_workspace) > .stMainBlockContainer > .stVerticalBlock > div:has(> .st-key-studio_workspace) {
        flex: 1 1 0% !important;
        min-height: 0 !important;
        height: auto !important;
        overflow: hidden !important;
        display: flex !important;
        flex-direction: column !important;
    }
    .st-key-studio_workspace {
        flex: 1 1 0% !important;
        min-height: 0 !important;
        height: 100% !important;
        max-width: 820px !important;
        width: 100% !important;
        margin-left: auto !important;
        margin-right: auto !important;
        overflow: hidden !important;
        display: flex !important;
        flex-direction: column !important;
    }
    .st-key-studio_workspace div:has(> .st-key-chat_pane) {
        flex: 1 1 0% !important;
        min-height: 0 !important;
        height: 100% !important;
        max-height: 100% !important;
        overflow: hidden !important;
    }
    .st-key-chat_pane {
        flex: 1 1 0% !important;
        min-height: 0 !important;
        height: 100% !important;
        max-height: 100% !important;
        padding-top: 1rem !important;
        padding-bottom: 1.25rem !important;
        overflow-y: auto !important;
        overflow-x: hidden !important;
        scrollbar-gutter: stable !important;
        overflow-wrap: anywhere !important;
        -webkit-mask-image: linear-gradient(to bottom, transparent 0%, black 22px, black calc(100% - 22px), transparent 100%);
        mask-image: linear-gradient(to bottom, transparent 0%, black 22px, black calc(100% - 22px), transparent 100%);
    }
}
.st-key-chat_pane .stChatMessage > div:first-child:not([data-testid="stChatMessageContent"]) {
    display: none !important;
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
    max-width: 74% !important;
    margin: 0 0 0 auto !important;
    padding: 0.65rem 1rem !important;
    border-radius: 1.15rem 1.15rem 0.25rem 1.15rem !important;
    background-color: rgba(194, 65, 12, 0.12) !important;
    border: 1px solid rgba(194, 65, 12, 0.22) !important;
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
@media (min-width: 641px) {
    .stMain:has(.st-key-studio_workspace) > .stBottom {
        position: static !important;
        flex: 0 0 auto !important;
    }
    .stMain:has(.st-key-studio_workspace) > .stBottom > div > div {
        max-width: 820px !important;
        margin-left: auto !important;
        margin-right: auto !important;
        padding-top: 0.45rem !important;
        padding-bottom: 0.75rem !important;
    }
}
</style>
"""


def inject_viewport_lock_css() -> None:
    """Lock the outer viewport so only inner chat and workbench panes scroll."""
    st.html(VIEWPORT_LOCK_CSS)

CATEGORY_ICONS = {
    "image": ":material/image:",
    "pdf": ":material/picture_as_pdf:",
    "docx": ":material/description:",
    "excel": ":material/table_chart:",
    "unsupported": ":material/warning:",
}

CATEGORY_COLORS = {
    "image": "blue",
    "pdf": "orange",
    "docx": "violet",
    "excel": "green",
    "unsupported": "red",
}


def render_empty_hero() -> None:
    """Render centered onboarding card when a conversation thread has no messages."""
    with st.container(border=True, gap="small"):
        st.subheader(
            "What would you like to analyze or automate?",
            anchor=False,
            text_alignment="center",
        )
        st.markdown(
            ":gray[Attach **Images, PDFs, Word (.docx), or Excel/CSV** files in the chat bar below. "
            "Chat normally anytime, or stage form fills, CMS posts, settings updates, and Excel batches.]",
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
