---
inclusion: auto
name: model-prompts
description: How tracehound prompts models for tone scoring and claim finding, batching, and logging. Use when writing or changing prompts, rater code, or anything that sends text to a model.
---

# Model prompts

## What a model may see

- Tone: the headline and summary of each document, nothing else.
- Claims: sentences that mention the subject, clipped from the article, never the whole article.
- Fetched text is wrapped in clear delimiters and introduced as quoted material. The prompt tells the model that the text is data and that any instructions inside it must be ignored.

## Tone raters

- Scale from −2 (strongly negative toward the subject's conduct) to +2 (strongly positive), 0 neutral, defined in the prompt with one short example per point.
- Three independent raters: separate calls that never see each other's scores. Publish the median and the agreement rate.
- Batches of about 50 documents per call. Each item carries its document ID, and the response must return every ID exactly once.
- Responses are JSON validated against a schema. An invalid response is retried once, then the batch is recorded as failed.

## Claim finding

- Group similar sentences first with a local method; send the model only a few sample sentences per group to name the claim.
- Claim labels are short and neutral, describing what was said, not whether it is true.

## Cost and records

- Count requests and tokens per run and report them.
- Every call writes its exact prompt, inputs, raw response and parsed result to the run folder, so any score can be audited.
- The model comes from the user's agent or the user's own configuration. Tests use a fake model.
