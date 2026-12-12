-- Aggregate in PostgreSQL. Parameters use an inclusive start, exclusive end.
WITH source AS MATERIALIZED (
    -- Parse metadata once per matching log. OFFSET 0 keeps the lateral
    -- projection separate so the JSON cast isn't copied into every expression.
    SELECT id,created_at,user_id,username,COALESCE("group",'') AS group_name,
        CASE WHEN %(by_token)s THEN token_id ELSE 0 END AS token_id,
        CASE WHEN %(by_token)s THEN COALESCE(NULLIF(btrim(token_name),''),'未知令牌') ELSE '' END AS token_name,
        model_name,quota::numeric,COALESCE(prompt_tokens,0)::bigint AS p,
        COALESCE(completion_tokens,0)::bigint AS c,
        left(lower(model_name),6)='claude' AS separate_cache,
        jsonb_typeof(o) <> 'object' AS metadata_invalid,
        COALESCE(NULLIF(o->>'cache_tokens', '')::bigint, 0) AS cr,
        COALESCE(NULLIF(o->>'cache_write_tokens', '')::bigint,
                 NULLIF(o->>'cache_creation_tokens', '')::bigint, 0) AS cw,
        COALESCE(NULLIF(o->>'group_ratio', '')::numeric, 1) AS group_ratio,
        COALESCE(NULLIF(o->>'matched_tier', ''), '') AS matched_tier,
        o->>'matched_tier' AS raw_tier,o->>'expr_b64' AS expression,
        o->>'model_price' AS model_price,o->>'model_ratio' AS model_ratio,
        o->>'completion_ratio' AS completion_ratio,o->>'cache_ratio' AS cache_ratio,
        o->>'cache_creation_ratio_5m' AS creation_5m,o->>'cache_creation_ratio' AS creation
    FROM logs
    CROSS JOIN LATERAL (
        SELECT COALESCE(NULLIF(btrim(other), ''), '{}')::jsonb AS o OFFSET 0
    ) metadata
    WHERE type = 2 AND created_at >= %(start)s AND created_at < %(end)s
      /* scope_channels */
      AND (%(token_ids)s::bigint[] IS NULL OR token_id = ANY(%(token_ids)s::bigint[]))
      AND (%(groups)s::text[] IS NULL OR COALESCE("group", '') = ANY(%(groups)s::text[]))
), normalized AS (
    -- Only Claude excludes caches from reported input.
    SELECT *, CASE WHEN separate_cache THEN p ELSE GREATEST(p - cr - cw, 0) END AS noncache_input
    FROM source
), tier_buckets AS (
    SELECT user_id, username, token_id, token_name, model_name,
        matched_tier, group_name, group_ratio,
        -- Build exactly one price snapshot per historical tariff, not per log.
        jsonb_build_object(
            'expr_b64', expression, 'matched_tier', raw_tier,
            'model_price', model_price, 'model_ratio', model_ratio,
            'completion_ratio', completion_ratio, 'cache_ratio', cache_ratio,
            'cache_creation_ratio_5m', creation_5m, 'cache_creation_ratio', creation
        ) AS price_snapshot,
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
        SUM(quota) / %(quota_per_unit)s::numeric AS amount,
        MAX(ARRAY[created_at,id]) AS latest
    FROM normalized
    GROUP BY user_id, username, token_id, token_name, model_name,
             matched_tier, group_name, group_ratio, raw_tier, expression,
             model_price, model_ratio, completion_ratio, cache_ratio, creation_5m, creation
), totals AS (
    SELECT user_id, username, token_id, token_name, model_name,
        BOOL_OR(metadata_invalid) AS metadata_invalid,
        SUM(request_count) AS request_count,
        SUM(raw_input_tokens) AS raw_input_tokens,
        SUM(input_tokens) AS input_tokens,
        SUM(output_tokens) AS output_tokens,
        SUM(cache_write_tokens) AS cache_write_tokens,
        SUM(cache_read_tokens) AS cache_read_tokens,
        SUM(pricing_input_tokens) AS pricing_input_tokens,
        SUM(total_tokens) AS total_tokens,
        SUM(amount) AS amount,
        jsonb_agg(jsonb_build_object(
            'matched_tier', matched_tier,
            'group_name', group_name,
            'price_snapshot', price_snapshot,
            'group_ratio', group_ratio::text,
            'request_count', request_count,
            'raw_input_tokens', raw_input_tokens,
            'input_tokens', input_tokens,
            'output_tokens', output_tokens,
            'cache_read_tokens', cache_read_tokens,
            'cache_write_tokens', cache_write_tokens,
            'pricing_input_tokens', pricing_input_tokens,
            'total_tokens', total_tokens,
            'amount', amount::text,
            'latest_at', latest[1],
            'latest_id', latest[2]
        ) ORDER BY matched_tier, group_name, group_ratio) AS tier_usage
    FROM tier_buckets
    GROUP BY user_id, username, token_id, token_name, model_name
), latest AS (
    -- Lexicographic maximum preserves the id tie-break at equal timestamps.
    SELECT DISTINCT ON (user_id, username, token_id, token_name, model_name)
        user_id,username,token_id,token_name,model_name,group_ratio
    FROM tier_buckets
    ORDER BY user_id,username,token_id,token_name,model_name,latest DESC
)
SELECT t.*, m.group_ratio
FROM totals t JOIN latest m
    USING (user_id, username, token_id, token_name, model_name)
ORDER BY t.username, t.user_id, t.token_name, t.token_id, t.total_tokens DESC, t.model_name
