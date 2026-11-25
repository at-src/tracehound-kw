---
inclusion: always
---

# Product

## What tracehound is

tracehound traces a claim through a set of dated documents that cite each other. From any document it walks **upstream** to where a claim came from and **downstream** to everyone who repeated it.

The model is the same in every domain:

**sources publish documents → documents cite documents → documents carry claims**

| Domain | Source | Document | Citation |
|---|---|---|---|
| News | Outlet | Story | Hyperlink, or attribution such as "according to X" |
| Papers | Author or lab | Paper | Reference list |
| Blogs | Writer | Post | Hyperlink |
| Forums | Account | Post or comment | Link or quote |

Version 1 ships two adapters: news (coverage of one story) and papers (a scholarly index with reference lists). The core is domain-agnostic; other domains arrive later as adapters.

## Questions it answers

- **Where did this claim come from?** Earliest documents carrying it, and the primary sources they rely on.
- **How far did it spread?** Direct and total reach downstream of a document.
- **Who reported each claim first?** The earliest document, and who else carried it the same day.
- **Which sources does the coverage lean on?** PageRank over the citation graph.
- **How was it covered?** Tone toward the subject, whether claims are stated as fact or attributed, loaded words, unnamed sources, a daily timeline and an outlet-by-outlet table.

## Who it is for

Journalists and editors, OSINT and media researchers, academics tracing how a result spread, and readers who want to see the trail behind a story.

## How people use it

- **Through their own agent.** A user asks their coding agent to trace a topic with tracehound. The agent runs tracehound's commands with its own model and web access, so no API key or account is needed.
- **From the command line**, directly.
- **By reading the report**: a static site with the citation graph, timelines, rankings and every document linked to its original.

## Principles

- **Measure, never conclude.** tracehound reports what documents say and how they cite each other. It does not call coverage a campaign, a smear or misinformation, and it does not decide who is right.
- **Show completeness.** Every report states, per source, how much was found and what could not be read.
- **Reproducible numbers.** Every figure comes from a saved query over the graph; the same graph gives the same number.
- **Small model footprint.** Scripts collect, extract, match and compute. A model sees only short text: headlines, summaries and sentences that mention the subject.
- **Published material about public subjects only.** No personal details such as addresses, family members or contact information.
- **Easy to start.** One install, one command, one report to open.
