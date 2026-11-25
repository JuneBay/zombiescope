import { Finding, StoneSize, MossLevel } from '../types/report';

/**
 * Sums monthly_cost_usd across all findings.
 * Pure, no side effects. Returns 0 for an empty array.
 * Feature: graveyard-ui, Requirement 4.3
 */
export function computeTotalCost(findings: Finding[]): number {
  return findings.reduce((sum, finding) => sum + finding.monthly_cost_usd, 0);
}

/**
 * Maps a cost to a StoneSize enum value using fixed thresholds.
 * Monotonic in cost: scaleStoneToCost(c1) ≤ scaleStoneToCost(c2) whenever c1 ≤ c2.
 * min and max are the range of costs in the current report (used only for
 * relative scaling; the thresholds are absolute so monotonicity holds globally).
 * Feature: graveyard-ui, Requirement 5.1
 */
export function scaleStoneToCost(
  cost: number,
  _min: number,
  _max: number,
): StoneSize {
  if (cost < 5) return StoneSize.Pebble;
  if (cost < 15) return StoneSize.Small;
  if (cost < 40) return StoneSize.Medium;
  if (cost < 100) return StoneSize.Large;
  return StoneSize.Colossal;
}

/**
 * Maps age_days to a MossLevel enum value using fixed thresholds.
 * Monotonic in age: scaleAgeToMoss(a1) ≤ scaleAgeToMoss(a2) whenever a1 ≤ a2.
 * Feature: graveyard-ui, Requirement 6.1
 */
export function scaleAgeToMoss(ageDays: number): MossLevel {
  if (ageDays < 15) return MossLevel.Fresh;
  if (ageDays < 61) return MossLevel.Weathered;
  if (ageDays < 121) return MossLevel.Mossy;
  return MossLevel.Ancient;
}
