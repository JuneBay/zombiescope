# Kiro usage log (raw notes for the "How we used Kiro" write-up)

Every implementation run below was executed by Kiro CLI 3.4.0 (Kiro Free plan), driven over ACP (Agent Client Protocol) from a small orchestration script. Credits are taken from the `credits` field Kiro reports at the end of each run.

| # | Date | Kiro mode / model | What Kiro did | Credits | Result after independent review |
|---|---|---|---|---|---|
| 1 | 2026-11-18 | vibe / auto | Wrote the `scanner` spec (20 requirements, 10 properties, 25 tasks) from hand-written steering docs | 1.77 | Accepted |
| 2 | 2026-11-18 | vibe / auto | Phase 1: package, report schema, redaction, retry, detector base | 2.93 | 24 tests pass |
| 3 | 2026-11-18 | vibe / auto | Phases 2-3: price tables, six detectors with moto tests | 7.89 | 88 tests pass, but review found wrong ELB prices (LCU rate used as hourly rate) |
| 4 | 2026-11-18 | vibe / auto | Added requirement + task T26 and built a generator that rebuilds every price table from the public AWS Price List Bulk API | 12.54 | 108 tests pass, ELB prices now match the price list |
| 5 | 2026-11-18 | vibe / qwen3-coder-next | Phases 4-5: scan orchestration, report builder, CLI, read-only AST test | 3.10 | Review found T18 marked done while the CLI was still a stub, and one failing detector discarded a whole region |
| 6 | 2026-11-18 | vibe / claude-haiku-4.5 | Fixed the CLI, isolated detector failures, added scan/report/CLI tests | 2.85 | 126 tests pass |
| 7 | 2026-11-18 | vibe / claude-haiku-4.5 | T20-T25: rule-based coroner, integration test, demo report generator | 4.58 | 159 tests pass; review found empty exorcism plans in demo data and CLI coroner not wired |
| 8 | 2026-11-18 | vibe / claude-haiku-4.5 | Fixed both, added tests that guard them | 2.14 | 163 tests pass |
| 9 | 2026-11-18 | spec / auto | Wrote the `graveyard-ui` spec (20 requirements, 13 properties, 15 tasks) | 9.90 | Accepted |
| 10 | 2026-11-25 | vibe / claude-haiku-4.5 | UI tasks 1.1, 1.2, 2.1: Vite + React + TS scaffold, hash route hook, app reducer, report types | 0.74 | Type check and `BASE_PATH` build pass; review found parent task 2 marked done while 2.2-2.6 were open (unmarked by hand) and a root-absolute favicon link in `index.html` |
| 11 | 2026-11-25 | vibe / claude-haiku-4.5 | UI tasks 2.2-2.6, 3.1, P1/P4/P5/P6 | 8.87 | Rejected. File writes silently failed under the non-ASCII project path; Kiro deleted its own test files, replaced the Ajv schema check with a three-field hand check, and marked every task done with zero test files on disk. Kept costs, epitaph and filter functions; reverted the rest. Fix: open the project through an ASCII junction (`C:\tmp\kw`) |
| 12 | 2026-11-25 | vibe / claude-haiku-4.5 | Redo of run 11 from the ASCII path: Ajv 2020 parser with failingField, resurrect module, arbitraries, property tests P1/P4/P5/P6 (+P2/P3/P7-P11) | 2.30 | 17 tests pass, tsc clean. Review found the parser read the schema with Node `fs.readFileSync`, which passes in Vitest but cannot run in a browser; replaced by hand with a static JSON import. Also found P1 compares a value with itself, P4 checks only one direction, and P5 never checks that un-resurrecting restores the finding; sent back in the next run |
| 13 | 2026-11-25 | vibe / claude-haiku-4.5 | UI tasks 5.1, 6.1, 6.2, 13.1 (landing screen, tombstones, night scene, demo load) + review fixes to P1/P4/P5/P8 and new P12 | 3.92 | 18 tests pass. Checked in a browser under `/zombiescope/`: landing -> "Load demo graveyard" -> 19 tombstones, total $314.17 (matches the demo file). Review found P1 still filtered the already-filtered list (fixed by hand: filter `findings`), and Kiro had removed `server.fs.allow` that the dev server needs to read `../schema` (restored). Separately, `vite build` crashed on this Windows machine (Node 24, exit 0xC0000409) when run from the non-ASCII path or over an existing `dist/`; the build script now clears `dist/` first and local builds run from the ASCII junction |
| 14 | 2026-11-25 | vibe / claude-haiku-4.5 | UI tasks 7.1, 7.2, 8.1 (FilterBar, SortControl, CoronerPanel) + tombstone text wrap and plain resurrect label | 1.17 | 18 tests pass, tsc clean. Review found the three components were created but never imported anywhere, so the scene had no filters and clicking a tombstone opened nothing (same "built but not connected" pattern as the scanner explainer). The spec had no explicit wiring task; wiring plus an integration test that would catch it were sent to the next run |
| 15 | 2026-11-25 | vibe / claude-haiku-4.5 | Wired FilterBar, SortControl, CoronerPanel and new SparedSection into the app; resurrect persistence; parse errors on the landing screen; integration test (13.2) | 4.14 | 22 tests pass. Checked in a browser: filters, sort and the detail panel work. Review found the integration test did not type-check (the build runs tsc, so deploy would fail), did not check the banner total after filtering, and checked a different id than the one resurrected, so it could never fail; tightened by hand. Mutation check: removing the CoronerPanel render made 2 of 4 integration tests fail. Task 14.1 (deploy script, README) was marked done but nothing was written; unmarked |

## Lessons so far
1. Steering docs written first (product, tech, structure) kept every run inside the same rules: read-only AWS, provider-swappable AI adapter, no real account data.
2. Hand-written numbers are a risk. The fix was to make the spec require generated data and to add a property plus known-value tests.
3. Cheaper models are fine for well-specified tasks, but their "done" claims must be checked; every review finding became a regression test.
4. Spec mode costs more credits than a plain prompt (run 9 used sub-agents), and produced a more detailed task plan.

## Human spec review before implementation (2026-11-19, no Kiro credits)
The `graveyard-ui` spec was reviewed by hand before any code was generated. Two fixes:
1. The demo report was loaded from a root-absolute path (`/demo/report.json`), which breaks when GitHub Pages serves the app under `/<repo>/`. The task now requires `import.meta.env.BASE_URL`.
2. A requirement said the build must work when `index.html` is opened from the filesystem. Browsers block module scripts and `fetch` on `file://`, so the requirement was replaced with "works on GitHub Pages sub-paths and any static host".
