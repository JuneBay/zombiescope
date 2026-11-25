import Ajv2020 from 'ajv/dist/2020';
import addFormats from 'ajv-formats';
import { ParseResult, Report } from '../types/report';
// Static import so the schema is bundled for the browser (no Node fs at runtime).
import schema from '../../../schema/report.schema.json';

// Compile the schema once at module load
const ajv = new Ajv2020();
addFormats(ajv);
const validateReport = ajv.compile(schema);

/**
 * Validates `raw` against schema/report.schema.json using Ajv.
 * Never throws. Returns ParseResult discriminated union.
 * If raw is a string, parses it as JSON first.
 * Feature: graveyard-ui, Requirement 3.3, 3.4, 20.1, 20.2, 20.4, 20.5
 */
export function parseReport(raw: unknown): ParseResult {
  try {
    let data: unknown = raw;

    // If raw is a string, parse it as JSON
    if (typeof raw === 'string') {
      try {
        data = JSON.parse(raw);
      } catch {
        return {
          ok: false,
          error: {
            message: 'Could not read this file: it is not valid JSON.',
          },
        };
      }
    }

    // Validate against schema
    const valid = validateReport(data);
    if (!valid && validateReport.errors) {
      const firstError = validateReport.errors[0];
      let failingField = firstError.instancePath;

      // For "required" errors, append the missing property name
      if (firstError.keyword === 'required' && firstError.params.missingProperty) {
        if (failingField) {
          failingField += '/' + firstError.params.missingProperty;
        } else {
          failingField = firstError.params.missingProperty;
        }
      }

      // Remove leading slash
      if (failingField.startsWith('/')) {
        failingField = failingField.substring(1);
      }

      return {
        ok: false,
        error: {
          message: `This report is not valid: field \`${failingField || '(root)'}\` is missing or has the wrong type.`,
          failingField: failingField || undefined,
        },
      };
    }

    if (!valid) {
      return {
        ok: false,
        error: {
          message: 'This report is not valid: unknown validation error.',
        },
      };
    }

    // Cast to Report after validation
    return {
      ok: true,
      report: data as Report,
    };
  } catch {
    // Catch any unexpected errors and return a safe result
    return {
      ok: false,
      error: {
        message: 'Could not read this file: an unexpected error occurred.',
      },
    };
  }
}
