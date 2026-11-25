# Implementation Plan: Graveyard UI

## Overview

Build a purely static React + TypeScript + Vite single-page application that reads a ZombieScope
report JSON in the browser and renders findings as tombstones in an animated graveyard.
All state management is handled by a single `useReducer` at the root; pure utility functions
drive every data transformation and are covered by fast-check property-based tests.

## Tasks

- [x] 1. Project scaffold
  - [x] 1.1 Initialise Vite + React + TypeScript project under `web/`, configure `vite.config.ts`
    with `base: process.env.BASE_PATH ?? "/"` and `build.outDir: "dist"`, add `tsconfig.json`
    with `strict: true`.
    - Create `web/vite.config.ts`, `web/tsconfig.json`, `web/package.json`.
    - Add `vitest` and `fast-check` dev dependencies; add `test` script (`vitest --run`).
    - _Satisfies: REQ-GU-001_
  - [x] 1.2 Implement the `useHashRoute` hook and top-level `AppState` / `AppAction` reducer.
    - Note: the reducer is built and used by `App.tsx`. `web/src/hooks/useHashRoute.ts` exists but is not used by any component; the app has no hash routing in this version.
    - Create `web/src/hooks/useHashRoute.ts` and `web/src/state/appReducer.ts`.
    - Export `AppState`, `FilterState`, `SortKey`, and all action types.
    - _Satisfies: REQ-GU-001_

- [x] 2. Schema types and pure library functions
  - [x] 2.1 Create TypeScript interfaces mirroring `schema/report.schema.json`.
    - Create `web/src/types/report.ts` with `Report`, `Finding`, `Meta`, `Coroner`,
      `SkippedRegion`, `StoneSize`, `MossLevel`, `ParseResult`, `ParseError`.
    - _Satisfies: REQ-GU-003_
  - [x] 2.2 Implement `parseReport` and `Schema_Validator` using Ajv v8.
    - Create `web/src/lib/parser.ts`; wire in `schema/report.schema.json` as a static import.
    - `parseReport` must return a `ParseResult` discriminated union and never throw.
    - _Satisfies: REQ-GU-003_
  - [x] 2.3 Implement `computeTotalCost`, `scaleStoneToCost`, `scaleAgeToMoss`.
    - Create `web/src/lib/costs.ts`.
    - _Satisfies: REQ-GU-004, REQ-GU-011_
  - [x] 2.4 Implement `applyFilters` and `sortFindings`.
    - Create `web/src/lib/filters.ts`.
    - _Satisfies: REQ-GU-020, REQ-GU-021_
  - [x] 2.5 Implement resurrect helpers: `resurrect`, `unresurrect`, `isResurrected`,
    `serialiseStore`, `deserialiseStore`.
    - Create `web/src/lib/resurrect.ts`.
    - _Satisfies: REQ-GU-040, REQ-GU-041_
  - [x] 2.6 Implement `formatEpitaph` pure helper.
    - Add to `web/src/lib/epitaph.ts`; returns the four required tombstone fields as a typed object.
    - _Satisfies: REQ-GU-013_

- [ ] 3. Property-based tests for all pure functions
  - [x] 3.1 Write shared fast-check arbitraries (`arbitraryFinding`, `arbitraryValidReport`,
    `arbitraryFilterState`, `arbitraryResurrectStore`, `arbitraryMissingFieldReport`).
    - Create `web/src/lib/__tests__/arbitraries.ts`.
  - [x]* 3.2 Write property test for P1 (cost total integrity).
    - **Property 1: computeTotalCost(applyFilters(…)) equals sum of surviving findings' costs**
    - **Validates: Requirements 4.3**
    - File: `web/src/lib/__tests__/costs.property.test.ts`
  - [x]* 3.3 Write property test for P2 (stone size monotonicity).
    - **Property 2: scaleStoneToCost(c1) ≤ scaleStoneToCost(c2) for c1 ≤ c2**
    - **Validates: Requirements 5.1**
    - File: `web/src/lib/__tests__/costs.property.test.ts`
  - [x]* 3.4 Write property test for P3 (age effect monotonicity).
    - **Property 3: scaleAgeToMoss(a1) ≤ scaleAgeToMoss(a2) for a1 ≤ a2**
    - **Validates: Requirements 6.1**
    - File: `web/src/lib/__tests__/costs.property.test.ts`
  - [x]* 3.5 Write property test for P4 (filter exclusivity).
    - **Property 4: every result of applyFilters satisfies all active predicates**
    - **Validates: Requirements 8.4, 8.5**
    - File: `web/src/lib/__tests__/filters.property.test.ts`
  - [x]* 3.6 Write property test for P5 (resurrect isolation).
    - **Property 5: a resurrected display_id never appears in applyFilters results**
    - **Validates: Requirements 13.3, 14.2**
    - File: `web/src/lib/__tests__/filters.property.test.ts`
  - [x]* 3.7 Write property test for P6 (parser safety — never throws).
    - **Property 6: parseReport(anything) always returns a ParseResult, never throws**
    - **Validates: Requirements 3.4, 20.5**
    - File: `web/src/lib/__tests__/parser.property.test.ts`
  - [x]* 3.8 Write property test for P7 (parser schema rejection).
    - **Property 7: objects missing required top-level fields return ok:false with failingField set**
    - **Validates: Requirements 3.3, 20.4**
    - File: `web/src/lib/__tests__/parser.property.test.ts`
  - [x]* 3.9 Write property test for P8 (cost non-negativity).
    - **Property 8: computeTotalCost returns ≥ 0 for any array of non-negative costs**
    - **Validates: Requirements 4.3**
    - File: `web/src/lib/__tests__/costs.property.test.ts`
  - [x]* 3.10 Write property test for P9 (filter idempotency).
    - **Property 9: applyFilters(applyFilters(findings, f, s), f, s) equals applyFilters(findings, f, s)**
    - **Validates: Requirements 8.4**
    - File: `web/src/lib/__tests__/filters.property.test.ts`
  - [x]* 3.11 Write property test for P10 (resurrect/un-resurrect round-trip).
    - **Property 10: unresurrect(id, resurrect(id, store)) equals original store when id was absent**
    - **Validates: Requirements 14.2**
    - File: `web/src/lib/__tests__/resurrect.property.test.ts`
  - [x]* 3.12 Write property test for P11 (sort order monotonicity).
    - **Property 11: sortFindings produces non-increasing sequences for both sort keys**
    - **Validates: Requirements 9.1, 9.2**
    - File: `web/src/lib/__tests__/filters.property.test.ts`
  - [x]* 3.13 Write property test for P12 (epitaph completeness).
    - **Property 12: formatEpitaph(finding) contains resource_type, display_id, region, and "$X / month (estimate)"**
    - **Validates: Requirements 7.1**
    - File: `web/src/lib/__tests__/epitaph.property.test.ts`
  - [x]* 3.14 Write property test for P13 (parser round-trip integrity).
    - **Property 13: parseReport(JSON.parse(JSON.stringify(report))) deep-equals original report**
    - **Validates: Requirements 20.1, 20.2**
    - File: `web/src/lib/__tests__/parser.property.test.ts`

- [ ] 4. Checkpoint — Ensure all pure-function tests pass
  - Run `vitest --run` and confirm all property tests pass. Ask the user if anything is unclear before continuing.

- [ ] 5. Landing screen component
  - [x] 5.1 Implement `LandingScreen` component with "Enter the graveyard" heading, two entry-point
    buttons, a drag-and-drop zone, and `parseError` display.
    - Create `web/src/components/LandingScreen.tsx` and `web/src/components/LandingScreen.module.css`.
    - Buttons must be keyboard-accessible (Tab, Enter, Space); drop zone accepts `.json` files only.
    - _Satisfies: REQ-GU-002_
  - [ ]* 5.2 Write unit tests for `LandingScreen`.
    - Verify heading text, both buttons render, parseError message renders.
    - File: `web/src/components/__tests__/LandingScreen.test.tsx`
    - _Satisfies: REQ-GU-002_

- [ ] 6. Tombstone component and GraveyardScene layout
  - [x] 6.1 Implement `Tombstone` component: SVG/div scaled by `StoneSize`, weathered by `MossLevel`,
    epitaph fields, Resurrect button, `tabIndex={0}`, Enter/Space activation.
    - Create `web/src/components/Tombstone.tsx` and `web/src/components/Tombstone.module.css`.
    - Include the on-screen size legend (maps size tiers to cost ranges, labelled "Tombstone (unused resource)").
    - _Satisfies: REQ-GU-010, REQ-GU-011, REQ-GU-012, REQ-GU-013, REQ-GU-050_
  - [x] 6.2 Implement `GraveyardScene` with night-scene background (moon, animated fog), `CostBanner`
    ("monthly haunting cost (total estimate)" + "Costs are estimates" disclaimer), and `TombstoneGrid`.
    - Create `web/src/components/GraveyardScene.tsx`, `CostBanner.tsx`, and matching CSS modules.
    - Derive `visibleFindings` via `applyFilters` → `sortFindings`; render one `Tombstone` per entry.
    - _Satisfies: REQ-GU-010, REQ-GU-011_
  - [ ]* 6.3 Write unit tests for `Tombstone` and `GraveyardScene`.
    - Tombstone: epitaph contains all four required fields; resurrect button present.
    - GraveyardScene: renders correct number of tombstones for a mock report.
    - File: `web/src/components/__tests__/Tombstone.test.tsx`
    - _Satisfies: REQ-GU-013_

- [x] 7. FilterBar and SortControl components
  - [x] 7.1 Implement `FilterBar` with region multi-select, resource-type multi-select, and min/max
    USD inputs; derive option lists from `report.findings`.
    - Create `web/src/components/FilterBar.tsx` and `FilterBar.module.css`.
    - All controls keyboard-accessible (Tab, Enter/Space).
    - _Satisfies: REQ-GU-020, REQ-GU-022_
  - [x] 7.2 Implement `SortControl` with "Cost (highest first)" and "Age (oldest first)" options.
    - Create `web/src/components/SortControl.tsx`.
    - _Satisfies: REQ-GU-021, REQ-GU-022_
  - [ ]* 7.3 Write unit tests for `FilterBar` and `SortControl`.
    - FilterBar: region and type lists derived correctly; onChange fires on change.
    - SortControl: both options present; onChange fires on selection.
    - File: `web/src/components/__tests__/FilterBar.test.tsx`
    - _Satisfies: REQ-GU-020, REQ-GU-021_

- [x] 8. CoronerPanel component
  - [x] 8.1 Implement `CoronerPanel` as a modal/drawer: renders `cause_of_death`, `risk`,
    `check_first[]`, `evidence[]`; "No coroner report available." fallback; exorcism plan in
    `<code>` labelled "Exorcism plan (cleanup script)"; copy-to-clipboard button; focus
    management (focus-in on open, focus-return on close); "Review before running" notice.
    - Create `web/src/components/CoronerPanel.tsx` and `CoronerPanel.module.css`.
    - _Satisfies: REQ-GU-030, REQ-GU-031, REQ-GU-050_
  - [ ]* 8.2 Write unit tests for `CoronerPanel`.
    - Full coroner fields rendered; "No coroner report available." for null coroner;
      `<code>` block present; dual label "Exorcism plan (cleanup script)" present.
    - File: `web/src/components/__tests__/CoronerPanel.test.tsx`
    - _Satisfies: REQ-GU-030, REQ-GU-031_

- [ ] 9. Resurrect action and SparedSection component
  - [x] 9.1 Wire the `resurrect` / `unresurrect` actions into the `AppReducer`; persist to and
    hydrate from `localStorage` using `serialiseStore` / `deserialiseStore` (silent fallback
    on quota error).
    - Modify `web/src/state/appReducer.ts`.
    - _Satisfies: REQ-GU-040, REQ-GU-041_
  - [x] 9.2 Implement `SparedSection` component with "Spared (intentionally alive)" heading,
    per-finding tagging command (`aws ec2 create-tags …` for EC2), and un-resurrect button.
    - Create `web/src/components/SparedSection.tsx` and `SparedSection.module.css`.
    - _Satisfies: REQ-GU-040, REQ-GU-041_
  - [ ]* 9.3 Write unit tests for `SparedSection`.
    - Correct tagging command rendered for an EC2 finding; un-resurrect button triggers handler.
    - File: `web/src/components/__tests__/SparedSection.test.tsx`
    - _Satisfies: REQ-GU-040_

- [ ] 10. Checkpoint — Ensure all component tests pass
  - Run `vitest --run` and confirm all unit tests pass. Ask the user if anything is unclear before continuing.

- [ ] 11. Accessibility pass
  - [x] 11.1 Apply WCAG 2.1 AA colour tokens in `web/src/styles/tokens.css`; verify contrast for
    normal text (≥ 4.5:1) and large text (≥ 3:1).
    - _Satisfies: REQ-GU-051_
  - [x] 11.2 Implement `MotionToggle` component and wire `motionReduced` state into fog and
    tombstone-entrance CSS animations via a `data-reduced-motion` attribute; also honour
    `prefers-reduced-motion` media query via a `useMediaQuery` hook.
    - Create `web/src/components/MotionToggle.tsx` and `web/src/hooks/useMediaQuery.ts`.
    - _Satisfies: REQ-GU-052_
  - [ ] 11.3 Verify 375 px responsive layout: replace any fixed widths that cause horizontal scroll
    with fluid units. Automated check: CSS rule check in Vitest (no fixed width over 375 px;
    two-column grid at <= 480 px). jsdom has no layout engine, so the real 375 px layout still
    needs a manual measurement in a browser.
    - Modify relevant CSS modules as needed.
    - _Satisfies: REQ-GU-053_
  - [ ]* 11.4 Add `axe-core` automated contrast and keyboard-navigation smoke tests.
    - Install `@axe-core/react` and `@testing-library/jest-dom`; add tests to
      `web/src/components/__tests__/a11y.test.tsx`.
    - _Satisfies: REQ-GU-051, REQ-GU-022_

- [x] 12. Sound toggle
  - [x] 12.1 Implement `SoundToggle` component: labelled toggle, off by default; lazily creates
    `AudioContext`; plays short synthesised tones (Web Audio API only, no audio files) on
    tombstone activate (open) when enabled. No tone on hover.
    - Create `web/src/components/SoundToggle.tsx`.
    - _Satisfies: REQ-GU-060_
  - [x] 12.2 Write unit test for `SoundToggle`.
    - Toggle starts disabled; enabling it sets `soundEnabled` to true.
    - File: `web/src/components/__tests__/SoundToggle.test.tsx`
    - _Satisfies: REQ-GU-060_

- [ ] 13. Demo report integration and smoke tests
  - [x] 13.1 Add or verify `web/public/demo/report.json` as a valid synthetic report (19 findings,
    fake IDs following `vol-demo0001` pattern); ensure "Load demo graveyard" fetches it.
    - Modify `web/src/App.tsx` to call `fetch(`${import.meta.env.BASE_URL}demo/report.json`)` (never a
      root-absolute `/demo/...` path, which breaks under the GitHub Pages sub-path) and pipe to `parseReport`.
    - _Satisfies: REQ-GU-002, REQ-GU-003_
  - [x] 13.2 Write integration smoke tests.
    - Load demo report through `parseReport`; assert `ok: true` and `findings.length === 19`.
    - Render `<GraveyardScene>` with parsed demo report; assert 19 tombstones in the DOM.
    - Activate first tombstone; assert `CoronerPanel` opens with expected `cause_of_death`.
    - File: `web/src/integration/__tests__/demo.integration.test.tsx`
    - _Satisfies: REQ-GU-003, REQ-GU-010, REQ-GU-030_

- [ ] 14. GitHub Pages deployment config
  - [ ] 14.1 Add `gh-pages` package and a `deploy` npm script (`gh-pages -d dist`) to
    `web/package.json`; document the `BASE_PATH` env variable in `web/README.md`.
    - Modify `web/package.json`; create `web/README.md`.
    - _Satisfies: REQ-GU-001_

- [ ] 15. Final checkpoint — Ensure all tests pass
  - Run `vitest --run` and confirm every test suite passes. Ask the user if questions arise.

## Notes

- Sub-tasks marked `*` are optional and can be skipped for a faster MVP.
- Each task references specific requirements for traceability.
- Property tests (3.2–3.14) each correspond to a named property in `design.md` Correctness Properties.
- Pure functions in `web/src/lib/` must have no side effects and be fully typed under `strict: true`.
- The `CoronerPanel` and `Tombstone` focus-management contract (steal focus on open, return on close) is covered by unit tests in task 8.2.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2"] },
    { "id": 2, "tasks": ["2.1"] },
    { "id": 3, "tasks": ["2.2", "2.3", "2.4", "2.5", "2.6"] },
    { "id": 4, "tasks": ["3.1"] },
    { "id": 5, "tasks": ["3.2", "3.3", "3.4", "3.5", "3.6", "3.7", "3.8", "3.9", "3.10", "3.11", "3.12", "3.13", "3.14"] },
    { "id": 6, "tasks": ["5.1", "6.1", "6.2", "7.1", "7.2"] },
    { "id": 7, "tasks": ["5.2", "6.3", "7.3", "8.1", "9.1"] },
    { "id": 8, "tasks": ["8.2", "9.2"] },
    { "id": 9, "tasks": ["9.3", "11.1", "11.2", "11.3", "12.1"] },
    { "id": 10, "tasks": ["11.4", "12.2", "13.1"] },
    { "id": 11, "tasks": ["13.2", "14.1"] }
  ]
}
```
