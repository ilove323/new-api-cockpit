-- Report only: one row per tariff in each user/model/KEY bucket.
tier_buckets AS (
    SELECT user_id, username, token_id, token_name, model_name,
        COALESCE(tariff[1],'') AS matched_tier, group_name, group_ratio,
        json_object(ARRAY['matched_tier','expr_b64','model_price','model_ratio',
                 'completion_ratio','cache_ratio','cache_creation_ratio_5m','cache_creation_ratio',
                 'billing_unit','fixed_price','request_rules','usage_facts','plugin_key','usage_semantic','normalized_media'],tariff) AS price_snapshot,
        BOOL_OR(metadata_invalid OR cr<0 OR cw<0 OR group_ratio<0
          OR group_ratio IN ('NaN'::numeric,'Infinity'::numeric,'-Infinity'::numeric)) AS metadata_invalid,
        COUNT(*) AS request_count,
        SUM(p) AS raw_input_tokens,
        SUM(noncache_input) AS input_tokens,
        SUM(c) AS output_tokens,
        SUM(cw) AS cache_write_tokens,
        SUM(write_1h_tokens) AS write_1h_tokens,
        SUM(write_12h_tokens) AS write_12h_tokens,
        SUM(image_input_tokens) AS image_input_tokens,
        SUM(image_cache_tokens) AS image_cache_tokens,
        SUM(image_output_tokens) AS image_output_tokens,
        SUM(audio_input_tokens) AS audio_input_tokens,
        SUM(audio_output_tokens) AS audio_output_tokens,
        SUM(priced_input) AS priced_input,
        SUM(priced_output) AS priced_output,
        SUM(priced_read) AS priced_read,
        SUM(priced_write) AS priced_write,
        SUM(image_count) AS image_count,
        SUM(cr) AS cache_read_tokens,
        SUM(noncache_input) AS pricing_input_tokens,
        SUM(normalized_total) AS total_tokens,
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
       write_1h_tokens, write_12h_tokens, image_input_tokens, image_cache_tokens, image_output_tokens, audio_input_tokens, audio_output_tokens, image_count, priced_input, priced_output, priced_read, priced_write,
       amount, latest[1] AS latest_at, latest[2] AS latest_id
FROM tier_buckets
