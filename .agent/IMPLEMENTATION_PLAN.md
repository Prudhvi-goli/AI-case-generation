# Implementation Plan: Gemini Multimodal Action Studio (Task-Wise)

## Goal
Build a ChatGPT/Claude-styled Streamlit POC powered by `google-genai` that ingests Images, PDFs, DOCX, and Excel/CSV files cleanly, keeps normal conversation separate from actions, and executes structured tasks (Onboarding Form, CMS Publishing, Settings Console, Custom User Forms, Excel Batch Runs, and File Exports) via an MCP-ready `ActionRegistry`.

## Task-Wise Build Order
Each task is implemented, verified, tracked in [TRACKER.md](TRACKER.md), and reviewed before starting the next:

- **Task 0 — Rules, Plan & Tracker**: Workspace rules, architecture plan, and task tracker.
- **Task 1 — Repo & Environment**: `.gitignore`, `.env.example`, `.streamlit/config.toml`, `requirements.txt`, `.venv` verified.
- **Task 2 — Folder Structure, `.agent` & README**: Clean modular package directories (`core/`, `ingestion/`, `actions/`, `agent/`, `ui/`, `tests/`), `.agent/` organization, and `README.md`.
- **Task 3 — Core Config & SQLite Storage**: `core/config.py`, `core/storage.py`.
- **Task 4 — Intent Router & Gemini Service**: `agent/intent_router.py`, `agent/gemini_service.py`.
- **Task 5 — Multimodal Parsers & Sample Pack**: `ingestion/media.py`, `docx_parser.py`, `excel_parser.py`, `dispatcher.py`, `ui/samples.py`.
- **Task 6 — Target Adapters, Rollback & ActionRegistry**: `actions/base.py`, `actions/local_targets.py`, `actions/registry.py`.
- **Task 7 — Batch Runner & Exporters**: `agent/batch_runner.py`, `actions/exporters.py`.
- **Task 8 — Styled ChatGPT/Claude UI & App Assembly**: `ui/theme.py`, `ui/chat_view.py`, `ui/workbench_view.py`, `app.py`.
- **Task 9 — End-to-End Verification & Polish**: `AppTest` + live `streamlit run app.py` verification.
