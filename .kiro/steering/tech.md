---
inclusion: always
---

# Tech stack and engineering rules

## Stack (as built)
1. Scanner: Python 3.12+, boto3, packaged as a CLI (`zombiescope scan --regions all --out report.json`). Tests with pytest and Hypothesis (property-based tests).
2. Web app: TypeScript, React, Vite. Static build only, no server required to view a report. Tests with Vitest and fast-check.
3. Report format: one versioned JSON schema (`schema/report.schema.json`) shared by scanner and web app. The scanner validates its output against it; the web app validates its input against it.
4. Coroner (explanations): the rule-based coroner lives in `scanner/zombiescope/coroner/rule_based.py` and runs inside the scanner on the user's machine (`zombiescope scan --coroner`). It needs no AI and costs nothing. It reads only the finding fields; with `--redact` (the default) those hold no raw resource IDs or ARNs.
5. Hosting for the public demo: a static build (`BASE_PATH` sets the base path) that any static host can serve, for example GitHub Pages. The demo report ships with the site. `npm run deploy` in `web/` (gh-pages -d dist) publishes a local build; a CI deploy workflow (.github/workflows) is not built in this version.
6. Tests never call real AWS. Use moto to mock AWS APIs.
7. Redaction: `--redact` (default) hashes resource IDs into `display_id`; `--no-redact` uses raw IDs. The setting is passed from the CLI through `scan_all` into every detector.

## AI provider rule
Not built in this version. There is no `coroner/llm_adapter.py`, no model SDK dependency and no `LLM_PROVIDER`, `LLM_MODEL` or `LLM_REGION` handling. If an AI coroner is added later, these rules apply:
1. Every LLM call goes through one adapter module. No other file imports a model SDK or names a model.
2. Provider and model come from environment variables, so switching provider needs only an env change.
3. Do not add OpenAI.
4. If the provider fails or times out, fall back to the rule-based explanation.

## Safety rules for code that touches AWS
1. Only call AWS APIs whose operation name starts with Describe, List or Get. `scanner/tests/test_read_only.py` enforces this by scanning the scanner source for method calls that start with a mutating verb.
2. Never hardcode credentials. Use the default boto3 credential chain.
3. Concurrency is capped: `scan_all` runs at most 5 regions at a time. A retry-with-backoff helper in `scanner/zombiescope/retry.py` (`aws_call`, `paginate_all`) wraps every AWS call the detectors make and the region discovery call: up to 5 retries on throttling, waiting 1, 2, 4, 8 and 16 s. Throttling that outlasts the retries drops that detector (or skips the region when every detector in it is throttled or denied).
4. An access-denied, authentication, opt-in or unreachable-endpoint problem that makes a whole region unreadable (authentication failure, opt-in required, unreachable endpoint, or every detector failed (denied, throttled or any other error)) is recorded as "region skipped" with a reason in the report, not a crash; a skipped region contributes no findings. Access denied or throttling on only some detectors, and any other error in one detector, skips only that detector: it is listed in `meta.detectors_failed` and the other detectors' findings are kept. Missing credentials stop the scan with exit code 1.

## Cost data
1. Prices live in `scanner/zombiescope/prices/*.json` (`ebs`, `ec2`, `eip`, `elb`, `nat`), each with the source and the date captured.
2. Monthly cost math is a pure static method on each detector, covered by property tests.

## Code style
1. Small pure functions, typed. mypy strict for the scanner and TypeScript strict for the web app are the targets. A mypy run is not part of the standard checks.
2. Every detector is one file in `scanner/zombiescope/detectors/` with: detector id, resource type, a `detect` method, a `monthly_cost` price function and an `exorcism` script template.
3. User-facing text in English. Keep theme words next to plain words, for example "Tombstone (unused resource)".
