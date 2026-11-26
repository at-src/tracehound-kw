// returns: one row per Claim carried by a dated counted Document: key, label, first_date (earliest carrier date), first (the carriers dated first_date with the earliest timestamp among them, coalesce(published_at, date + 'T23:59:59Z'), several when they tie), same_day (the other carriers dated first_date, by timestamp then id) and carriers (the base: dated counted carriers); each item holds id, source, ts, how, copies, estimated, headline and url; ordered by first_date and key, at most $limit rows
// params: $limit
// mode: read
MATCH (c:Claim)<-[k:CARRIES]-(d:Document {counted: true})
WHERE d.date IS NOT NULL
OPTIONAL MATCH (s:Source)-[:PUBLISHED]->(d)
WITH c, k, d, s, coalesce(d.published_at, d.date + 'T23:59:59Z') AS ts
ORDER BY ts, d.id
WITH c, min(d.date) AS first_date,
     collect({id: d.id, source: s.key, ts: ts, how: k.how, copies: coalesce(d.copies, 0),
              estimated: coalesce(d.date_estimated, false), headline: d.headline, url: d.url,
              date: d.date}) AS items
WITH c, first_date, items,
     reduce(m = null, x IN items |
            CASE WHEN x.date = first_date AND (m IS NULL OR x.ts < m) THEN x.ts ELSE m END) AS first_ts
RETURN c.key AS key, c.label AS label, first_date,
       [x IN items WHERE x.date = first_date AND x.ts = first_ts |
        {id: x.id, source: x.source, ts: x.ts, how: x.how, copies: x.copies, estimated: x.estimated,
         headline: x.headline, url: x.url}] AS first,
       [x IN items WHERE x.date = first_date AND x.ts <> first_ts |
        {id: x.id, source: x.source, ts: x.ts, how: x.how, copies: x.copies, estimated: x.estimated,
         headline: x.headline, url: x.url}] AS same_day,
       size(items) AS carriers
ORDER BY first_date, key
LIMIT $limit
