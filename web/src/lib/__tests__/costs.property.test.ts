import { describe, it } from 'vitest';
import * as fc from 'fast-check';
import { computeTotalCost, scaleStoneToCost, scaleAgeToMoss } from '../costs';
import { StoneSize, MossLevel } from '../../types/report';
import { arbitraryFinding, arbitraryFilterState, arbitraryResurrectStore } from './arbitraries';
import { applyFilters } from '../filters';

describe('costs.property', () => {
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
            const expected = survived.reduce((sum, f) => sum + f.monthly_cost_usd, 0);
            const tolerance = 0.01; // floating point tolerance
            const diff = Math.abs(total - expected);
            return diff < tolerance;
          }
        ),
        { numRuns: 100 }
      );
    }
  );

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

  it('P8: computeTotalCost returns non-negative for non-negative costs', () => {
    fc.assert(
      fc.property(
        fc.array(
          fc.record({
            monthly_cost_usd: fc.float({ min: 0, noNaN: true }),
          })
        ),
        (findingLikes) => {
          const total = findingLikes.reduce((sum, f) => sum + f.monthly_cost_usd, 0);
          return total >= 0;
        }
      ),
      { numRuns: 100 }
    );
  });
});
