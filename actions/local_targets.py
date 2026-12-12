"""Local target adapters with DRY record persistence, diff previews, and rollback."""

from __future__ import annotations

import json
import re
from typing import Any

from actions.base import BaseTargetAdapter, FieldSpec, TargetSchema
from actions.case_api import CASE_CATEGORIES, normalize_case_payload, to_case_json
from core.config import DEFAULT_SETTINGS
from core.storage import Storage


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "untitled-post"


class _RecordAdapterMixin:
    """Shared insert, audit, and rollback behavior for record-based targets."""

    storage: Storage

    def _commit_new_record(
        self,
        target_id: str,
        title: str,
        cleaned: dict[str, Any],
        status: str,
        action_type: str,
        summary: str,
    ) -> dict[str, Any]:
        record_id = self.storage.insert_target_record(
            target_id, title=title, data=cleaned, status=status
        )
        self.storage.record_audit(
            target_id=target_id,
            action_type=action_type,
            summary=summary,
            before_state={"record_id": record_id, "existed": False},
            after_state={"record_id": record_id, "data": cleaned, "status": status},
        )
        return {"ok": True, "target_id": target_id, "record_id": record_id, "data": cleaned}

    def update_record(self, record_id: int, payload: dict[str, Any], summary: str = "") -> dict[str, Any]:
        """Validate and update an existing record while storing an audit snapshot."""
        schema = self.get_schema()
        existing = self.storage.get_target_record(record_id)
        if not existing or existing["target_id"] != schema.target_id:
            return {"ok": False, "error": f"Record #{record_id} not found for `{schema.target_id}`."}
        cleaned, missing, _ = self.validate(payload)
        if missing:
            return {"ok": False, "error": f"Missing required fields: {missing}", "missing_fields": missing}
        title = str(
            cleaned.get("company_name")
            or cleaned.get("title")
            or next(iter(cleaned.values()), schema.name)
        )[:80]
        status = str(cleaned.get("status") or existing.get("status") or "submitted")
        self.storage.update_target_record(record_id, title=title, data=cleaned, status=status)
        self.storage.record_audit(
            target_id=schema.target_id,
            action_type="update_record",
            summary=summary or f"Updated {schema.name} #{record_id}: {title}",
            before_state={
                "record_id": record_id,
                "existed": True,
                "title": existing["title"],
                "data": existing["data"],
                "status": existing["status"],
            },
            after_state={"record_id": record_id, "title": title, "data": cleaned, "status": status},
        )
        return {"ok": True, "target_id": schema.target_id, "record_id": record_id, "data": cleaned}

    def delete_record(self, record_id: int, summary: str = "") -> dict[str, Any]:
        """Delete a saved record while keeping an audit snapshot for rollback."""
        schema = self.get_schema()
        existing = self.storage.get_target_record(record_id)
        if not existing or existing["target_id"] != schema.target_id:
            return {"ok": False, "error": f"Record #{record_id} not found for `{schema.target_id}`."}
        self.storage.delete_target_record(record_id)
        self.storage.record_audit(
            target_id=schema.target_id,
            action_type="delete_record",
            summary=summary or f"Deleted {schema.name} #{record_id}: {existing['title']}",
            before_state={
                "record_id": record_id,
                "existed": True,
                "title": existing["title"],
                "data": existing["data"],
                "status": existing["status"],
            },
            after_state={"record_id": record_id, "deleted": True},
        )
        return {"ok": True, "target_id": schema.target_id, "record_id": record_id}

    def _rollback_new_record(self, audit_entry: dict[str, Any], label: str) -> dict[str, Any]:
        before = audit_entry.get("before", {})
        action_type = audit_entry.get("action_type", "")
        record_id = before.get("record_id")
        if action_type == "update_record" and record_id and before.get("existed"):
            self.storage.update_target_record(
                int(record_id),
                title=str(before.get("title", "")),
                data=dict(before.get("data", {})),
                status=str(before.get("status", "submitted")),
            )
            return {"ok": True, "message": f"Restored previous {label} #{record_id}."}
        if action_type == "delete_record" and before.get("existed"):
            restored_id = self.storage.insert_target_record(
                audit_entry["target_id"],
                title=str(before.get("title", "")),
                data=dict(before.get("data", {})),
                status=str(before.get("status", "submitted")),
            )
            return {"ok": True, "message": f"Restored deleted {label} as #{restored_id}."}
        if record_id and not before.get("existed"):
            self.storage.delete_target_record(int(record_id))
            return {"ok": True, "message": f"Removed {label} #{record_id}."}
        return {"ok": False, "error": "Nothing to roll back for this entry."}


class VendorOnboardingAdapter(_RecordAdapterMixin, BaseTargetAdapter):
    """Built-in business and vendor onboarding form target."""

    TARGET_ID = "onboarding_form"

    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def get_schema(self) -> TargetSchema:
        return TargetSchema(
            target_id=self.TARGET_ID,
            name="Vendor Onboarding Form",
            description="Multi-field business and vendor intake form with approval tracking.",
            target_type="form",
            fields=[
                FieldSpec(key="company_name", label="Company Name", field_type="text", required=True),
                FieldSpec(key="contact_name", label="Primary Contact", field_type="text", required=True),
                FieldSpec(key="email", label="Contact Email", field_type="text", required=True),
                FieldSpec(
                    key="category",
                    label="Category",
                    field_type="select",
                    required=True,
                    options=[
                        "Cloud Infrastructure",
                        "Hardware",
                        "Analytics",
                        "Security",
                        "Services",
                        "Other",
                    ],
                ),
                FieldSpec(
                    key="contract_amount",
                    label="Contract Amount (USD)",
                    field_type="number",
                    required=True,
                ),
                FieldSpec(key="start_date", label="Start Date", field_type="date", required=True),
                FieldSpec(key="tax_id", label="Tax ID", field_type="text"),
                FieldSpec(key="priority", label="Priority Review", field_type="boolean"),
                FieldSpec(key="notes", label="Notes", field_type="textarea"),
            ],
        )

    def read_state(self) -> list[dict[str, Any]]:
        return self.storage.list_target_records(self.TARGET_ID)

    def apply(self, payload: dict[str, Any], summary: str = "") -> dict[str, Any]:
        cleaned, missing, _ = self.validate(payload)
        if missing:
            return {"ok": False, "error": f"Missing required fields: {missing}", "missing_fields": missing}
        title = str(cleaned["company_name"])
        return self._commit_new_record(
            self.TARGET_ID,
            title=title,
            cleaned=cleaned,
            status="submitted",
            action_type="create_record",
            summary=summary or f"Submitted onboarding form for {title}",
        )

    def rollback(self, audit_entry: dict[str, Any]) -> dict[str, Any]:
        return self._rollback_new_record(audit_entry, "onboarding submission")


class CmsPublisherAdapter(_RecordAdapterMixin, BaseTargetAdapter):
    """Built-in CMS and content publishing portal."""

    TARGET_ID = "cms_publisher"

    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def get_schema(self) -> TargetSchema:
        return TargetSchema(
            target_id=self.TARGET_ID,
            name="CMS Publishing Portal",
            description="Create and publish articles, product launches, or announcements.",
            target_type="cms",
            fields=[
                FieldSpec(key="title", label="Post Title", field_type="text", required=True),
                FieldSpec(key="slug", label="URL Slug", field_type="text"),
                FieldSpec(
                    key="category",
                    label="Category",
                    field_type="select",
                    required=True,
                    options=["Product Launch", "Engineering", "Announcement", "Guide", "Case Study"],
                ),
                FieldSpec(key="tags", label="Tags (comma-separated)", field_type="text"),
                FieldSpec(key="summary", label="Executive Summary", field_type="textarea", required=True),
                FieldSpec(key="content_markdown", label="Body (Markdown)", field_type="textarea", required=True),
                FieldSpec(key="featured_image_id", label="Featured Image File ID", field_type="text"),
                FieldSpec(
                    key="status",
                    label="Publish Status",
                    field_type="select",
                    required=True,
                    options=["draft", "published"],
                ),
            ],
        )

    def read_state(self) -> list[dict[str, Any]]:
        return self.storage.list_target_records(self.TARGET_ID)

    def apply(self, payload: dict[str, Any], summary: str = "") -> dict[str, Any]:
        merged = dict(payload)
        if not merged.get("slug") and merged.get("title"):
            merged["slug"] = _slugify(str(merged["title"]))
        if not merged.get("status"):
            merged["status"] = "published"

        cleaned, missing, _ = self.validate(merged)
        if missing:
            return {"ok": False, "error": f"Missing required fields: {missing}", "missing_fields": missing}

        title = str(cleaned["title"])
        status = str(cleaned["status"])
        return self._commit_new_record(
            self.TARGET_ID,
            title=title,
            cleaned=cleaned,
            status=status,
            action_type="publish_post",
            summary=summary or f"{status.title()} CMS post: {title}",
        )

    def rollback(self, audit_entry: dict[str, Any]) -> dict[str, Any]:
        return self._rollback_new_record(audit_entry, "CMS post")


class SettingsConsoleAdapter(BaseTargetAdapter):
    """Built-in configuration console supporting before/after diffs and rollback."""

    TARGET_ID = "settings_console"

    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def get_schema(self) -> TargetSchema:
        return TargetSchema(
            target_id=self.TARGET_ID,
            name="App Settings & Rules Console",
            description="Manage workspace environment, thresholds, schedules, and notifications.",
            target_type="settings",
            fields=[
                FieldSpec(key="company_name", label="Workspace Name", field_type="text"),
                FieldSpec(
                    key="environment",
                    label="Environment",
                    field_type="select",
                    options=["development", "staging", "production"],
                ),
                FieldSpec(key="auto_notify", label="Auto Notifications", field_type="boolean"),
                FieldSpec(key="alert_threshold", label="Alert Threshold (USD)", field_type="number"),
                FieldSpec(
                    key="digest_schedule",
                    label="Digest Schedule",
                    field_type="select",
                    options=["realtime", "hourly", "daily_0900", "weekly"],
                ),
                FieldSpec(key="notification_channel", label="Notification Email/Channel", field_type="text"),
                FieldSpec(key="retention_days", label="Retention Days", field_type="number"),
            ],
        )

    def read_state(self) -> dict[str, Any]:
        return self.storage.get_all_settings()

    def preview_diff(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        current = self.read_state()
        cleaned, _, _ = self.validate(payload)
        diffs: list[dict[str, Any]] = []
        for key, new_val in cleaned.items():
            old_val = current.get(key)
            if old_val != new_val:
                diffs.append({"key": key, "old": old_val, "new": new_val})
        return diffs

    def apply(self, payload: dict[str, Any], summary: str = "") -> dict[str, Any]:
        cleaned, _, _ = self.validate(payload)
        if not cleaned:
            return {"ok": False, "error": "No valid setting values supplied."}
        before = self.read_state()
        diffs = self.preview_diff(cleaned)
        after = self.storage.update_settings(cleaned)
        self.storage.record_audit(
            target_id=self.TARGET_ID,
            action_type="update_settings",
            summary=summary or f"Updated {len(cleaned)} setting(s): {', '.join(cleaned.keys())}",
            before_state=before,
            after_state=after,
        )
        return {"ok": True, "target_id": self.TARGET_ID, "updated": cleaned, "diffs": diffs, "state": after}

    def rollback(self, audit_entry: dict[str, Any]) -> dict[str, Any]:
        before = audit_entry.get("before")
        if isinstance(before, dict) and before:
            self.storage.replace_all_settings(before)
            return {"ok": True, "message": "Restored previous settings snapshot."}
        self.storage.replace_all_settings(DEFAULT_SETTINGS)
        return {"ok": True, "message": "Restored default settings."}


class CustomFormAdapter(_RecordAdapterMixin, BaseTargetAdapter):
    """Adapter wrapping a user-defined custom form schema stored in SQLite."""

    def __init__(self, storage: Storage, schema_row: dict[str, Any]) -> None:
        self.storage = storage
        self._schema_row = schema_row

    def get_schema(self) -> TargetSchema:
        fields = [FieldSpec(**f) for f in self._schema_row["fields"]]
        return TargetSchema(
            target_id=self._schema_row["target_id"],
            name=self._schema_row["name"],
            description=self._schema_row["description"],
            target_type=self._schema_row.get("target_type", "form"),
            fields=fields,
        )

    def read_state(self) -> list[dict[str, Any]]:
        return self.storage.list_target_records(self._schema_row["target_id"])

    def apply(self, payload: dict[str, Any], summary: str = "") -> dict[str, Any]:
        schema = self.get_schema()
        cleaned, missing, _ = self.validate(payload)
        if missing:
            return {"ok": False, "error": f"Missing required fields: {missing}", "missing_fields": missing}
        title = str(next(iter(cleaned.values()), schema.name))[:80]
        return self._commit_new_record(
            schema.target_id,
            title=title,
            cleaned=cleaned,
            status="submitted",
            action_type="create_custom_record",
            summary=summary or f"Submitted {schema.name}: {title}",
        )

    def rollback(self, audit_entry: dict[str, Any]) -> dict[str, Any]:
        return self._rollback_new_record(audit_entry, "custom record")


class CaseBuilderAdapter(_RecordAdapterMixin, BaseTargetAdapter):
    """Built-in interactive multi-slide case target with 5 question types and media IDs."""

    TARGET_ID = "case_builder"

    def __init__(self, storage: Storage) -> None:
        self.storage = storage

    def get_schema(self) -> TargetSchema:
        return TargetSchema(
            target_id=self.TARGET_ID,
            name="Interactive Case Builder",
            description=(
                "Multi-slide case with case_name, case_category, price (USD $), thumbnail_id, case_description, "
                "and slides_json supporting MCQ, Fill in the blanks, Abnormality, Jumbling, and Rapid."
            ),
            target_type="case",
            fields=[
                FieldSpec(key="case_name", label="Case Name", field_type="text", required=True),
                FieldSpec(
                    key="case_category",
                    label="Case Category",
                    field_type="select",
                    options=list(CASE_CATEGORIES),
                ),
                FieldSpec(key="price", label="Price (USD $)", field_type="text"),
                FieldSpec(key="thumbnail_id", label="Thumbnail Attachment ID", field_type="text"),
                FieldSpec(key="case_description", label="Case Description", field_type="textarea", required=True),
                FieldSpec(key="slides_json", label="Slides JSON", field_type="textarea", required=True),
            ],
        )

    def validate(
        self,
        payload: dict[str, Any],
        valid_file_ids: set[str] | None = None,
        name_to_id: dict[str, str] | None = None,
    ) -> tuple[dict[str, Any], list[str], list[str]]:
        normalized = dict(payload)
        source_thread_id = str(normalized.pop("source_thread_id", "") or "").strip()
        normalized.pop("case_json", None)
        if "case_category" not in normalized and "category" in normalized:
            normalized["case_category"] = normalized.pop("category")
        if "price" not in normalized and "price_usd" in normalized:
            normalized["price"] = normalized.pop("price_usd")
        if "price" not in normalized and "price_dollars" in normalized:
            normalized["price"] = normalized.pop("price_dollars")
        if "thumbnail_id" not in normalized and "thumbnail" in normalized:
            normalized["thumbnail_id"] = normalized.pop("thumbnail")
        if "slides" in normalized:
            normalized["slides_json"] = normalized.pop("slides")
        if isinstance(normalized.get("slides_json"), (list, dict)):
            normalized["slides_json"] = json.dumps(normalized["slides_json"], ensure_ascii=False)
        cleaned, missing, warnings = super().validate(normalized)
        if cleaned.get("slides_json") or cleaned.get("case_category") or cleaned.get("case_description") or cleaned.get("price"):
            norm_case, case_warnings = normalize_case_payload(
                {
                    "case_name": cleaned.get("case_name") or "Untitled Case",
                    "case_category": cleaned.get("case_category") or "Bundle",
                    "price": cleaned.get("price") or "",
                    "thumbnail_id": cleaned.get("thumbnail_id") or "",
                    "case_description": cleaned.get("case_description") or "",
                    "slides_json": cleaned.get("slides_json") or "[]",
                },
                valid_file_ids=valid_file_ids,
                name_to_id=name_to_id,
            )
            cleaned["case_category"] = norm_case["category"]
            cleaned["price"] = norm_case["price"]
            if cleaned.get("case_description"):
                cleaned["case_description"] = norm_case["case_description"]
            if norm_case["thumbnail_id"]:
                cleaned["thumbnail_id"] = norm_case["thumbnail_id"]
            else:
                cleaned.pop("thumbnail_id", None)
            if cleaned.get("slides_json"):
                cleaned["slides_json"] = json.dumps(norm_case["slides"], ensure_ascii=False)
                if not norm_case["slides"]:
                    warnings.append("`Slides JSON` should contain at least one slide.")
            warnings.extend(w for w in case_warnings if w not in warnings)
        if source_thread_id:
            cleaned["source_thread_id"] = source_thread_id
        return cleaned, missing, warnings

    def read_state(self) -> list[dict[str, Any]]:
        return self.storage.list_target_records(self.TARGET_ID)

    def apply(self, payload: dict[str, Any], summary: str = "") -> dict[str, Any]:
        cleaned, missing, _ = self.validate(payload)
        if missing:
            return {"ok": False, "error": f"Missing required fields: {missing}", "missing_fields": missing}
        norm_case, _ = normalize_case_payload(cleaned)
        cleaned["case_json"] = to_case_json(norm_case, storage=self.storage)
        title = str(cleaned["case_name"])[:80]
        return self._commit_new_record(
            self.TARGET_ID,
            title=title,
            cleaned=cleaned,
            status="published",
            action_type="create_case",
            summary=summary or f"Uploaded case: {title}",
        )

    def update_record(self, record_id: int, payload: dict[str, Any], summary: str = "") -> dict[str, Any]:
        cleaned, missing, _ = self.validate(payload)
        if missing:
            return {"ok": False, "error": f"Missing required fields: {missing}", "missing_fields": missing}
        norm_case, _ = normalize_case_payload(cleaned)
        cleaned["case_json"] = to_case_json(norm_case, storage=self.storage)
        return super().update_record(record_id, cleaned, summary=summary or f"Updated case: {cleaned['case_name']}")

    def rollback(self, audit_entry: dict[str, Any]) -> dict[str, Any]:
        return self._rollback_new_record(audit_entry, "case")


class TargetManager:
    """Registry managing all built-in and custom target adapters."""

    def __init__(self, storage: Storage) -> None:
        self.storage = storage
        self._builtin: dict[str, BaseTargetAdapter] = {
            VendorOnboardingAdapter.TARGET_ID: VendorOnboardingAdapter(storage),
            CmsPublisherAdapter.TARGET_ID: CmsPublisherAdapter(storage),
            SettingsConsoleAdapter.TARGET_ID: SettingsConsoleAdapter(storage),
            CaseBuilderAdapter.TARGET_ID: CaseBuilderAdapter(storage),
        }

    @staticmethod
    def _format_fields_summary(fields: list[FieldSpec]) -> str:
        parts = []
        for f in fields:
            req = "*" if f.required else ""
            opts = f"[{'/'.join(f.options)}]" if f.options else f"({f.field_type})"
            parts.append(f"{f.key}{req}{opts}")
        return ", ".join(parts)

    def list_targets(self) -> list[dict[str, Any]]:
        """Return summaries and field hints for all built-in and custom targets."""
        items: list[dict[str, Any]] = []
        for adapter in self._builtin.values():
            schema = adapter.get_schema()
            items.append(
                {
                    "target_id": schema.target_id,
                    "name": schema.name,
                    "description": schema.description,
                    "target_type": schema.target_type,
                    "fields_summary": self._format_fields_summary(schema.fields),
                    "is_custom": False,
                }
            )
        for row in self.storage.list_custom_schemas():
            specs = [FieldSpec(**f) for f in row["fields"]]
            items.append(
                {
                    "target_id": row["target_id"],
                    "name": row["name"],
                    "description": row["description"],
                    "target_type": row["target_type"],
                    "fields_summary": self._format_fields_summary(specs),
                    "is_custom": True,
                }
            )
        return items

    def get_adapter(self, target_id: str) -> BaseTargetAdapter | None:
        """Resolve an adapter by target ID across built-in and custom schemas."""
        if target_id in self._builtin:
            return self._builtin[target_id]
        custom = self.storage.get_custom_schema(target_id)
        return CustomFormAdapter(self.storage, custom) if custom else None

    def rollback_audit(self, audit_id: int) -> dict[str, Any]:
        """Revert an earlier audit log action and record the rollback event."""
        entry = self.storage.get_audit_entry(audit_id)
        if not entry:
            return {"ok": False, "error": "Audit entry not found."}
        if entry.get("action_type") == "rollback":
            return {"ok": False, "error": "Rollback entries cannot be rolled back directly."}
        adapter = self.get_adapter(entry["target_id"])
        if not adapter:
            return {"ok": False, "error": f"Target `{entry['target_id']}` no longer exists."}
        res = adapter.rollback(entry)
        if res.get("ok"):
            self.storage.record_audit(
                target_id=entry["target_id"],
                action_type="rollback",
                summary=f"Rolled back action #{audit_id}: {entry['summary']}",
                before_state=entry["after"],
                after_state=entry["before"],
            )
        return res
