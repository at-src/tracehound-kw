// returns: at most one row, the Run node of the latest generation, one column per Run property (null when absent)
// params: none
// mode: read
MATCH (r:Run)
RETURN r.id AS id, r.name AS name, r.generation AS generation, r.created_at AS created_at,
       r.adapter AS adapter, r.domain AS domain, r.topic AS topic,
       r.subject AS subject, r.aliases AS aliases,
       r.window_start AS window_start, r.window_end AS window_end, r.timezone AS timezone,
       r.event_date AS event_date, r.config_sha256 AS config_sha256,
       r.tracehound_version AS tracehound_version, r.relate_version AS relate_version,
       r.model_provider AS model_provider, r.model_name AS model_name,
       r.model_requests AS model_requests, r.model_input_tokens AS model_input_tokens,
       r.model_output_tokens AS model_output_tokens, r.model_tokens_estimated AS model_tokens_estimated,
       r.model_requests_total AS model_requests_total,
       r.model_input_tokens_total AS model_input_tokens_total,
       r.model_output_tokens_total AS model_output_tokens_total,
       r.model_failed_batches AS model_failed_batches,
       r.model_failed_batches_total AS model_failed_batches_total,
       r.tone_failed_batches AS tone_failed_batches, r.claims_failed_batches AS claims_failed_batches,
       r.claims_unnamed_groups AS claims_unnamed_groups,
       r.tone_exact_agreement AS tone_exact_agreement,
       r.tone_within_one_agreement AS tone_within_one_agreement,
       r.tone_rated_by_three AS tone_rated_by_three,
       r.analyses_ran AS analyses_ran, r.analyses_skipped AS analyses_skipped,
       r.new_documents AS new_documents,
       r.credits_resolved AS credits_resolved, r.credits_unresolved AS credits_unresolved,
       r.pagerank_iterations AS pagerank_iterations, r.pagerank_converged AS pagerank_converged,
       r.pagerank_final_delta AS pagerank_final_delta, r.pagerank_variants AS pagerank_variants,
       r.pagerank_agreement AS pagerank_agreement,
       r.language_precision AS language_precision, r.language_quality AS language_quality,
       r.archive_fallback AS archive_fallback, r.documents_archived AS documents_archived,
       r.seed_urls AS seed_urls, r.seed_listed AS seed_listed, r.seed_read AS seed_read,
       r.seed_unreadable AS seed_unreadable,
       r.linklist_name AS linklist_name, r.linklist_in_scope AS linklist_in_scope,
       r.linklist_found AS linklist_found, r.linklist_out_of_scope AS linklist_out_of_scope,
       r.linklist_invalid AS linklist_invalid,
       r.tone_prompt_sha256 AS tone_prompt_sha256, r.lexicon_sha256 AS lexicon_sha256
ORDER BY generation DESC, id DESC
LIMIT 1
