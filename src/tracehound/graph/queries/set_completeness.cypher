// does: adds each row's count changes for one generation to the cumulative completeness counts on Source r.key, and sets its unreadable reasons, found-by counts and discovery methods (JSON text), access status, access note and archive fallback flag; rows whose source is missing are skipped
// params: $rows
// mode: write
UNWIND $rows AS r
MATCH (s:Source {key: r.key})
SET s.listed                          = coalesce(s.listed, 0) + r.listed,
    s.skipped_window                  = coalesce(s.skipped_window, 0) + r.skipped_window,
    s.skipped_window_after_extraction = coalesce(s.skipped_window_after_extraction, 0) + r.skipped_window_after_extraction,
    s.skipped_prefilter               = coalesce(s.skipped_prefilter, 0) + r.skipped_prefilter,
    s.skipped_cap                     = coalesce(s.skipped_cap, 0) + r.skipped_cap,
    s.skipped_known                   = coalesce(s.skipped_known, 0) + r.skipped_known,
    s.attempted                       = coalesce(s.attempted, 0) + r.attempted,
    s.unreadable                      = coalesce(s.unreadable, 0) + r.unreadable_total,
    s.extracted                       = coalesce(s.extracted, 0) + r.extracted,
    s.not_relevant                    = coalesce(s.not_relevant, 0) + r.not_relevant,
    s.copies                          = coalesce(s.copies, 0) + r.copies,
    s.undated                         = coalesce(s.undated, 0) + r.undated,
    s.estimated_dates                 = coalesce(s.estimated_dates, 0) + r.estimated_dates,
    s.read_full                       = coalesce(s.read_full, 0) + r.read_full,
    s.read_partial                    = coalesce(s.read_partial, 0) + r.read_partial,
    s.read_archived                   = coalesce(s.read_archived, 0) + r.read_archived,
    s.archive_missed                  = coalesce(s.archive_missed, 0) + r.archive_missed,
    s.unreadable_reasons              = r.unreadable_reasons,
    s.found_by_counts                 = r.found_by_counts,
    s.discovery                       = r.discovery,
    s.access_status                   = coalesce(r.access_status, s.access_status),
    s.access_note                     = coalesce(r.access_note, s.access_note),
    s.archive_fallback                = r.archive_fallback
