# Neutrality check: example reports

Run on the four example reports and the sentence templates (`report/site/text.json`, `report/findings.toml`).

## Fixed

- News-only wording in templates used for every domain: the page title is now "Report on {topic}", and "Who reported each claim first" is now "Who carried each claim first". "How the subject was covered" is now "How the subject was described", and "How much of the coverage was read" is now "How much of what was found was read". "reported a denial" is now "carried a denial". Requirement 28.4 is updated to the new section titles.
- "{n} blocked reading" is now "Reading was blocked for {n}", which describes the access, not a party's act.
- The PageRank sentence now places the score before its base: "has the highest PageRank total, 0.11, among 76 ranked outlets".
- A list of first carriers named an outlet twice when two of its stories tied. Each name now appears once.
- The framing finding appeared with 0 counts when no framing had been recorded. It now appears only when framing exists.
- The run overview listed index profiles (OpenAlex, CourtListener, the files folder) among the publishing sources. It now lists only sources that published counted documents.

## Kept

- The completeness finding repeats its own figure in the partial-data clause ("0 of 21 rulings (0%) were read in full, on partial data, with 0 of 21 rulings (0%) read in full"). Requirement 27.7 requires that clause on this finding. Changing it needs a spec decision.
- Bases name different populations in one report: outlets carrying claims, ranked outlets (including cited outlets outside the run) and outlets in the run. Each figure states its base, but the nouns do not say which population each is.