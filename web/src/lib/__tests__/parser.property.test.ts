import { describe, it, expect } from 'vitest';
import * as fc from 'fast-check';
import { parseReport } from '../parser';
import { arbitraryValidReport, arbitraryMissingFieldReport } from './arbitraries';
import demoReport from '../../../public/demo/report.json';

describe('parser.property', () => {
  // Feature: graveyard-ui, Property 6: Parser safety (never throws)
  it('P6: parseReport never throws for any input', () => {
    fc.assert(
      fc.property(fc.anything(), (value) => {
        try {
          const result = parseReport(value);
          // Must have ok property
          return 'ok' in result && (result.ok === true || result.ok === false);
        } catch {
          return false;
        }
      }),
      { numRuns: 100 }
    );
  });

  // Feature: graveyard-ui, Property 7: Parser schema rejection
  it('P7: parseReport rejects objects missing required top-level fields', () => {
    fc.assert(
      fc.property(arbitraryMissingFieldReport(), (obj) => {
        const result = parseReport(obj);
        return (
          result.ok === false &&
          typeof result.error.failingField === 'string' &&
          result.error.failingField.length > 0
        );
      }),
      { numRuns: 100 }
    );
  });

  // Feature: graveyard-ui, Property 7: Parser schema rejection
  it('P7: parseReport accepts fully valid Report objects', () => {
    fc.assert(
      fc.property(arbitraryValidReport(), (report) => {
        const result = parseReport(report);
        return result.ok === true;
      }),
      { numRuns: 100 }
    );
  });

  // Feature: graveyard-ui, Property 13: Parser round-trip integrity
  it('P13: parseReport round-trips valid Report through JSON.stringify', () => {
    fc.assert(
      fc.property(arbitraryValidReport(), (report) => {
        const serialized = JSON.stringify(report);
        const result = parseReport(serialized);

        expect(result.ok).toBe(true);
        if (!result.ok) {
          return false;
        }

        expect(result.report).toEqual(report);
        return true;
      }),
      { numRuns: 100 }
    );
  });

  it('demo/report.json parses with ok:true', () => {
    const result = parseReport(demoReport);
    expect(result.ok).toBe(true);
    if (result.ok) {
      expect(result.report.schema_version).toBe('1.1.0');
      expect(Array.isArray(result.report.findings)).toBe(true);
    }
  });

  it('demo report without schema_version gives ok:false with failingField "schema_version"', () => {
    const demoWithoutVersion = { ...demoReport };
    delete (demoWithoutVersion as any).schema_version;

    const result = parseReport(demoWithoutVersion);
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(result.error.failingField).toBe('schema_version');
    }
  });
});

