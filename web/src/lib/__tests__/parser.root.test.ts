import { describe, it, expect } from 'vitest';
import { parseReport } from '../parser';

describe('parser root-level errors', () => {
  for (const raw of ['42', '[]', '"x"']) {
    it(`non-object JSON ${raw} names the field (root)`, () => {
      const result = parseReport(raw);
      expect(result.ok).toBe(false);
      if (!result.ok) {
        expect(result.error.message).toBe(
          'This report is not valid: field `(root)` is missing or has the wrong type.',
        );
      }
    });
  }
});
