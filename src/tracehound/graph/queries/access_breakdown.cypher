// returns: one row per access route ('direct' when not recorded, 'archived' for archived copies) and text status ('none' when not recorded) of counted Documents: access, text_status, documents and estimated_dates (those with an estimated date); ordered by access, then text_status
// params: none
// mode: read
MATCH (d:Document {counted: true})
WITH coalesce(d.access, 'direct') AS access, coalesce(d.text_status, 'none') AS text_status, d
RETURN access, text_status, count(d) AS documents,
       sum(CASE WHEN coalesce(d.date_estimated, false) THEN 1 ELSE 0 END) AS estimated_dates
ORDER BY access, text_status
