"""Compose fixed, separately scoped report and account queries.

Only static SQL fragments enter the template. Actual dates, IDs, quotas and
all filter values are driver parameters. The owner's raw stream used on a
parse failure is exactly the source of the owner's ordinary aggregate.
"""

from pathlib import Path
from string import Template
from .billing_usage import counter_sql

_source = Template(Path(__file__).with_name("usage_source.sql").read_text())
_window = "created_at >= %(start)s AND created_at < %(end)s"

# The owner-only aggregate must never inherit dashboard scope selection.
ACCOUNT_ROWS = (
    """SELECT model_name,quota,prompt_tokens,completion_tokens,other
    FROM logs WHERE user_id = %(user_id)s AND type=2 AND """
    + _window
)

_SCOPE_MARKER = "/* scope_channels */"
_SCOPED_WINDOW = _window + "\n      " + _SCOPE_MARKER
_OPTION_FILTERS = "WHERE type = ANY(%(types)s) AND " + _SCOPED_WINDOW
# Normal consumption, diagnostics and their malformed-log readers must all
# restrict the same rows before inspecting metadata.
_DETAIL_FILTERS = (
    _SCOPED_WINDOW
    + """
      AND (%(token_ids)s::bigint[] IS NULL OR token_id = ANY(%(token_ids)s::bigint[])
           OR (token_id IS NULL AND array_position(%(token_ids)s::bigint[],NULL) IS NOT NULL))
      AND (%(groups)s::text[] IS NULL OR COALESCE("group", '') = ANY(%(groups)s::text[]))"""
)
_REPORT_ROWS = (
    """SELECT id,created_at,user_id,username,"group",token_id,token_name,
             model_name,quota,prompt_tokens,completion_tokens,other
    FROM logs WHERE type=2 AND """
    + _DETAIL_FILTERS
)
REPORT_FALLBACK_SQL = (
    """SELECT id,created_at,user_id,username,token_id,token_name,model_name,
    COALESCE("group",'') AS group_name,quota,prompt_tokens,completion_tokens,other
    FROM logs WHERE type=%(kind)s AND """
    + _DETAIL_FILTERS
)
_REPORT_DIMENSIONS = """id,created_at,user_id,username,COALESCE("group",'') AS group_name,
        CASE WHEN %(by_token)s THEN token_id ELSE 0 END AS token_id,
        CASE WHEN %(by_token)s THEN COALESCE(NULLIF(btrim(token_name),''),'未知令牌') ELSE '' END AS token_name,"""
_REPORT_PRICES = """,
        COALESCE(NULLIF(o->>'group_ratio', '')::numeric, 1) AS group_ratio,
        -- Exact text values, not a hash. A single compact grouping key
        -- prevents a wide sort across every price field. Build JSON later.
        ARRAY[o->>'matched_tier',o->>'expr_b64',o->>'model_price',o->>'model_ratio',
               o->>'completion_ratio',o->>'cache_ratio',o->>'cache_creation_ratio_5m',o->>'cache_creation_ratio',o->>'billing_unit',o->>'fixed_price',
               o->>'request_rules',o->>'usage_facts',o#>>'{admin_info,task_plugin,key}',o->>'usage_semantic',
               CASE WHEN jsonb_typeof(o->'billing_tokens')='object' THEN '1' END] AS tariff, """ + counter_sql()

SITE_USAGE_SQL = (
    _source.substitute(
        rows=_REPORT_ROWS, columns=_REPORT_DIMENSIONS, prices=_REPORT_PRICES
    )
    + ", "
    + Path(__file__).with_name("usage.sql").read_text()
)

ACCOUNT_USAGE_SQL = (
    _source.substitute(rows=ACCOUNT_ROWS, columns="", prices="")
    + """
SELECT GROUPING(model_name) AS is_total, model_name,
       COUNT(*) AS request_count,
       COALESCE(SUM(noncache_input),0) AS input_tokens,
       COALESCE(SUM(c),0) AS output_tokens,
       COALESCE(SUM(cr),0) AS cache_read_tokens,
       COALESCE(SUM(cw),0) AS cache_write_tokens,
       COALESCE(SUM(normalized_total),0) AS total_tokens,
       COALESCE(SUM(quota),0) / %(quota_per_unit)s::numeric AS amount,
       BOOL_OR(metadata_invalid OR cr<0 OR cw<0) AS metadata_invalid
FROM normalized
GROUP BY GROUPING SETS ((),(model_name))
ORDER BY is_total DESC, amount DESC, model_name COLLATE "C" NULLS LAST
LIMIT %(limit)s"""
)


FAILURE_SQL = (
    """WITH errors AS MATERIALIZED (
    SELECT id,created_at,user_id,username,token_id,token_name,model_name,
           COALESCE(NULLIF(btrim(other), ''), '{}')::jsonb -> 'status_code' AS code
    FROM logs WHERE type=5 AND """
    + _DETAIL_FILTERS
    + """
), codes AS (
    SELECT *, CASE WHEN jsonb_typeof(code) IN ('number','string')
          THEN COALESCE(NULLIF(code #>> '{}',''), '未知') ELSE '未知' END AS status_code
    FROM errors
), grouped AS (
    SELECT user_id,username,
           CASE WHEN %(by_token)s THEN token_id ELSE 0 END AS token_id,
           model_name,status_code,COUNT(*) AS failure_count,MAX(created_at) AS latest_at,
           (max(ARRAY[created_at,id]))[2] AS latest_id,
           (array_agg(COALESCE(NULLIF(btrim(token_name), ''), '未知令牌')
             ORDER BY created_at DESC,id DESC))[1] AS token_name
    FROM codes
    GROUP BY user_id,username,CASE WHEN %(by_token)s THEN token_id ELSE 0 END,
             model_name,status_code
)
SELECT * FROM grouped
ORDER BY username,user_id,token_id,model_name,status_code"""
)

TOKEN_OPTIONS_SQL = (
    """SELECT DISTINCT ON (token_id) token_id,
                  COALESCE(NULLIF(btrim(token_name), ''), '未知令牌') AS token_name
           FROM logs
           """
    + _OPTION_FILTERS
    + """
           ORDER BY token_id, created_at DESC, id DESC"""
)

GROUP_OPTIONS_SQL = (
    """SELECT DISTINCT COALESCE("group", '') AS group_name
           FROM logs
           """
    + _OPTION_FILTERS
    + """
           ORDER BY group_name"""
)


def scoped_sql(query, channel_ids, excluded_channel_ids=None, *, predicates=""):
    """Restrict logs by channel IDs, never by the unrelated logs.group field.

    None means all channels; an empty array deliberately returns no records.
    The caller resolves channel IDs from the balance channel-tag inventory.
    """
    if query.count(_SCOPE_MARKER) != 1:
        raise ValueError("账本范围无法应用到此查询。")
    # Empty ledgers are not unfiltered ledgers. A parameterized ANY + NULL
    # arm can still force a sequential scan under a generic PostgreSQL plan.
    if channel_ids is not None and not channel_ids:
        return query.replace(_SCOPE_MARKER, "AND FALSE")
    clause = (
        "AND (channel_id = ANY(%(channel_ids)s::bigint[]) OR "
        "(channel_id IS NULL AND array_position(%(channel_ids)s::bigint[], NULL) IS NOT NULL))"
        if channel_ids is not None
        else ""
    )
    if excluded_channel_ids is not None:
        clause += " AND (channel_id IS NULL OR NOT (channel_id = ANY(%(excluded_channel_ids)s::bigint[])))"
    return query.replace(_SCOPE_MARKER, clause + predicates)
