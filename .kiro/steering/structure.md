---
inclusion: always
---

# Repository structure

```
/.kiro/            Kiro specs, steering, hooks, agents (must stay committed)
/scanner/          Python CLI that scans AWS read-only and writes report.json
  zombiescope/
    detectors/     one file per zombie rule
    prices/        price tables (JSON) with source and date
    report.py      builds and validates the report
    cli.py         command line entry point
  tests/
/web/              React + Vite graveyard app (static)
  src/
  public/demo/     synthetic demo report used by the live demo
/coroner/          rule-based coroner + optional AI coroner via llm_adapter.py
/schema/           report.schema.json shared by scanner and web
/docs/             screenshots, architecture diagram, how Kiro was used
```

## Conventions
1. A new detector needs: the detector file, a price entry, a unit test, a property test for its cost function, and a demo record in `web/public/demo/report.json`.
2. Schema changes bump `schema_version` and update both scanner and web validators in the same change.
3. No real account data in the repository. Demo data is synthetic; fake IDs follow the pattern `vol-demo0001`.
