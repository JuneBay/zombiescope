import { Finding } from '../types/report';
import { FilterState, SortKey, ResurrectStore } from '../state/appReducer';
import { hasKnownAge } from './findingText';

/**
 * Returns the subset of findings that satisfy every active predicate in filters.
 * Findings whose display_id is in resurrected are excluded from the result.
 * Pure, no side effects.
 * Feature: graveyard-ui, Requirement 20.1, 20.2
 */
export function applyFilters(
  findings: Finding[],
  filters: FilterState,
  resurrected: ResurrectStore,
): Finding[] {
  return findings.filter((finding) => {
    // Exclude resurrected findings
    if (resurrected.has(finding.display_id)) {
      return false;
    }

    // Region filter
    if (filters.regions.length > 0 && !filters.regions.includes(finding.region)) {
      return false;
    }

    // Resource type filter
    if (
      filters.resourceTypes.length > 0 &&
      !filters.resourceTypes.includes(finding.resource_type)
    ) {
      return false;
    }

    // Min cost filter
    if (filters.minCostUsd !== null && finding.monthly_cost_usd < filters.minCostUsd) {
      return false;
    }

    // Max cost filter
    if (filters.maxCostUsd !== null && finding.monthly_cost_usd > filters.maxCostUsd) {
      return false;
    }

    return true;
  });
}

/**
 * Sorts a findings array by the given sort key.
 * Does not mutate the input array.
 * Feature: graveyard-ui, Requirement 9.1, 9.2
 */
export function sortFindings(findings: Finding[], sort: SortKey): Finding[] {
  const copied = [...findings];
  
  if (sort === 'cost_desc') {
    copied.sort((a, b) => b.monthly_cost_usd - a.monthly_cost_usd);
  } else if (sort === 'age_desc') {
    // Findings whose age AWS does not report (age_days is a placeholder 0) go
    // after every finding with a known age, even a known age of 0 days.
    copied.sort((a, b) => {
      const knownA = hasKnownAge(a);
      const knownB = hasKnownAge(b);
      if (knownA !== knownB) return knownA ? -1 : 1;
      return b.age_days - a.age_days;
    });
  }
  
  return copied;
}
