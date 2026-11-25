import { Finding } from '../types/report';

export interface EpitaphData {
  resourceType: string;
  displayId: string;
  region: string;
  monthlyCost: string;
}

/**
 * Formats a finding into epitaph fields for display on the tombstone.
 * Returns the four required fields: resource_type, display_id, region, and "$X / month (estimate)".
 * Feature: graveyard-ui, Requirement 7.1
 */
export function formatEpitaph(finding: Finding): EpitaphData {
  return {
    resourceType: finding.resource_type,
    displayId: finding.display_id,
    region: finding.region,
    monthlyCost: `$${finding.monthly_cost_usd.toFixed(2)} / month (estimate)`,
  };
}
