import { describe, it } from 'vitest';
import * as fc from 'fast-check';
import { applyFilters, sortFindings } from '../filters';
import { unresurrect, resurrect } from '../resurrect';
import { arbitraryFinding, arbitraryFilterState, arbitraryResurrectStore } from './arbitraries';

describe('filters.property', () => {
  // Feature: graveyard-ui, Property 4: Filter exclusivity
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

          // Every finding NOT in result must fail at least one predicate or be resurrected
          for (const f of findings) {
            if (result.some((r) => r.display_id === f.display_id)) {
              continue; // already checked above
            }
            // This finding is not in result, so it must fail at least one predicate or be resurrected
            const failsRegion = filters.regions.length > 0 && !filters.regions.includes(f.region);
            const failsType = filters.resourceTypes.length > 0 && !filters.resourceTypes.includes(f.resource_type);
            const failsMinCost = filters.minCostUsd !== null && f.monthly_cost_usd < filters.minCostUsd;
            const failsMaxCost = filters.maxCostUsd !== null && f.monthly_cost_usd > filters.maxCostUsd;
            const isResurrected = store.has(f.display_id);

            if (!failsRegion && !failsType && !failsMinCost && !failsMaxCost && !isResurrected) {
              return false;
            }
          }

          return true;
        }
      ),
      { numRuns: 100 }
    );
  });

  // Feature: graveyard-ui, Property 5: Resurrect isolation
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
          if (result.some((f) => f.display_id === target.display_id)) {
            return false;
          }

          // Second half: after unresurrect, with matching filters, target is present again
          const unresurrectedStore = unresurrect(target.display_id, store);
          const filters2: typeof filters = {
            regions: target.region ? [target.region] : [],
            resourceTypes: target.resource_type ? [target.resource_type] : [],
            minCostUsd: target.monthly_cost_usd - 1,
            maxCostUsd: target.monthly_cost_usd + 1,
          };
          const result2 = applyFilters(findings, filters2, unresurrectedStore);
          return result2.some((f) => f.display_id === target.display_id);
        }
      ),
      { numRuns: 100 }
    );
  });

  // Feature: graveyard-ui, Property 9: Filter idempotency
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

  // Feature: graveyard-ui, Property 11: Sort order monotonicity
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
