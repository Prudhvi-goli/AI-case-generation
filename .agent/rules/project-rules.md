# Project Rules (`AI-POC`)

## 1. POC Philosophy
- Keep the architecture simple, modular, and free-cloud deployable (Streamlit Community Cloud & localhost).
- Prioritize reliable multimodal parsing, clean ChatGPT/Claude-inspired UX, and real task execution over production overhead.
- Skip auth/login, RBAC, Docker/K8s, Redis, browser automation (Playwright), and external SaaS APIs for this POC.

## 2. Strict Task-Wise Workflow & Tracking
- **One Task At a Time (Hard Stop Gate)**: Implement **only ONE task** from [TRACKER.md](../TRACKER.md) per turn. After implementing, reviewing, and verifying that single task, update [TRACKER.md](../TRACKER.md), summarize the verified results, and **STOP** for user confirmation before starting the next task.
- **Check Previous State First**: Before writing or editing code in any task, inspect previous files (`git status`, `git diff`, and read target sections) so new code integrates cleanly without regressions.
- **Post-Task 4-Axis Review**: Review every completed task before marking it `[x]` across:
  1. **Functionality**: Matches specifications and handles edge cases cleanly.
  2. **Optimization**: DRY helpers, indexed queries, caching, and bounded payloads.
  3. **Security**: Parameterized SQL, no hardcoded secrets, path-traversal safety, and strict input validation.
  4. **Bug-Free Verification**: Automated unit/integration tests pass after the final edit.

## 3. Code Quality & Commenting Standards
- **Clean, Concise Comments Only**: Write self-explanatory, professional, consistent Python. Use short 1–2 line docstrings describing what a module, class, or function does.
- **No Chained or Noise Comments**: Never write change-log comments explaining edits, never add trailing side comments, and never include decorative divider lines or unwanted symbols.
- **DRY & Single-Purpose**: Extract shared helpers instead of repeating SQL, parsing, or rendering logic. Keep functions small with shallow nesting and early returns.
- **Optimized Execution**:
  - Cache heavy clients/resources (`@st.cache_resource` / `@st.cache_data` where safe).
  - Never inject raw giant spreadsheets into prompts; pass bounded previews + structured row query tools.
  - Keep CSS/HTML templates isolated in `ui/theme.py`.

## 4. Multimodal Ingestion Rules
- **Images (`.png`, `.jpg`, `.jpeg`, `.webp`)**: Native Gemini multimodal image bytes + compact UI preview.
- **PDF (`.pdf`)**: Native `application/pdf` payload for Gemini + `pypdf` metadata/text snippet for quick inspection.
- **DOCX (`.docx`)**: Convert via `python-docx` to structured Markdown (headings, lists, tables).
- **Excel / CSV (`.xlsx`, `.xls`, `.csv`)**: Parse via `openpyxl` / `csv` into sheet metadata, sample rows, and an indexed row store for `query_spreadsheet_rows`.
- **Resilience**: Corrupt or unsupported files must surface an inline warning without crashing the thread.

## 5. Triggering & Tool Execution Rules
- Use `google-genai` with `AutomaticFunctionCallingConfig(disable=True)` for deterministic tool control.
- **Chat Only (`mode="NONE"`)**: Pure multimodal Q&A; zero tools invoked.
- **Smart Auto (`mode="AUTO"`, default)**: Answer normal questions in plain text. Run read tools silently; when action intent appears, call `stage_action_draft` so the user reviews provenance, missing fields, and diffs in the Action Workbench before committing.
- **Auto-Execute**: When toggled ON or explicitly invoked via `/fill`, `/publish`, `/settings`, `/batch`, or quick-action chips, run Inspect → Stage → Commit in one flow.
- **Never Invent Required Values**: Flag missing required fields as `MISSING` and merge follow-up user answers into the active draft.

## 6. MCP-Ready Architecture Rules
- Maintain strict separation: `ui/` (rendering) ≠ `agent/` (Gemini & intent loop) ≠ `actions/` (tools & target adapters) ≠ `core/` (SQLite & config).
- Every built-in or custom target implements `BaseTargetAdapter` (`get_schema`, `read_state`, `validate`, `apply`, `rollback`) so external APIs or MCP `ClientSession` tools can be plugged into `actions/registry.py` later without touching UI or prompts.
