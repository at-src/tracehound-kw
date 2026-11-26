// returns: the id of each Document whose canonical_url equals $url or whose copy_urls holds $url, with matched_by ("canonical" or "copy"); canonical matches first, then by id
// params: $url
// mode: read
MATCH (d:Document)
WHERE d.canonical_url = $url OR $url IN coalesce(d.copy_urls, [])
WITH d, CASE WHEN d.canonical_url = $url THEN 'canonical' ELSE 'copy' END AS matched_by
RETURN d.id AS id, matched_by
ORDER BY CASE matched_by WHEN 'canonical' THEN 0 ELSE 1 END, id
