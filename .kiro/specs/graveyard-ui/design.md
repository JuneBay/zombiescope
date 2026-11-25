# Design Document — Graveyard UI

## Overview

The Graveyard UI is a purely static React + TypeScript + Vite single-page application. It reads a
ZombieScope report JSON in the browser, validates it against `schema/report.schema.json`, and
renders each finding as a tombstone in an animated night-scene graveyard. No data leaves the
browser; no server is required at runtime.

The design follows a unidirectional data-flow model: a single root state object drives all
rendering. Pure functions handle every data transformation so they can be tested in isolation with
Vitest + fast-check.

**Technology choices**

| Concern | Choice | Rationale |
|---|---|---|
| UI framework | React 18 + TypeScript strict | Required by tech rules |
| Build tool | Vite (static output) | Required by tech rules |
| Schema validation | [Ajv](https://ajv.js.org/) v8 (JSON Schema draft-2020-12) | Shares the same schema file; validates in-browser with no server round-trip |
| Property-based tests | [fast-check](https://fast-check.dev/) | Required by tech rules (Vitest + fast-check) |
| Resurrect persistence | `localStorage` | Simple, browser-native, no server needed |
| Sound effects | Web Audio API | Required by product rules (no pre-recorded audio) |
| Routing | None (one page) | The app has a single page; `App` switches between the landing screen and the graveyard with state, so any static host works |
| Styling | CSS Modules + CSS custom properties | Keeps theming variables in one place |

---

## Architecture

### Component tree

```
App
├── LandingScreen          (shown until a report is loaded)
└── GraveyardScene         (shown after a report is loaded)
    ├── SceneControls
    │   ├── FilterBar
    │   ├── SortControl
    │   ├── SoundToggle
    │   └── MotionToggle
    ├── CostBanner          (total haunting cost + "Costs are estimates" disclaimer)
    ├── TombstoneGrid
    │   └── Tombstone[]
    ├── CoronerPanel        (modal/drawer, opened on tombstone activation)
    └── SparedSection
        └── SparedCard[]
```

### Data flow

```mermaid
flowchart TD
    subgraph Input
        FileDialog["File dialog / drag-and-drop"]
        DemoButton["Load demo graveyard"]
    end

    subgraph Parse
        FileAPI["File API (browser)"]
        AjvValidate["Ajv.validate(schema, json)"]
        ParseResult["Result<Report, ParseError>"]
    end

    subgraph AppState
        RootState["AppState\n{ report, filters, sort,\n  resurrected, panelFinding,\n  soundOn, motionReduced }"]
    end

    subgraph DerivedData
        Filtered["applyFilters(findings, filters)"]
        Sorted["sortFindings(filtered, sort)"]
        Total["computeTotalCost(filtered)"]
    end

    subgraph Render
        GraveyardScene
        CoronerPanel
        SparedSection
    end

    FileDialog -->|raw File| FileAPI
    DemoButton -->|fetch BASE_URL + demo/report.json| AjvValidate
    FileAPI -->|raw text| AjvValidate
    AjvValidate --> ParseResult
    ParseResult -->|valid Report| RootState
    ParseResult -->|ParseError| ErrorMessage["Error message UI"]
    RootState --> Filtered
    Filtered --> Sorted
    Filtered --> Total
    Sorted --> GraveyardScene
    Total --> GraveyardScene
    RootState -->|panelFinding| CoronerPanel
    RootState -->|resurrected set| SparedSection
```

### Application state shape

```typescript
// Root application state — held in a single useReducer at <App>
interface AppState {
  // Phase: which screen is shown
  phase: "landing" | "graveyard" | "error";

  // Loaded report (present once a valid file is loaded)
  report: Report | null;

  // Error message shown on the landing screen if parsing fails
  parseError: string | null;

  // Filter inputs — a null value means "not set" (no filtering on that dimension)
  filters: FilterState;

  // Sort key
  sort: SortKey;

  // Set of display_ids the user has marked as intentionally alive
  resurrected: ResurrectStore;

  // The finding currently shown in the CoronerPanel; null means panel is closed
  panelFinding: Finding | null;

  // User preferences
  soundEnabled: boolean;
  motionReduced: boolean;  // true if OS prefers-reduced-motion OR toggle is on
}

type SortKey = "cost_desc" | "age_desc";

interface FilterState {
  regions: string[];          // empty = all regions
  resourceTypes: string[];    // empty = all types
  minCostUsd: number | null;
  maxCostUsd: number | null;
}

// A simple string set stored as a serialised JSON array in localStorage
type ResurrectStore = ReadonlySet<string>;
```

### Routing

The app has one page and no routing. `App` shows `LandingScreen` until a report is loaded and then `GraveyardScene`, based on `AppState.phase`. The earlier hash-routing hook (`useHashRoute`) was removed because nothing used it.

### Vite configuration

```typescript
// vite.config.ts (excerpt)
export default defineConfig({
  base: process.env.BASE_PATH ?? "/",
  build: { outDir: "dist" },
});
```

The `BASE_PATH` environment variable lets CI/CD set `/zombiescope/` for GitHub Pages without
touching source code.

---

## Components and Interfaces

### LandingScreen

**Props:** `onLoadDemo: () => void`, `onFileSelected: (file: File) => void`, `parseError: string | null`

**Owns:** drag-over highlight state (local `useState`)

**Responsibilities:**
- Renders the "Enter the graveyard" heading.
- Provides two entry-point buttons ("Load demo graveyard", "Load your own report") with keyboard
  support (Tab, Enter, Space).
- Renders a drop zone that calls `onFileSelected` on drop.
- Displays `parseError` as a plain-language error message below the entry points.

---

### GraveyardScene

**Props:** `report: Report`, `appState: AppState`, `dispatch: Dispatch<AppAction>`

**Owns:** nothing (all state lives in root `AppState`)

**Responsibilities:**
- Renders the night-scene background (moon, animated fog — suppressed when `motionReduced`).
- Renders `CostBanner` with the filtered total and the "Costs are estimates" disclaimer.
- Renders `SceneControls` (FilterBar, SortControl, SoundToggle, MotionToggle).
- Derives `visibleFindings` by calling `applyFilters` then `sortFindings`.
- Renders a `Tombstone` for each visible finding not in `resurrected`.
- Renders `CoronerPanel` when `panelFinding != null`.
- Renders `SparedSection` with all resurrected findings.

---

### Tombstone

**Props:** `finding: Finding`, `size: StoneSize`, `mossLevel: MossLevel`, `onActivate: () => void`, `onResurrect: () => void`

**Owns:** hover / focus state (local)

**Responsibilities:**
- Renders the tombstone SVG/div scaled to `size` (enum drives CSS class).
- Applies the CSS weathering class corresponding to `mossLevel`.
- Renders the epitaph: `resource_type`, `display_id`, `region`, `"$X / month (estimate)"`.
- Triggers `onActivate` on click and Enter/Space key-down.
- Provides a "Resurrect (mark intentionally alive)" button that triggers `onResurrect`.
- Is focusable (`tabIndex={0}`).

---

### FilterBar

**Props:** `report: Report`, `filters: FilterState`, `onChange: (f: FilterState) => void`

**Owns:** nothing

**Responsibilities:**
- Derives the distinct `region` and `resource_type` lists from `report.findings`.
- Renders a region multi-select, a resource-type multi-select, and min/max USD inputs.
- Calls `onChange` on every change.
- All controls meet keyboard-accessibility requirements (Tab, Enter/Space).

---

### SortControl

**Props:** `sort: SortKey`, `onChange: (s: SortKey) => void`

**Owns:** nothing

**Responsibilities:**
- Renders a two-option control ("Cost (highest first)", "Age (oldest first)").
- Calls `onChange` on selection.

---

### CoronerPanel

**Props:** `finding: Finding`, `onClose: () => void`, `onResurrect: () => void`

**Owns:** nothing

**Responsibilities:**
- Renders a modal/drawer panel with `cause_of_death`, `risk`, `check_first[]`, `evidence[]`.
- Renders "No coroner report available." if `finding.coroner` is null.
- Renders the exorcism plan in a `<code>` block labelled "Exorcism plan (cleanup script)".
- Provides a copy-to-clipboard button adjacent to the code block.
- Displays "Review before running — this app never runs anything" in a prominent position.
- Steals keyboard focus on open (`useEffect` + `ref.focus()`).
- Returns focus to the triggering tombstone on close (parent passes back a ref).

---

### SparedSection

**Props:** `findings: Finding[]`, `onUnresurrect: (displayId: string) => void`

**Owns:** nothing

**Responsibilities:**
- Renders a "Spared (intentionally alive)" heading.
- Renders a `SparedCard` for each resurrected finding.
- Each card shows the display_id, resource_type, region, and the appropriate
  `aws … create-tags` tagging command for the resource type.
- Each card provides an un-resurrect button that calls `onUnresurrect`.

---

### SoundToggle

**Props:** `enabled: boolean`, `onChange: (v: boolean) => void`

**Owns:** an `AudioContext` ref (created lazily on first enable)

**Responsibilities:**
- Renders a clearly labelled toggle ("Sound effects").
- When enabled, plays short synthesised tones via the Web Audio API on tombstone activate (open). No tone plays on hover.
- Never loads audio files.

---

### MotionToggle

**Props:** `reduced: boolean`, `onChange: (v: boolean) => void`

**Owns:** nothing (the OS media-query is read by a hook at the `App` level)

**Responsibilities:**
- Renders a "Reduce motion (disable animations)" toggle.
- Is keyboard accessible.

---

## Data Models

### TypeScript interfaces (mirror `schema/report.schema.json`)

```typescript
// schema/report.ts — generated once from the JSON Schema; never hand-edited
export interface SkippedRegion {
  region: string;
  reason: string;
}

export interface Meta {
  scanned_at: string;         // ISO 8601 date-time
  scanner_version: string;
  regions_scanned: string[];
  regions_skipped: SkippedRegion[];
  coroner_enabled: boolean;
  redacted: boolean;
}

export interface Coroner {
  cause_of_death: string;
  risk: string;
  check_first: [string, ...string[]];   // minItems: 1
}

export interface Finding {
  detector_id: string;
  resource_type: string;
  display_id: string;
  region: string;
  size_label: string;
  age_days: number;                     // integer ≥ 0
  evidence: [string, ...string[]];      // minItems: 1
  monthly_cost_usd: number;             // ≥ 0
  cost_is_estimate: true;               // const true
  exorcism_plan: string;
  coroner: Coroner | null;
}

export interface Report {
  schema_version: "1.0.0" | "1.1.0";
  meta: Meta;
  findings: Finding[];
}
```

### Enumerations and value types

```typescript
// Visual size tier for tombstone rendering — ordinal order matters for P2
export enum StoneSize {
  Pebble = 0,   // $0–$5 / month
  Small  = 1,   // $5–$15
  Medium = 2,   // $15–$40
  Large  = 3,   // $40–$100
  Colossal = 4, // > $100
}

// Weathering level — ordinal order matters for P3
export enum MossLevel {
  Fresh     = 0,   // 0–14 days
  Weathered = 1,   // 15–60 days
  Mossy     = 2,   // 61–120 days
  Ancient   = 3,   // > 120 days
}

// Discriminated union for parse outcomes — never throws
export type ParseResult =
  | { ok: true;  report: Report }
  | { ok: false; error: ParseError };

export interface ParseError {
  message: string;        // human-readable summary
  failingField?: string;  // the JSON path that failed schema validation
}
```

### Pure functions

```typescript
/**
 * Validates `raw` against schema/report.schema.json using Ajv.
 * Never throws. Returns ParseResult discriminated union.
 */
export function parseReport(raw: unknown): ParseResult;

/**
 * Sums monthly_cost_usd across all findings.
 * Pure, no side effects. Returns 0 for an empty array.
 */
export function computeTotalCost(findings: Finding[]): number;

/**
 * Maps a cost to a StoneSize enum value using fixed thresholds.
 * Monotonic in cost: scaleStoneToCost(c1) ≤ scaleStoneToCost(c2) whenever c1 ≤ c2.
 * min and max are the range of costs in the current report (used only for
 * relative scaling; the thresholds are absolute so monotonicity holds globally).
 */
export function scaleStoneToCost(
  cost: number,
  min: number,
  max: number,
): StoneSize;

/**
 * Maps age_days to a MossLevel enum value using fixed thresholds.
 * Monotonic in age: scaleAgeToMoss(a1) ≤ scaleAgeToMoss(a2) whenever a1 ≤ a2.
 */
export function scaleAgeToMoss(ageDays: number): MossLevel;

/**
 * Returns the subset of findings that satisfy every active predicate in filters.
 * Findings whose display_id is in resurrected are excluded from the result.
 * Pure, no side effects.
 */
export function applyFilters(
  findings: Finding[],
  filters: FilterState,
  resurrected: ResurrectStore,
): Finding[];

/**
 * Sorts a findings array by the given sort key.
 * Does not mutate the input array.
 */
export function sortFindings(findings: Finding[], sort: SortKey): Finding[];

/** Returns true if displayId is present in store. */
export function isResurrected(displayId: string, store: ResurrectStore): boolean;

/**
 * Returns a new ResurrectStore that includes displayId.
 * If displayId is already present, returns a store equal to the input.
 * Idempotent.
 */
export function resurrect(displayId: string, store: ResurrectStore): ResurrectStore;

/**
 * Returns a new ResurrectStore that excludes displayId.
 * If displayId is absent, returns a store equal to the input.
 * round-trip: unresurrect(id, resurrect(id, s)) equals s when id was not in s.
 */
export function unresurrect(displayId: string, store: ResurrectStore): ResurrectStore;

/**
 * Serialises a ResurrectStore to a JSON string for localStorage.
 * Deserialises back to a ResurrectStore.
 * Round-trip: deserialiseStore(serialiseStore(s)) equals s.
 */
export function serialiseStore(store: ResurrectStore): string;
export function deserialiseStore(raw: string): ResurrectStore;
```

---

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a
system — essentially, a formal statement about what the system should do. Properties serve as the
bridge between human-readable specifications and machine-verifiable correctness guarantees.*

All properties below are implemented as fast-check property-based tests run with Vitest. Each test
runs a minimum of 100 iterations. The tag comment format is:
`// Feature: graveyard-ui, Property N: <property_text>`

---

### Property 1: Cost total integrity

**Invariant:** For any array of findings and any filter state, `computeTotalCost(applyFilters(findings, filters, resurrected))` equals the value that should be displayed as the "monthly haunting cost" total — i.e., it equals the sum of `monthly_cost_usd` for every finding that survives the filter.

**Generators needed:**
- `fc.array(arbitraryFinding())` — array of valid Finding objects with arbitrary non-negative costs
- `arbitraryFilterState()` — a FilterState that may or may not match any findings
- `arbitraryResurrectStore()` — a set of zero or more display_ids

**Assertion:** `computeTotalCost(applyFilters(findings, filters, resurrected))` equals `findings.filter(matchesFilters(filters, resurrected)).reduce((s, f) => s + f.monthly_cost_usd, 0)` to within floating-point tolerance.

**Validates: Requirements 4.3**

---

### Property 2: Stone size monotonicity

**Invariant:** For any two valid cost values c1 ≤ c2, `scaleStoneToCost(c1, min, max)` is less than or equal to `scaleStoneToCost(c2, min, max)` by enum ordinal.

**Generators needed:**
- `fc.tuple(fc.float({ min: 0, noNaN: true }), fc.float({ min: 0, noNaN: true })).map(([a, b]) => [Math.min(a,b), Math.max(a,b)])` — ordered pair (c1, c2) with c1 ≤ c2
- `fc.float({ min: 0, noNaN: true })` for min, `fc.float({ min: 0, noNaN: true })` for max

**Assertion:** `scaleStoneToCost(c1, min, max) <= scaleStoneToCost(c2, min, max)` (enum ordinal comparison).

**Validates: Requirements 5.1**

---

### Property 3: Age effect monotonicity

**Invariant:** For any two non-negative integer ages a1 ≤ a2, `scaleAgeToMoss(a1)` is less than or equal to `scaleAgeToMoss(a2)` by enum ordinal.

**Generators needed:**
- `fc.tuple(fc.nat(), fc.nat()).map(([a, b]) => [Math.min(a,b), Math.max(a,b)])` — ordered pair (a1, a2) with a1 ≤ a2

**Assertion:** `scaleAgeToMoss(a1) <= scaleAgeToMoss(a2)` (enum ordinal comparison).

**Validates: Requirements 6.1**

---

### Property 4: Filter exclusivity

**Invariant:** For any array of findings and any filter state, every finding returned by `applyFilters` satisfies every active predicate, and no finding that fails any predicate appears in the result. When filters are all empty/null, all findings are returned.

**Generators needed:**
- `fc.array(arbitraryFinding())` — findings with varying regions, types, and costs
- `arbitraryFilterState()` — includes valid region/type subsets drawn from the findings' own values to ensure some matches occur

**Assertion:**
1. For every `f` in `applyFilters(findings, filters, store)`:
   - `filters.regions.length === 0 || filters.regions.includes(f.region)`
   - `filters.resourceTypes.length === 0 || filters.resourceTypes.includes(f.resource_type)`
   - `filters.minCostUsd === null || f.monthly_cost_usd >= filters.minCostUsd`
   - `filters.maxCostUsd === null || f.monthly_cost_usd <= filters.maxCostUsd`
   - `!store.has(f.display_id)`
2. For every `f` in `findings` not in the result, at least one predicate fails (or it is resurrected).

**Validates: Requirements 8.4, 8.5**

---

### Property 5: Resurrect isolation

**Invariant:** A finding whose `display_id` is in the resurrect store never appears in `applyFilters` results. Un-resurrecting that id restores the finding to the results (provided it passes all other filters).

**Generators needed:**
- `fc.array(arbitraryFinding(), { minLength: 1 })` — at least one finding
- Pick one finding's `display_id` as the target
- `arbitraryFilterState()` constructed to include the target finding's region/type/cost

**Assertion:**
1. After `resurrect(displayId, store)`, the target finding is absent from `applyFilters(findings, filters, newStore)`.
2. After `unresurrect(displayId, newStore)`, the target finding is present in `applyFilters(findings, filters, store)`.

**Validates: Requirements 13.3, 14.2**

---

### Property 6: Parser safety (never throws)

**Invariant:** `parseReport` never throws for any input, no matter how malformed. It always returns a `ParseResult` discriminated union.

**Generators needed:**
- `fc.anything()` — arbitrary JavaScript values including null, strings, numbers, nested objects, arrays, `undefined`

**Assertion:** Wrapping `parseReport(value)` in a try/catch never reaches the catch branch; the return value is always a `ParseResult` with `ok: true` or `ok: false`.

**Validates: Requirements 3.4, 20.5**

---

### Property 7: Parser schema rejection

**Invariant:** Any object missing one or more of the required top-level fields (`schema_version`, `meta`, `findings`) must produce `{ ok: false }`. A valid Report object must produce `{ ok: true }`.

**Generators needed:**
- `arbitraryValidReport()` — a fully valid Report object; assertion: `parseReport(r).ok === true`
- `arbitraryMissingFieldReport()` — an otherwise-valid Report with one or more of `schema_version`, `meta`, `findings` omitted at random; assertion: `parseReport(r).ok === false`
- `fc.record({ ... })` with at least one field removed using `fc.oneof`

**Assertion:**
1. `parseReport(validReport).ok === true`
2. `parseReport(objectWithMissingRequiredField).ok === false`
3. When `ok === false`, `error.failingField` is a non-empty string.

**Validates: Requirements 3.3, 20.4**

---

### Property 8: Cost non-negativity

**Invariant:** `computeTotalCost` returns a non-negative number for any array of findings that individually carry non-negative `monthly_cost_usd` values, including an empty array.

**Generators needed:**
- `fc.array(fc.record({ monthly_cost_usd: fc.float({ min: 0, noNaN: true }) }))` — findings with non-negative costs (other fields not needed for this pure function)

**Assertion:** `computeTotalCost(findings) >= 0`

**Validates: Requirements 4.3**

---

### Property 9: Filter idempotency

**Invariant:** Applying the same filters twice produces the same result as applying them once. `applyFilters(applyFilters(findings, f, s), f, s)` equals `applyFilters(findings, f, s)`.

**Generators needed:**
- `fc.array(arbitraryFinding())` — any findings
- `arbitraryFilterState()` — any filter state
- `arbitraryResurrectStore()` — any resurrect store

**Assertion:** Deep-equal comparison of the two applications.

**Validates: Requirements 8.4**

---

### Property 10: Resurrect/un-resurrect round-trip

**Invariant:** For any display_id not already in the resurrect store, `unresurrect(id, resurrect(id, store))` equals the original store.

**Generators needed:**
- `fc.string()` — arbitrary display_id
- `arbitraryResurrectStore()` — an arbitrary existing store; filter to only cases where `!store.has(id)` (using `fc.filter` or by construction)

**Assertion:** `unresurrect(id, resurrect(id, store))` deep-equals the original `store`.

**Validates: Requirements 14.2**

---

### Property 11: Sort order monotonicity

**Invariant:** For any array of findings sorted by `sortFindings(findings, "cost_desc")`, the resulting sequence of `monthly_cost_usd` values is non-increasing. For `"age_desc"`, the `age_days` values are non-increasing.

**Generators needed:**
- `fc.array(arbitraryFinding())` — any findings array

**Assertion:**
- `cost_desc`: for every adjacent pair `(findings[i], findings[i+1])`, `findings[i].monthly_cost_usd >= findings[i+1].monthly_cost_usd`
- `age_desc`: for every adjacent pair, `findings[i].age_days >= findings[i+1].age_days`

**Validates: Requirements 9.1, 9.2**

---

### Property 12: Epitaph completeness

**Invariant:** For any valid Finding, the epitaph rendered by the `formatEpitaph(finding)` pure helper contains `resource_type`, `display_id`, `region`, and the formatted monthly cost string `"$X / month (estimate)"`.

**Generators needed:**
- `arbitraryFinding()` — any valid Finding

**Assertion:** The returned string includes each of the four required fields (substring or structured-object check depending on whether `formatEpitaph` returns a string or JSX data).

**Validates: Requirements 7.1**

---

### Property 13: Parser round-trip integrity

**Invariant:** For any valid Report object, serialising it to JSON with `JSON.stringify` and then passing the result to `parseReport` produces an equivalent Report.

**Generators needed:**
- `arbitraryValidReport()` — a fully valid Report matching the schema

**Assertion:** `parseReport(JSON.parse(JSON.stringify(report)))` returns `{ ok: true, report: equivalentReport }` where `equivalentReport` deep-equals the original.

**Validates: Requirements 20.1, 20.2**

---

## Error Handling

| Error condition | Detection point | User-visible outcome |
|---|---|---|
| File is not valid JSON | `parseReport` — JSON.parse failure | Plain-language message: "Could not read this file: it is not valid JSON." |
| JSON does not match schema | `parseReport` — Ajv validation | "This report is not valid: field `{failingField}` is missing or has the wrong type." |
| Demo report fetch fails (network unavailable) | `fetch` in `loadDemoReport` | "Could not load the demo report. Check your connection and try again." |
| `localStorage` read/write error (private mode quota) | `serialiseStore` / `deserialiseStore` | Resurrect state silently falls back to in-memory only; no crash. |
| `AudioContext` not available | `SoundToggle` init | Sound toggle is hidden; no error shown. |
| Any unexpected JS exception | React error boundary at `<App>` root | Full-page fallback with "Something went wrong" and a reload button. |

All error paths are caught before reaching React's render cycle. `parseReport` is the only function
that accepts untrusted external input; it is the sole entry point for all schema-validation errors.

---

## Testing Strategy

### Unit tests (Vitest, example-based)

- `LandingScreen` renders two entry-point buttons and the correct heading.
- `LandingScreen` shows `parseError` text when the prop is set.
- `CoronerPanel` renders all coroner fields for a finding with a non-null coroner.
- `CoronerPanel` renders "No coroner report available." for a finding with `coroner: null`.
- `CoronerPanel` renders the exorcism plan in a `<code>` block with the dual label.
- `Tombstone` epitaph contains all four required fields.
- `SparedSection` renders the correct tagging command for an EC2 resource.
- `computeTotalCost([])` returns `0`.
- `applyFilters` with all-empty filters returns all non-resurrected findings.
- `scaleStoneToCost` returns `StoneSize.Pebble` for cost `0`.
- `scaleAgeToMoss` returns `MossLevel.Fresh` for age `0`.
- `sortFindings` with `cost_desc` on two findings places the higher-cost one first.
- `deserialiseStore(serialiseStore(store))` round-trips a store correctly (concrete example).

### Property-based tests (Vitest + fast-check, 100 iterations minimum)

Thirteen properties are listed in the Correctness Properties section above (P1–P13). Each is
implemented as a single `fc.assert(fc.property(...))` call in Vitest. The tag comment on each
test references the property by number: `// Feature: graveyard-ui, Property N: <property_text>`.

### Integration / smoke tests

- Load `web/public/demo/report.json` through `parseReport`; assert `ok: true` and that
  `findings.length` matches the known count in the demo file (19 findings).
- Render `<GraveyardScene>` with the parsed demo report; assert that 19 tombstones are present in
  the DOM.
- Activate the first tombstone; assert the `CoronerPanel` opens and contains the expected
  `cause_of_death` text from the demo report.

### Accessibility tests

- Automated contrast check using `axe-core` via `@axe-core/react` on the landing screen and
  graveyard scene snapshots (catches obvious WCAG 2.1 AA failures during CI).
- Keyboard navigation smoke test: Tab through landing screen entry points; assert both are
  focusable and activated by Enter.

### What is not tested here

- Real AWS API calls — all AWS interactions are in the scanner, not the web app.
- Server-side rendering — the app is static; there is no SSR.
