import { describe, it } from 'vitest';
import * as fc from 'fast-check';
import { applyFilters, sortFindings } from '../filters';
import { arbitraryFinding, arbitraryFilterState, arbitraryResurrectStore } from './arbitraries';

describe('filters.property', () => {
  it('P4: applyFilters excludes all findings failing any active predicate', () => {
    fc.assert(
      fc.property(
        fc.array(arbitraryFinding(), { minLength: 1 }),
        arbitraryFilterState(),
        arbitraryResurrectStore(),
        (findings, filters, store) => {
          const result = applyFilters(findings, filters, store);

          // Every result must satisfy all active predicates
          for (const f of result) {
            if (filters.regions.length > 0 && !filters.regions.includes(f.region)) {
              return false;
            }
            if (filters.resourceTypes.length > 0 && !filters.resourceTypes.includes(f.resource_type)) {
              return false;
            }
            if (filters.minCostUsd !== null && f.monthly_cost_usd < filters.minCostUsd) {
              return false;
            }
            if (filters.maxCostUsd !== null && f.monthly_cost_usd > filters.maxCostUsd) {
              return false;
            }
            if (store.has(f.display_id)) {
              return false;
            }
          }

          return true;
        }
      ),
      { numRuns: 100 }
    );
  });

  it('P5: resurrected findings do not appear in applyFilters', () => {
    fc.assert(
      fc.property(
        fc.array(arbitraryFinding(), { minLength: 1 }),
        arbitraryFilterState(),
        (findings, filters) => {
          // Pick one finding as target
          const target = findings[0];
          const store = new Set([target.display_id]) as any;

          const result = applyFilters(findings, filters, store);

          // Target must not be in result
          return !result.some((f) => f.display_id === target.display_id);
        }
      ),
      { numRuns: 100 }
    );
  });

  it('P9: applyFilters is idempotent', () => {
    fc.assert(
      fc.property(
        fc.array(arbitraryFinding()),
        arbitraryFilterState(),
        arbitraryResurrectStore(),
        (findings, filters, store) => {
          const once = applyFilters(findings, filters, store);
          const twice = applyFilters(once, filters, store);

          // Should be identical
          if (once.length !== twice.length) {
            return false;
          }
          for (let i = 0; i < once.length; i++) {
            if (once[i].display_id !== twice[i].display_id) {
              return false;
            }
          }
          return true;
        }
      ),
      { numRuns: 100 }
    );
  });

  it('P11: sortFindings produces non-increasing sequences', () => {
    fc.assert(
      fc.property(fc.array(arbitraryFinding()), (findings) => {
        // Test cost_desc
        const byCost = sortFindings(findings, 'cost_desc');
        for (let i = 0; i < byCost.length - 1; i++) {
          if (byCost[i].monthly_cost_usd < byCost[i + 1].monthly_cost_usd) {
            return false;
          }
        }

        // Test age_desc
        const byAge = sortFindings(findings, 'age_desc');
        for (let i = 0; i < byAge.length - 1; i++) {
          if (byAge[i].age_days < byAge[i + 1].age_days) {
            return false;
          }
        }

        return true;
      }),
      { numRuns: 100 }
    );
  });
});
