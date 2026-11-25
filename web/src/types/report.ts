/**
 * TypeScript interfaces mirroring schema/report.schema.json
 * Generated from JSON Schema for type safety.
 */

export interface SkippedRegion {
  region: string;
  reason: string;
}

export interface FailedDetector {
  region: string;
  detector_id: string;
  reason: string;
}

export interface Meta {
  scanned_at: string; // ISO 8601 date-time
  scanner_version: string;
  regions_scanned: string[];
  regions_skipped: SkippedRegion[];
  /** Optional: detectors that raised an unexpected error in a scanned region. */
  detectors_failed?: FailedDetector[];
  coroner_enabled: boolean;
  redacted: boolean;
}

export interface Coroner {
  cause_of_death: string;
  risk: string;
  check_first: [string, ...string[]]; // minItems: 1
}

export interface Finding {
  detector_id: string;
  resource_type: string;
  display_id: string;
  region: string;
  size_label: string;
  age_days: number; // integer ≥ 0
  evidence: [string, ...string[]]; // minItems: 1
  monthly_cost_usd: number; // ≥ 0
  cost_is_estimate: true; // const true
  exorcism_plan: string;
  coroner: Coroner | null;
}

export interface Report {
  /** "1.0.0" reports (no detectors_failed) are still accepted by the viewer. */
  schema_version: "1.0.0" | "1.1.0";
  meta: Meta;
  findings: Finding[];
}

/**
 * Visual size tier for tombstone rendering.
 * Ordinal order matters for monotonicity.
 */
export enum StoneSize {
  Pebble = 0, // $0–$5 / month
  Small = 1, // $5–$15
  Medium = 2, // $15–$40
  Large = 3, // $40–$100
  Colossal = 4, // > $100
}

/**
 * Weathering level for tombstone rendering.
 * Ordinal order matters for monotonicity.
 */
export enum MossLevel {
  Fresh = 0, // 0–14 days
  Weathered = 1, // 15–60 days
  Mossy = 2, // 61–120 days
  Ancient = 3, // > 120 days
}

/**
 * Discriminated union for parse outcomes.
 * Never throws; always returns one of these two variants.
 */
export type ParseResult = ParseResultOk | ParseResultError;

export interface ParseResultOk {
  ok: true;
  report: Report;
}

export interface ParseResultError {
  ok: false;
  error: ParseError;
}

export interface ParseError {
  message: string;
  failingField?: string;
}
