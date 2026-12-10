"""Base target schemas, field coercion, and MCP-compatible adapter contract."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Literal

from pydantic import BaseModel, Field

FieldType = Literal["text", "number", "date", "select", "boolean", "textarea"]


class FieldSpec(BaseModel):
    """Schema specification for a single target field."""

    key: str
    label: str
    field_type: FieldType = "text"
    required: bool = False
    options: list[str] = Field(default_factory=list)
    description: str = ""


class TargetSchema(BaseModel):
    """Metadata and field contract describing a target destination."""

    target_id: str
    name: str
    description: str
    target_type: str
    fields: list[FieldSpec]


def coerce_field_value(spec: FieldSpec, value: Any) -> Any:
    """Normalize raw input values according to the field's declared type."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if spec.field_type == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in {"true", "yes", "1", "on", "y"}
        return bool(value)
    if spec.field_type == "number":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        cleaned = str(value).replace(",", "").replace("$", "").strip()
        try:
            num = float(cleaned)
            return int(num) if num.is_integer() else num
        except ValueError:
            return value
    return str(value).strip()


class BaseTargetAdapter(ABC):
    """Abstract adapter interface shared by local targets and external MCP/API plugins."""

    @abstractmethod
    def get_schema(self) -> TargetSchema:
        """Return target metadata and field specifications."""

    @abstractmethod
    def read_state(self) -> Any:
        """Return current persisted records or settings state."""

    def validate(self, payload: dict[str, Any]) -> tuple[dict[str, Any], list[str], list[str]]:
        """Validate payload against schema, returning (cleaned, missing_fields, warnings)."""
        schema = self.get_schema()
        spec_keys = {f.key for f in schema.fields}
        cleaned: dict[str, Any] = {}
        missing: list[str] = []
        warnings: list[str] = []

        for field in schema.fields:
            val = coerce_field_value(field, payload.get(field.key))
            if val is None:
                if field.required:
                    missing.append(field.key)
                continue
            if field.field_type == "number" and not isinstance(val, (int, float)):
                warnings.append(f"`{field.label}` expected a number, got `{val}`.")
            if field.field_type == "select" and field.options and val not in field.options:
                warnings.append(f"`{field.label}` value `{val}` is outside options {field.options}.")
            cleaned[field.key] = val

        unknown = [k for k in payload if k not in spec_keys]
        if unknown:
            warnings.append(f"Ignored unknown field(s): {', '.join(unknown)}.")

        return cleaned, missing, warnings

    def preview_diff(self, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Return old-to-new diff rows for targets that mutate key-value state."""
        return []

    @abstractmethod
    def apply(self, payload: dict[str, Any], summary: str = "") -> dict[str, Any]:
        """Persist validated payload and record an audit snapshot."""

    @abstractmethod
    def rollback(self, audit_entry: dict[str, Any]) -> dict[str, Any]:
        """Revert a previous apply operation using its audit snapshot."""
