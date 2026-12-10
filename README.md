# Gemini Multimodal Action Studio (POC)

A ChatGPT/Claude-inspired **Streamlit** workspace powered by Google **Gemini (`google-genai`)** that ingests **Images, PDFs, Word (`.docx`), and Excel/CSV (`.xlsx`, `.csv`)** attachments seamlessly—allowing users to chat naturally and trigger structured task execution (form filling, CMS publishing, settings updates, custom forms, Excel batch runs, and file exports) via an **MCP-ready `ActionRegistry`**.

> **Status:** Complete POC (Tasks 0–9 verified). Progress and review logs are tracked in [.agent/TRACKER.md](.agent/TRACKER.md).

---

## Key Capabilities

- **ChatGPT/Claude-Styled UI:** Custom HTML/CSS styling over Streamlit (`st.html` + `st.chat_input(accept_file="multiple")`) with multi-thread SQLite history and a split **Live Action Workbench**.
- **Zero-Friction Multimodal Ingestion:**
  - **Images (`.png`, `.jpg`, `.jpeg`, `.webp`)** & **PDFs (`.pdf`)** sent natively to Gemini with local previews.
  - **Word (`.docx`)** converted to structured Markdown preserving headings, lists, and tables.
  - **Excel / CSV (`.xlsx`, `.xlsm`, `.csv`)** indexed with bounded prompt previews and structured row querying (`query_spreadsheet_rows`).
- **Deterministic Triggering (`Read → Stage → Commit`):**
  - **Chat Only:** Pure multimodal Q&A with tools disabled.
  - **Smart Auto (Default):** Normal conversation stays plain text; action requests stage extracted payloads (with source provenance, missing-field flags, and before/after diffs) into the Workbench for approval.
  - **Auto-Execute:** Hands-free toggle or `/fill`, `/publish`, `/settings`, `/batch` slash commands.
- **Built-in Targets & Custom Form Builder:** Includes a Vendor Onboarding Form, CMS Publishing Portal, App Settings Console, Custom Schema Builder, 1-click Audit Rollback, and `.xlsx`/`.docx`/`.json` export.
- **MCP-Ready Architecture:** Built on `BaseTargetAdapter` and `ActionRegistry` so external REST APIs or MCP `ClientSession` tools can be attached later without modifying the UI or prompts.

---

## Project Structure

```text
AI-POC/
├── .agent/
│   ├── rules/
│   │   └── project-rules.md    # Engineering, ingestion, and task-wise stop-gate rules
│   ├── IMPLEMENTATION_PLAN.md  # Full architecture & ordered build roadmap
│   └── TRACKER.md              # Task-by-task status checklist & change log
├── .streamlit/
│   └── config.toml             # Theme palette & upload settings
├── core/                       # Configuration, API key resolution & SQLite persistence
├── ingestion/                  # Image, PDF, DOCX, and Excel/CSV parsers + row index
├── actions/                    # BaseTargetAdapter, local/custom targets, ActionRegistry & exporters
├── agent/                      # Gemini SDK client, intent router & Excel batch runner
├── ui/                         # Custom HTML/CSS theme, chat column, workbench & sample pack
├── tests/                      # Unit and Streamlit AppTest verification suite
├── GEMINI.md                   # Workspace rule entry point referencing .agent/
├── .env.example                # Environment variable template (GEMINI_API_KEY)
├── requirements.txt            # Python dependencies (Streamlit Community Cloud compatible)
└── README.md                   # Project overview and setup guide
```

---

## Quick Start (Local)

1. **Create / activate the virtual environment and install dependencies:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. **Configure your Gemini API key:**
   ```powershell
   copy .env.example .env
   # Set GEMINI_API_KEY in .env (or paste it inside the app sidebar at runtime)
   ```
3. **Run the app:**
   ```powershell
   streamlit run app.py
   ```

---

## Free Cloud Deployment

Designed to stay lightweight (no Chromium/Playwright or Node build step) so it deploys directly on **Streamlit Community Cloud** from a public GitHub repository using `requirements.txt` and `GEMINI_API_KEY` in App Secrets.

---

## Engineering Workflow & Documentation

- **Project Rules:** [.agent/rules/project-rules.md](.agent/rules/project-rules.md)
- **Implementation Plan:** [.agent/IMPLEMENTATION_PLAN.md](.agent/IMPLEMENTATION_PLAN.md)
- **Progress Tracker:** [.agent/TRACKER.md](.agent/TRACKER.md)
