-- Aggregate in PostgreSQL. Parameters use an inclusive start, exclusive end.
WITH source AS (
    -- Bound the projection to one parse and one extraction per matching row.
    -- Leave account/time/channel filters on logs for index selection.
    SELECT $columns
        model_name,quota,COALESCE(prompt_tokens,0)::bigint AS p,
        COALESCE(completion_tokens,0)::bigint AS c,
        left(lower(model_name),6)='claude' AS separate_cache,
        meta.*
    FROM ($rows) AS logs
    CROSS JOIN LATERAL (
      SELECT
        jsonb_typeof(o) <> 'object' AS metadata_invalid,
        COALESCE(NULLIF(o->>'cache_tokens', '')::bigint, 0) AS cr,
        COALESCE(NULLIF(o->>'cache_write_tokens', '')::bigint,
                 NULLIF(o->>'cache_creation_tokens', '')::bigint, 0) AS cw$prices
      FROM (
          SELECT (CASE WHEN left(other,1)='{' THEN other
                       ELSE COALESCE(NULLIF(btrim(other), ''), '{}') END)::jsonb AS o
          OFFSET 0
      ) parsed
      OFFSET 0
    ) meta
), normalized AS (
    -- Only Claude excludes caches from reported input.
    SELECT *, CASE WHEN separate_cache THEN p ELSE GREATEST(p - cr - cw, 0) END AS noncache_input,
              CASE WHEN separate_cache THEN p + c + cr + cw ELSE p + c END AS normalized_total
    FROM source
)
