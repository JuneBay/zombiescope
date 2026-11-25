import { describe, it } from 'vitest';
import * as fc from 'fast-check';
import { resurrect, unresurrect, serialiseStore, deserialiseStore } from '../resurrect';
import { arbitraryResurrectStore } from './arbitraries';

describe('resurrect.property', () => {
  // Feature: graveyard-ui, Property 10: Resurrect/un-resurrect round-trip
  it('P10: resurrect/unresurrect round-trip restores original store', () => {
    fc.assert(
      fc.property(
        fc.string().filter((s) => s.length > 0 && s.length < 30),
        arbitraryResurrectStore(),
        (displayId, store) => {
          // Only test when id is not already in store
          if (store.has(displayId)) {
            return true;
          }

          const resurrected = resurrect(displayId, store);
          const unresurrected = unresurrect(displayId, resurrected);

          // Should equal original store
          if (unresurrected.size !== store.size) {
            return false;
          }

          for (const id of store) {
            if (!unresurrected.has(id)) {
              return false;
            }
          }

          return true;
        }
      ),
      { numRuns: 100 }
    );
  });

  // Feature: graveyard-ui (supplementary check, no numbered design property): store serialisation
  it('serialiseStore/deserialiseStore round-trip preserves string items', () => {
    fc.assert(
      fc.property(arbitraryResurrectStore(), (store) => {
        const serialised = serialiseStore(store);
        const deserialised = deserialiseStore(serialised);

        // Should be equal
        if (deserialised.size !== store.size) {
          return false;
        }

        for (const id of store) {
          if (!deserialised.has(id)) {
            return false;
          }
        }

        return true;
      }),
      { numRuns: 100 }
    );
  });

  // Feature: graveyard-ui (supplementary check, no numbered design property): store deserialisation
  it('deserialiseStore filters non-string items', () => {
    fc.assert(
      fc.property(
        fc.array(fc.oneof(fc.string(), fc.integer(), fc.boolean()), { maxLength: 10 }),
        (items) => {
          const json = JSON.stringify(items);
          const store = deserialiseStore(json);

          // All items in store should be strings
          for (const id of store) {
            if (typeof id !== 'string') {
              return false;
            }
          }

          return true;
        }
      ),
      { numRuns: 100 }
    );
  });
});
