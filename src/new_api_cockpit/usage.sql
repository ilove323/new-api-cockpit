-- Aggregate in PostgreSQL. Parameters use an inclusive start, exclusive end.
WITH source AS (
    -- Bound the projection to one parse and one extraction per matching row.
    -- Leave account/time/channel filters on logs for index selection.
    SELECT id,created_at,user_id,username,COALESCE("group",'') AS group_name,
        CASE WHEN %(by_token)s THEN token_id ELSE 0 END AS token_id,
        CASE WHEN %(by_token)s THEN COALESCE(NULLIF(btrim(token_name),''),'未知令牌') ELSE '' END AS token_name,
        model_name,quota,COALESCE(prompt_tokens,0)::bigint AS p,
        COALESCE(completion_tokens,0)::bigint AS c,
        left(lower(model_name),6)='claude' AS separate_cache,
        meta.*
    FROM logs
    CROSS JOIN LATERAL (
      SELECT
        jsonb_typeof(o) <> 'object' AS metadata_invalid,
        COALESCE(NULLIF(o->>'cache_tokens', '')::bigint, 0) AS cr,
        COALESCE(NULLIF(o->>'cache_write_tokens', '')::bigint,
                 NULLIF(o->>'cache_creation_tokens', '')::bigint, 0) AS cw,
        COALESCE(NULLIF(o->>'group_ratio', '')::numeric, 1) AS group_ratio,
        -- Exact text values, not a hash. A single compact grouping key
        -- prevents a wide sort across every price field. Build JSON later.
        ARRAY[o->>'matched_tier',o->>'expr_b64',o->>'model_price',o->>'model_ratio',
               o->>'completion_ratio',o->>'cache_ratio',o->>'cache_creation_ratio_5m',o->>'cache_creation_ratio'] AS tariff
      FROM (
          SELECT (CASE WHEN left(other,1)='{' THEN other
                       ELSE COALESCE(NULLIF(btrim(other), ''), '{}') END)::jsonb AS o
          OFFSET 0
      ) parsed
      OFFSET 0
    ) meta
    WHERE type = 2 AND created_at >= %(start)s AND created_at < %(end)s
      /* scope_channels */
      AND (%(token_ids)s::bigint[] IS NULL OR token_id = ANY(%(token_ids)s::bigint[])
           OR (token_id IS NULL AND array_position(%(token_ids)s::bigint[],NULL) IS NOT NULL))
      AND (%(groups)s::text[] IS NULL OR COALESCE("group", '') = ANY(%(groups)s::text[]))
), normalized AS (
    -- Only Claude excludes caches from reported input.
    SELECT *, CASE WHEN separate_cache THEN p ELSE GREATEST(p - cr - cw, 0) END AS noncache_input
    FROM source
), tier_buckets AS (
    SELECT user_id, username, token_id, token_name, model_name,
        COALESCE(tariff[1],'') AS matched_tier, group_name, group_ratio,
        json_object(ARRAY['matched_tier','expr_b64','model_price','model_ratio',
                 'completion_ratio','cache_ratio','cache_creation_ratio_5m','cache_creation_ratio'],tariff) AS price_snapshot,
        BOOL_OR(metadata_invalid OR cr<0 OR cw<0 OR group_ratio<0
          OR group_ratio IN ('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)) AS metadata_invalid,
        COUNT(*) AS request_count,
        SUM(p) AS raw_input_tokens,
        SUM(noncache_input) AS input_tokens,
        SUM(c) AS output_tokens,
        SUM(cw) AS cache_write_tokens,
        SUM(cr) AS cache_read_tokens,
        SUM(noncache_input) AS pricing_input_tokens,
        SUM(CASE WHEN separate_cache
                 THEN p + c + cr + cw ELSE p + c END) AS total_tokens,
        COALESCE(SUM(quota),0) / %(quota_per_unit)s::numeric AS amount,
        MAX(ARRAY[created_at,id]) AS latest
    FROM normalized
    GROUP BY user_id, username, token_id, token_name, model_name,
             group_name, group_ratio, tariff
)
SELECT user_id, username, token_id, token_name, model_name,
       matched_tier, group_name, group_ratio, price_snapshot, metadata_invalid,
       request_count, raw_input_tokens, input_tokens, output_tokens,
       cache_write_tokens, cache_read_tokens, pricing_input_tokens, total_tokens,
       amount, latest[1] AS latest_at, latest[2] AS latest_id
FROM tier_buckets
