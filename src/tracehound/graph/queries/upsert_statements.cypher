// does: merges one Statement node per row by key and sets its label, date (YYYY-MM-DD), primary_id (document id of its primary URL, or null) and patterns; the same rows give the same graph
// params: $rows
// mode: write
UNWIND $rows AS r
MERGE (st:Statement {key: r.key})
SET st.label = r.label,
    st.date = r.date,
    st.primary_id = r.primary_id,
    st.patterns = r.patterns
