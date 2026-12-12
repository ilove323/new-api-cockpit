"""Compose fixed, separately scoped report and account queries.

Only static SQL fragments enter the template. Actual dates, IDs, quotas and
all filter values are driver parameters. The owner's raw stream used on a
parse failure is exactly the source of the owner's ordinary aggregate.
"""

from pathlib import Path
from string import Template

_source = Template(Path(__file__).with_name("usage_source.sql").read_text())
_window = "type=2 AND created_at >= %(start)s AND created_at < %(end)s"

ACCOUNT_ROWS = (
    """SELECT model_name,quota,prompt_tokens,completion_tokens,other
    FROM logs WHERE user_id = %(user_id)s AND """
    + _window
)

_REPORT_ROWS = (
    """SELECT id,created_at,user_id,username,"group",token_id,token_name,
             model_name,quota,prompt_tokens,completion_tokens,other
    FROM logs WHERE """
    + _window
    + """
      /* scope_channels */
      AND (%(token_ids)s::bigint[] IS NULL OR token_id = ANY(%(token_ids)s::bigint[])
           OR (token_id IS NULL AND array_position(%(token_ids)s::bigint[],NULL) IS NOT NULL))
      AND (%(groups)s::text[] IS NULL OR COALESCE("group", '') = ANY(%(groups)s::text[]))"""
)
_REPORT_DIMENSIONS = """id,created_at,user_id,username,COALESCE("group",'') AS group_name,
        CASE WHEN %(by_token)s THEN token_id ELSE 0 END AS token_id,
        CASE WHEN %(by_token)s THEN COALESCE(NULLIF(btrim(token_name),''),'未知令牌') ELSE '' END AS token_name,"""
_REPORT_PRICES = """,
        COALESCE(NULLIF(o->>'group_ratio', '')::numeric, 1) AS group_ratio,
        -- Exact text values, not a hash. A single compact grouping key
        -- prevents a wide sort across every price field. Build JSON later.
        ARRAY[o->>'matched_tier',o->>'expr_b64',o->>'model_price',o->>'model_ratio',
               o->>'completion_ratio',o->>'cache_ratio',o->>'cache_creation_ratio_5m',o->>'cache_creation_ratio'] AS tariff"""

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
