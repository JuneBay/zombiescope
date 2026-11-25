import * as fc from 'fast-check';
import { Finding, Report, Meta, Coroner } from '../../types/report';
import { FilterState, ResurrectStore } from '../../state/appReducer';

/** Fixed list of resource types, shared by finding and filter generators. */
export const RESOURCE_TYPES = [
  'AWS::EC2::Volume',
  'AWS::EC2::EIP',
  'AWS::EC2::Instance',
  'AWS::EC2::Snapshot',
  'AWS::EC2::NatGateway',
  'AWS::ElasticLoadBalancingV2::LoadBalancer',
  'AWS::ElasticLoadBalancing::LoadBalancer',
] as const;

/**
 * Generate a valid Coroner object.
 */
export function arbitraryCoroner(): fc.Arbitrary<Coroner> {
  return fc.record({
    cause_of_death: fc.string().filter((s) => s.length > 0),
    risk: fc.string().filter((s) => s.length > 0),
    check_first: fc.tuple(
      fc.string().filter((s) => s.length > 0),
      fc.array(fc.string().filter((s) => s.length > 0))
    ).map(([first, rest]) => [first, ...rest] as [string, ...string[]]),
  });
}

/**
 * Generate a valid Finding object with arbitrary non-negative costs.
 */
export function arbitraryFinding(): fc.Arbitrary<Finding> {
  return fc.record({
    detector_id: fc
      .string()
      .filter((s) => s.length > 0 && s.length < 50)
      .map((s) => s.replace(/[^a-zA-Z0-9_-]/g, '_')),
    resource_type: fc.constantFrom(...RESOURCE_TYPES),
    display_id: fc
      .string()
      .filter((s) => s.length > 0 && s.length < 50)
      .map((s) => s.replace(/[^a-zA-Z0-9_-]/g, '_')),
    region: fc.oneof(
      fc.constant('us-east-1'),
      fc.constant('us-west-2'),
      fc.constant('eu-west-1'),
      fc.constant('ap-southeast-1')
    ),
    size_label: fc.string().filter((s) => s.length > 0 && s.length < 20),
    age_days: fc.integer({ min: 0, max: 1000 }),
    evidence: fc.tuple(
      fc.string().filter((s) => s.length > 0),
      fc.array(fc.string().filter((s) => s.length > 0))
    ).map(([first, rest]) => [first, ...rest] as [string, ...string[]]),
    // Normalise -0 to 0 so JSON round-trips compare deep-equal.
    monthly_cost_usd: fc
      .float({
        min: 0,
        max: 10000,
        noNaN: true,
      })
      .map((n) => (Object.is(n, -0) ? 0 : n)),
    cost_is_estimate: fc.constant(true as const),
    exorcism_plan: fc.string().filter((s) => s.length > 0),
    coroner: fc.oneof(fc.constant(null), arbitraryCoroner()),
  });
}

/**
 * Generate a valid Meta object.
 */
export function arbitraryMeta(): fc.Arbitrary<Meta> {
  return fc.record({
    scanned_at: fc.date({ min: new Date('2020-01-01'), max: new Date() }).map((d) => d.toISOString()),
    scanner_version: fc
      .tuple(fc.integer({ min: 0, max: 9 }), fc.integer({ min: 0, max: 9 }), fc.integer({ min: 0, max: 9 }))
      .map(([a, b, c]) => `${a}.${b}.${c}`),
    regions_scanned: fc.array(
      fc.oneof(
        fc.constant('us-east-1'),
        fc.constant('us-west-2'),
        fc.constant('eu-west-1'),
        fc.constant('ap-southeast-1')
      ),
      { maxLength: 4 }
    ),
    regions_skipped: fc.array(
      fc.record({
        region: fc.oneof(
          fc.constant('us-east-1'),
          fc.constant('us-west-2'),
          fc.constant('eu-west-1')
        ),
        reason: fc.string().filter((s) => s.length > 0),
      }),
      { maxLength: 2 }
    ),
    coroner_enabled: fc.boolean(),
    redacted: fc.boolean(),
  });
}

/**
 * Generate a valid Report that passes schema validation.
 */
export function arbitraryValidReport(): fc.Arbitrary<Report> {
  return fc.record({
    schema_version: fc.constant('1.0.0' as const),
    meta: arbitraryMeta(),
    findings: fc.array(arbitraryFinding(), { maxLength: 100 }),
  });
}

/**
 * Generate a FilterState that may or may not match findings.
 */
export function arbitraryFilterState(): fc.Arbitrary<FilterState> {
  return fc.record({
    regions: fc.array(
      fc.oneof(
        fc.constant('us-east-1'),
        fc.constant('us-west-2'),
        fc.constant('eu-west-1'),
        fc.constant('ap-southeast-1'),
        fc.string().filter((s) => s.length > 0 && s.length < 20)
      ),
      { maxLength: 4 }
    ),
    resourceTypes: fc.array(fc.constantFrom(...RESOURCE_TYPES), { maxLength: 4 }),
    minCostUsd: fc.oneof(
      fc.constant(null),
      fc.float({ min: 0, max: 1000, noNaN: true })
    ),
    maxCostUsd: fc.oneof(
      fc.constant(null),
      fc.float({ min: 0, max: 10000, noNaN: true })
    ),
  });
}

/**
 * Generate a ResurrectStore (set of display IDs).
 */
export function arbitraryResurrectStore(): fc.Arbitrary<ResurrectStore> {
  return fc
    .array(fc.string().filter((s) => s.length > 0 && s.length < 30), {
      maxLength: 20,
    })
    .map((arr) => new Set(arr) as ResurrectStore);
}

/**
 * Generate a Report with one or more required top-level fields missing.
 */
export function arbitraryMissingFieldReport(): fc.Arbitrary<Record<string, unknown>> {
  return fc
    .tuple(
      arbitraryMeta(),
      fc.array(arbitraryFinding(), { maxLength: 100 })
    )
    .chain(([meta, findings]) => {
      // Randomly choose which required fields to omit
      return fc.oneof(
        fc.constant({ meta, findings } as Record<string, unknown>),
        fc.constant({ schema_version: '1.0.0', findings } as Record<string, unknown>),
        fc.constant({ schema_version: '1.0.0', meta } as Record<string, unknown>),
        fc.constant({ meta } as Record<string, unknown>),
        fc.constant({ schema_version: '1.0.0' } as Record<string, unknown>),
        fc.constant({} as Record<string, unknown>)
      );
    });
}
