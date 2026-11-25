import { describe, it } from 'vitest';
import * as fc from 'fast-check';
import { formatEpitaph } from '../epitaph';
import { arbitraryFinding } from './arbitraries';

describe('epitaph.property', () => {
  // Feature: graveyard-ui, Property 12: Epitaph completeness
  it('P12: formatEpitaph returns resource_type, display_id, region and "$X / month (estimate)"', () => {
    fc.assert(
      fc.property(arbitraryFinding(), (finding) => {
        const epitaph = formatEpitaph(finding);

        // Must contain resource_type
        if (epitaph.resourceType !== finding.resource_type) {
          return false;
        }

        // Must contain display_id
        if (epitaph.displayId !== finding.display_id) {
          return false;
        }

        // Must contain region
        if (epitaph.region !== finding.region) {
          return false;
        }

        // Must contain monthly cost in format "$X.XX / month (estimate)"
        const costPattern = /^\$[\d.]+\s\/\smonth\s\(estimate\)$/;
        if (!costPattern.test(epitaph.monthlyCost)) {
          return false;
        }

        // Parse the cost value and verify it matches the finding's cost
        const costMatch = epitaph.monthlyCost.match(/^\$([0-9.]+)/);
        if (!costMatch) {
          return false;
        }
        const parsedCost = parseFloat(costMatch[1]);
        const tolerance = 0.01;
        if (Math.abs(parsedCost - finding.monthly_cost_usd) >= tolerance) {
          return false;
        }

        return true;
      }),
      { numRuns: 100 }
    );
  });
});
