---
inclusion: always
---

# Tech stack and engineering rules

## Stack
1. Scanner: Python 3.12+, boto3, packaged as a CLI (`zombiescope scan --regions all --out report.json`). Tests with pytest and Hypothesis (property-based tests).
2. Web app: TypeScript, React, Vite. Static build only, no server required to view a report. Tests with Vitest and fast-check.
3. Report format: one versioned JSON schema (`schema/report.schema.json`) shared by scanner and web app. The scanner validates its output against it; the web app validates its input against it.
4. Coroner (explanations): runs inside the scanner on the user's machine (`zombiescope scan --coroner`). The default is a rule-based coroner that needs no AI and costs nothing. An AI coroner is optional and uses the user's own provider and key through the adapter. The coroner only ever sees sanitized fields (type, size, age, evidence, region), never credentials, account IDs or ARNs.
5. Hosting for the public demo: static build on GitHub Pages (free). No server, no paid service. The demo report ships with the site.
6. Tests never call real AWS. Use moto to mock AWS APIs.

## AI provider rule (must follow)
1. Every LLM call goes through one adapter module: `coroner/llm_adapter.py`. No other file imports a model SDK or names a model.
2. Provider and model come from environment variables: `LLM_PROVIDER` (default `none`), `LLM_MODEL` (for bedrock, e.g. `amazon.nova-lite-v1:0`), `LLM_REGION`.
3. Supported providers in the adapter: `bedrock` (Amazon Bedrock Converse API), `anthropic`, `gemini`, and `none` (returns a rule-based explanation with no AI). Switching provider must need only an env change.
4. Do not add OpenAI.
5. If the provider fails or times out, fall back to the rule-based explanation. The UI must never break because AI is unavailable.

## Safety rules for code that touches AWS
1. Only call AWS APIs whose operation name starts with Describe, List or Get. A test enforces this by scanning the scanner source for boto3 calls.
2. Never hardcode credentials. Use the default boto3 credential chain.
3. Respect API throttling with retries and backoff; cap concurrency per region.
4. Treat any API error for a region as "region skipped" with a reason in the report, not as a crash.

## Cost data
1. Prices live in `scanner/zombiescope/prices/*.json`, one file per service, with the source URL and the date captured.
2. Monthly cost math is a pure function so it can be property-tested (non-negative, monotonic in size and hours, region multiplier applied once).

## Code style
1. Small pure functions, typed (mypy strict for the scanner, TypeScript strict for the web app).
2. Every detector rule is one file with: id, resource type, evidence it needs, the rule, a price function, and an exorcism template.
3. User-facing text in English. Keep theme words next to plain words, for example "Tombstone (unused resource)".
