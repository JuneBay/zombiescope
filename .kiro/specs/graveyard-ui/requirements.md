# Requirements Document

## Introduction

The Graveyard UI is a static React + TypeScript + Vite web application that reads a ZombieScope
report (JSON) and presents each finding as a tombstone in an animated night-scene graveyard. Users
can load the bundled demo report or drop their own report file, then explore, filter, and sort the
findings, read per-zombie coroner reports, copy exorcism cleanup scripts, and mark resources as
intentionally alive. The app runs entirely in the browser — no server is required and no data
leaves the user's machine.

## Glossary

- **App**: The Graveyard UI static web application.
- **Report**: A JSON file conforming to `schema/report.schema.json` schema version 1.1.0 (reports with version 1.0.0 are also accepted).
- **Finding**: One entry in the `findings` array of a Report.
- **Tombstone**: The visual representation of a Finding in the graveyard scene.
- **Coroner**: The optional `coroner` object inside a Finding that explains cause of death, risk,
  and checks to perform before deleting.
- **Exorcism_Plan**: The `exorcism_plan` string field of a Finding — an AWS CLI cleanup script
  intended for review only; the App never executes it.
- **Resurrect**: The user action of marking a Finding as intentionally alive, persisted in
  `localStorage`.
- **Parser**: The browser-side module that reads a file, parses JSON, and validates it against
  `schema/report.schema.json`.
- **Schema_Validator**: The JSON-schema validation logic executed by the Parser inside the browser.
- **Filter_Controls**: The UI controls that restrict visible Findings by region, resource type, and
  cost range.
- **Sort_Controls**: The UI controls that order visible Findings by cost or age.

---

## Requirements

### Requirement 1: Static Deployment (REQ-GU-001)

**User Story:** As a developer, I want the App to build as a purely static site deployable to
GitHub Pages, so that no server is needed and hosting is free.

#### Acceptance Criteria

1. THE App SHALL be implemented in React, TypeScript, and Vite and SHALL produce a static build
   containing only HTML, CSS, JavaScript, and asset files.
2. THE App SHALL accept a configurable `base` path at build time so that the deployment path on
   GitHub Pages can be changed without modifying source code.
3. WHEN the static build is served from GitHub Pages under a project sub-path (for example
   `/<repo>/`) or from any static host, THE App SHALL render correctly without contacting any
   backend server. Opening `index.html` directly from the filesystem is not supported, because
   browsers block module scripts and `fetch` on `file://`.

---

### Requirement 2: Landing Screen (REQ-GU-002)

**User Story:** As a user, I want a welcoming landing screen that offers two clear entry points, so
that I can choose to explore the demo graveyard or analyse my own report without confusion.

#### Acceptance Criteria

1. WHEN the App first loads, THE App SHALL display a landing screen titled "Enter the graveyard"
   before any graveyard scene is rendered.
2. THE App SHALL present exactly two mutually exclusive entry-point actions on the landing screen:
   "Load demo graveyard" and "Load your own report".
3. WHEN the user activates "Load demo graveyard", THE App SHALL load `demo/report.json` under the base path (the file
   bundled with the static site) and transition to the graveyard scene.
4. WHEN the user activates "Load your own report", THE App SHALL open a file-selection dialog that
   accepts `.json` files, OR allow the user to drag and drop a `.json` file onto the designated
   drop zone.
5. THE landing screen controls SHALL be keyboard accessible: each action is reachable by Tab and
   activatable by Enter or Space.

---

### Requirement 3: Browser-Side Report Loading (REQ-GU-003)

**User Story:** As a user who owns the report, I want the App to read and validate my file entirely
in my browser, so that my AWS resource data never leaves my machine.

#### Acceptance Criteria

1. WHEN the user provides a file through the file dialog or drop zone, THE Parser SHALL read the
   file contents in the browser using the File API without uploading anything to a server.
2. THE Parser SHALL pass the parsed JSON to the Schema_Validator before any Finding data is used
   by the App.
3. IF the Schema_Validator determines the JSON does not conform to `schema/report.schema.json`,
   THEN THE App SHALL display a plain-language error message that names the failing field and SHALL
   NOT transition to the graveyard scene.
4. THE Parser SHALL never throw an uncaught exception; all errors SHALL be caught and surfaced as
   UI error messages visible to the user.
5. WHEN the Schema_Validator confirms the JSON conforms to the schema, THE App SHALL transition to
   the graveyard scene and drive all UI state from the parsed Report.

---

### Requirement 4: Graveyard Night Scene (REQ-GU-010)

**User Story:** As a user, I want the findings rendered as tombstones in an atmospheric night
scene, so that the graveyard metaphor is immediately legible.

#### Acceptance Criteria

1. WHEN the graveyard scene is active, THE App SHALL render a night-scene background that includes
   a moon and fog as decorative elements with no interactive behaviour.
2. THE App SHALL render one Tombstone element per visible Finding.
3. THE App SHALL render a "monthly haunting cost (total estimate)" counter at the top of the scene
   that equals the sum of `monthly_cost_usd` for all currently visible Findings.
4. THE App SHALL display the disclaimer "Costs are estimates" adjacent to every cost figure shown
   in the scene.

---

### Requirement 5: Tombstone Visual Size (REQ-GU-011)

**User Story:** As a user, I want tombstone size to reflect cost at a glance, so that I can
immediately identify my most expensive idle resources.

#### Acceptance Criteria

1. THE App SHALL scale each Tombstone's visual size monotonically with `monthly_cost_usd`: a
   Finding with a higher `monthly_cost_usd` SHALL render a Tombstone that is visually at least as
   large as one with a lower value.
2. THE App SHALL display an on-screen legend that maps visual size ranges to cost ranges in USD.
3. THE legend SHALL label each size tier with both the themed name "Tombstone" and the plain name
   "unused resource".

---

### Requirement 6: Tombstone Age Effect (REQ-GU-012)

**User Story:** As a user, I want older findings to look more weathered, so that neglected
resources stand out at a glance.

#### Acceptance Criteria

1. THE App SHALL apply a moss or weathered visual effect to each Tombstone that scales
   monotonically with `age_days`: a Finding with a higher `age_days` SHALL appear visually more
   weathered than one with a lower value.

---

### Requirement 7: Tombstone Epitaph (REQ-GU-013)

**User Story:** As a user, I want to read key facts on each tombstone, so that I can identify the
resource without opening the detail panel.

#### Acceptance Criteria

1. THE App SHALL display the following fields on each Tombstone epitaph: `resource_type`,
   `display_id`, `region`, and the monthly cost formatted as `"$X / month (estimate)"`.

---

### Requirement 8: Filter Controls (REQ-GU-020)

**User Story:** As a user, I want to filter findings by region, type, and cost, so that I can
focus on the resources most relevant to me.

#### Acceptance Criteria

1. THE App SHALL provide a region filter control that lists all distinct `region` values present in
   the loaded Report.
2. THE App SHALL provide a resource-type filter control that lists all distinct `resource_type`
   values present in the loaded Report.
3. THE App SHALL provide a cost-range filter with a minimum USD input and a maximum USD input.
4. WHEN any filter value changes, THE App SHALL update the graveyard scene to show only Findings
   that match every active filter simultaneously.
5. WHEN no filter is set, THE App SHALL show all Findings.

---

### Requirement 9: Sort Controls (REQ-GU-021)

**User Story:** As a user, I want to sort findings by cost or age, so that I can tackle the most
expensive or most neglected resources first.

#### Acceptance Criteria

1. THE App SHALL provide a sort control with two options: "Cost (highest first)" ordered
   descending by `monthly_cost_usd`, and "Age (oldest first)" ordered descending by `age_days`.
2. WHEN a sort option is selected, THE App SHALL reorder all currently visible Findings
   accordingly.

---

### Requirement 10: Filter and Sort Accessibility (REQ-GU-022)

**User Story:** As a keyboard-only user, I want all filter and sort controls to be fully keyboard
operable, so that I can use the App without a mouse.

#### Acceptance Criteria

1. THE App SHALL make every Filter_Control and Sort_Control focusable via the Tab key.
2. THE App SHALL make every Filter_Control and Sort_Control operable with the Enter or Space key.

---

### Requirement 11: Coroner's Report Panel (REQ-GU-030)

**User Story:** As a user, I want to open a detail panel for each finding, so that I can read the
cause of death, risk assessment, and checks to perform before acting.

#### Acceptance Criteria

1. WHEN the user clicks a Tombstone or presses Enter or Space while a Tombstone is focused, THE
   App SHALL open the Coroner's Report panel for that Finding.
2. THE App SHALL display the following in the panel: `cause_of_death`, `risk`, each item in
   `check_first[]`, and each item in `evidence[]`.
3. IF the `coroner` field of the Finding is null, THEN THE App SHALL omit the coroner section from
   the panel and SHALL display the message "No coroner report available."
4. THE App SHALL display the Exorcism_Plan in a `<code>` block within the panel.
5. THE App SHALL provide a copy-to-clipboard button adjacent to the `<code>` block.
6. THE App SHALL display the note "Review before running — this app never runs anything" in a
   clearly visible position within the panel.
7. WHEN the panel opens, THE App SHALL move keyboard focus into the panel.
8. WHEN the panel closes, THE App SHALL return keyboard focus to the Tombstone that opened it.

---

### Requirement 12: Exorcism Plan Label (REQ-GU-031)

**User Story:** As a user unfamiliar with the spooky theme, I want the cleanup script section to
carry both a themed and a plain label, so that its purpose is unambiguous.

#### Acceptance Criteria

1. THE App SHALL label the Exorcism_Plan section with both "Exorcism plan" and the plain label
   "cleanup script" adjacent to each other, for example "Exorcism plan (cleanup script)".

---

### Requirement 13: Resurrect Action (REQ-GU-040)

**User Story:** As a user, I want to mark a resource as intentionally alive, so that it disappears
from my main graveyard and I know it was a deliberate choice.

#### Acceptance Criteria

1. THE App SHALL provide a "Resurrect (mark intentionally alive)" action for every Finding, visible
   either on the Tombstone or in the Coroner's Report panel.
2. WHEN the user activates the Resurrect action for a Finding, THE App SHALL store the `display_id`
   of that Finding in `localStorage`.
3. WHEN a Finding's `display_id` is present in `localStorage`, THE App SHALL remove that Finding
   from the main graveyard scene.
4. WHEN a Finding is resurrected, THE App SHALL display that Finding in a separate "Spared
   (intentionally alive)" section.
5. WHEN the user views a resurrected Finding, THE App SHALL show the tag command appropriate for
   the resource type; for EC2 resources the command SHALL be:
   `aws ec2 create-tags --resources <display_id> --tags Key=zombiescope:ignore,Value=true --region <region>`.

---

### Requirement 14: Un-resurrect Action (REQ-GU-041)

**User Story:** As a user, I want to undo a resurrect decision, so that a resource returns to the
graveyard if I change my mind.

#### Acceptance Criteria

1. THE App SHALL provide an un-resurrect action on each resurrected Finding in the "Spared" section.
2. WHEN the user activates the un-resurrect action, THE App SHALL remove the Finding's `display_id`
   from `localStorage` and SHALL move the Finding back to the main graveyard scene.

---

### Requirement 15: Themed and Plain Labels (REQ-GU-050)

**User Story:** As a user unfamiliar with the spooky theme, I want every themed control to also
carry a plain label, so that the metaphor never obscures the actual meaning.

#### Acceptance Criteria

1. THE App SHALL place a plain-language label adjacent to every themed label throughout the UI,
   for example "Tombstone (unused resource)" and "Exorcism plan (cleanup script)".

---

### Requirement 16: Colour Contrast (REQ-GU-051)

**User Story:** As a user with low vision, I want all text and UI elements to meet WCAG 2.1 AA
contrast requirements, so that I can read the App comfortably.

#### Acceptance Criteria

1. THE App SHALL render all normal-sized text at a contrast ratio of at least 4.5:1 against its
   background, as defined by WCAG 2.1 Success Criterion 1.4.3.
2. THE App SHALL render all large text (18 pt regular or 14 pt bold) at a contrast ratio of at
   least 3:1 against its background, as defined by WCAG 2.1 Success Criterion 1.4.3.

---

### Requirement 17: Reduced Motion (REQ-GU-052)

**User Story:** As a user who is sensitive to motion, I want animations to be disabled when I
request it, so that the App does not cause discomfort.

#### Acceptance Criteria

1. THE App SHALL provide a "Reduce motion (disable animations)" toggle that is keyboard accessible.
2. WHEN the "Reduce motion" toggle is active, THE App SHALL disable fog animations and tombstone
   entrance animations.
3. WHILE the OS `prefers-reduced-motion` media query is active, THE App SHALL disable fog
   animations and tombstone entrance animations regardless of the toggle state.

---

### Requirement 18: Responsive Layout (REQ-GU-053)

**User Story:** As a user on a mobile phone, I want the App to be usable at narrow viewport widths,
so that I can review my findings on any device.

#### Acceptance Criteria

1. THE App SHALL render all content without horizontal scrolling at a viewport width of 375 px.

---

### Requirement 19: Sound Effects (REQ-GU-060)

**User Story:** As a user who may be in a quiet environment, I want sound effects to be silent
unless I explicitly enable them, so that the App does not make unexpected noise.

#### Acceptance Criteria

1. WHEN the App loads, THE App SHALL start with all sound effects disabled.
2. THE App SHALL provide a sound toggle that is clearly labelled and keyboard accessible.
3. WHERE the user has enabled sound, THE App SHALL produce audio effects using the Web Audio API
   only; no pre-recorded or copyrighted audio files SHALL be loaded or played.

---

### Requirement 20: Report Parser Round-Trip Integrity (REQ-GU-070)

**User Story:** As a developer, I want the parser to handle valid reports without data loss, so
that the UI reflects every finding exactly as the scanner produced it.

#### Acceptance Criteria

1. WHEN a valid Report file is provided, THE Parser SHALL parse it into an in-memory Report object
   that contains every Finding present in the source JSON without omission or mutation.
2. FOR ALL valid Report objects, serialising a parsed Report back to JSON and re-parsing it SHALL
   produce a Report object equivalent to the original (round-trip property).
3. IF the provided file is not valid JSON, THEN THE Parser SHALL catch the parse error and SHALL
   display a plain-language error message to the user without throwing an uncaught exception.
4. IF the provided JSON does not conform to `schema/report.schema.json`, THEN THE Schema_Validator
   SHALL return a validation error that names the failing field, and THE App SHALL display that
   error as a plain-language message.
5. THE Parser SHALL never propagate an uncaught exception to the browser's global error handler;
   all error paths SHALL be caught and surfaced as UI messages.
