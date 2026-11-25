import { describe, it } from 'vitest';
import * as fc from 'fast-check';
import { computeTotalCost, scaleStoneToCost, scaleAgeToMoss } from '../costs';
import { StoneSize, MossLevel } from '../../types/report';
import { arbitraryFinding, arbitraryFilterState, arbitraryResurrectStore } from './arbitraries';
import { applyFilters } from '../filters';

describe('costs.property', () => {
  // Feature: graveyard-ui, Property 1: Cost total integrity
  it(
    'P1: computeTotalCost(applyFilters(findings, filters, store)) equals sum of surviving findings costs',
    () => {
      fc.assert(
        fc.property(
          fc.array(arbitraryFinding(), { minLength: 1 }),
          arbitraryFilterState(),
          arbitraryResurrectStore(),
          (findings, filters, resurrected) => {
            const survived = applyFilters(findings, filters, resurrected);
            const total = computeTotalCost(survived);
            
            // Independent predicate: compute expected from findings directly
            const expected = findings.filter((f) => {
              if (resurrected.has(f.display_id)) return false;
              if (filters.regions.length > 0 && !filters.regions.includes(f.region)) return false;
              if (filters.resourceTypes.length > 0 && !filters.resourceTypes.includes(f.resource_type)) return false;
              if (filters.minCostUsd !== null && f.monthly_cost_usd < filters.minCostUsd) return false;
              if (filters.maxCostUsd !== null && f.monthly_cost_usd > filters.maxCostUsd) return false;
              return true;
            }).reduce((sum, f) => sum + f.monthly_cost_usd, 0);
            
            const tolerance = 0.01; // floating point tolerance
            const diff = Math.abs(total - expected);
            return diff < tolerance;
          }
        ),
        { numRuns: 100 }
      );
    }
  );

  // Feature: graveyard-ui, Property 2: Stone size monotonicity
  it('P2: scaleStoneToCost is monotonic in cost', () => {
    fc.assert(
      fc.property(
        fc
          .tuple(
            fc.float({ min: 0, noNaN: true }),
            fc.float({ min: 0, noNaN: true })
          )
          .map(([a, b]) => [Math.min(a, b), Math.max(a, b)] as const),
        fc.float({ min: 0, noNaN: true }),
        fc.float({ min: 0, noNaN: true }),
        (costs, min, max) => {
          const [c1, c2] = costs;
          const size1 = scaleStoneToCost(c1, min, max);
          const size2 = scaleStoneToCost(c2, min, max);
          return size1 <= size2;
        }
      ),
      { numRuns: 100 }
    );
  });

  // Feature: graveyard-ui, Property 3: Age effect monotonicity
  it('P3: scaleAgeToMoss is monotonic in age_days', () => {
    fc.assert(
      fc.property(
        fc
          .tuple(fc.nat({ max: 10000 }), fc.nat({ max: 10000 }))
          .map(([a, b]) => [Math.min(a, b), Math.max(a, b)] as const),
        (ages) => {
          const [a1, a2] = ages;
          const moss1 = scaleAgeToMoss(a1);
          const moss2 = scaleAgeToMoss(a2);
          return moss1 <= moss2;
        }
      ),
      { numRuns: 100 }
    );
  });

  // Feature: graveyard-ui, Property 8: Cost non-negativity
  it('P8: computeTotalCost returns non-negative for non-negative costs', () => {
    fc.assert(
      fc.property(
        fc.array(arbitraryFinding()),
        (findings) => {
          // Filter to ensure all costs are non-negative
          const nonNegative = findings.filter(f => f.monthly_cost_usd >= 0);
          const total = computeTotalCost(nonNegative);
          return total >= 0;
        }
      ),
      { numRuns: 100 }
    );
  });
});
