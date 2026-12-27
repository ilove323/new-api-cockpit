"""Optional usage dimensions read from New API's logs, never inferred from fees."""

from decimal import Decimal, InvalidOperation

# Paths are trusted program constants shared by the SQL and corrupt-log fallback.
# New API text_quota.go calls prompt image tokens 'image_output' when image=true.
COUNTERS = {
    "write_1h_tokens": ("cache_creation_tokens_1h", "billing_tokens.cc1h"),
    "write_12h_tokens": ("cache_creation_tokens_12h", "billing_tokens.cc12h"),
    "image_input_tokens": (
        "billing_tokens.img",
        "image_input_tokens",
        "image_input",
        "image_output",
    ),
    "image_cache_tokens": ("billing_tokens.img_cr", "image_cache_tokens"),
    "image_output_tokens": ("billing_tokens.img_o", "image_output_tokens"),
    "audio_input_tokens": (
        "billing_tokens.ai",
        "audio_input",
        "audio_input_token_count",
    ),
    "audio_output_tokens": ("billing_tokens.ao", "audio_output"),
    "priced_input": ("billing_tokens.p",),
    "priced_output": ("billing_tokens.c",),
    "priced_read": ("billing_tokens.cr",),
    "priced_write": ("billing_tokens.cc",),
    "image_count": ("image_count",),
}
DETAIL_KEYS = (
    "billing_unit",
    "fixed_price",
    "request_rules",
    "usage_facts",
    "plugin_key",
    "usage_semantic",
    "normalized_media",
)


def counter_sql():
    parts = []
    for field, paths in COUNTERS.items():
        vals = []
        for path in paths:
            v = "o#>>'{" + path.replace(".", ",") + "}'"
            if path == "image_output":
                v = f"CASE WHEN o->>'image'='true' THEN {v} END"
            vals.append(f"nullif({v},'')::bigint")
        parts.append("COALESCE(" + ",".join(vals) + ") AS " + field)
    return ", ".join(parts)


def optional_counts(record):
    result = {}
    for field, paths in COUNTERS.items():
        result[field] = None
        for path in paths:
            if path == "image_output" and str(record.get("image")).lower() != "true":
                continue
            value = record
            for part in path.split("."):
                value = value.get(part) if isinstance(value, dict) else None
            if value in ("", None):
                continue
            try:
                v = Decimal(str(value))
                if (
                    v.is_finite()
                    and 0 <= v <= 9223372036854775807
                    and v == v.to_integral_value()
                ):
                    result[field] = int(v)
            except (InvalidOperation, ValueError):
                pass
            break
    return result


def add_optional(bucket, record):
    for key, v in optional_counts(record).items():
        if v is not None:
            bucket[key] = (bucket.get(key) or 0) + v
        else:
            bucket.setdefault(key, None)
