---
inclusion: always
---

# Repository structure

```
/.kiro/            Kiro specs, steering, hooks, agents, scripts (must stay committed)
/scanner/          Python CLI that scans AWS read-only and writes report.json
  zombiescope/
    detectors/     one file per zombie rule
    coroner/       rule-based coroner (rule_based.py)
    prices/        price tables (JSON) with source and date
    report.py      builds and validates the report
    scan.py        multi-region scan orchestration
    redact.py      display-id hashing
    retry.py       throttling retry helper (used by every detector)
    cli.py         command line entry point
    resources.py   loads the packaged price tables and schema
    schema/        packaged copy of report.schema.json
  tools/           demo report generator, demo report check (check_demo.py), price refresh, schema check, simulated-account server for trying the CLI (demo_moto_server.py)
  tests/
/web/              React + Vite graveyard app (static)
  src/
  public/demo/     synthetic demo report used by the live demo
/schema/           report.schema.json shared by scanner and web
/docs/             kiro-usage-log.md (how Kiro was used)
```

## Not built in this version
1. A top-level `/coroner/` directory and an AI coroner via `llm_adapter.py`. The rule-based coroner lives inside the scanner package.
2. Screenshots and an architecture diagram in `/docs/`.

## Conventions
1. A new detector needs: the detector file, a price entry, a unit test, a property test for its cost function, and a demo record in `web/public/demo/report.json` (regenerate it with `scanner/tools/make_demo_report.py`).
2. Schema changes bump `schema_version` and update both scanner and web validators in the same change.
3. No real account data in the repository. Demo data is synthetic; fake IDs follow the pattern `vol-demo0001`.
