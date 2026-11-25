import { ResurrectStore } from '../state/appReducer';

/**
 * Returns true if displayId is present in store.
 * Feature: graveyard-ui, Requirement 13.3, 14.2
 */
export function isResurrected(displayId: string, store: ResurrectStore): boolean {
  return store.has(displayId);
}

/**
 * Returns a new ResurrectStore that includes displayId.
 * If displayId is already present, returns a store equal to the input.
 * Idempotent.
 * Feature: graveyard-ui, Requirement 13.3, 14.2
 */
export function resurrect(displayId: string, store: ResurrectStore): ResurrectStore {
  if (store.has(displayId)) {
    return store;
  }
  return new Set([...store, displayId]) as ResurrectStore;
}

/**
 * Returns a new ResurrectStore that excludes displayId.
 * If displayId is absent, returns a store equal to the input.
 * round-trip: unresurrect(id, resurrect(id, s)) equals s when id was not in s.
 * Feature: graveyard-ui, Requirement 13.3, 14.2
 */
export function unresurrect(displayId: string, store: ResurrectStore): ResurrectStore {
  if (!store.has(displayId)) {
    return store;
  }
  const newSet = new Set(store);
  newSet.delete(displayId);
  return newSet as ResurrectStore;
}

/**
 * Serialises a ResurrectStore to a JSON string for localStorage.
 * Feature: graveyard-ui, Requirement 13.3
 */
export function serialiseStore(store: ResurrectStore): string {
  return JSON.stringify(Array.from(store));
}

/**
 * Deserialises a JSON string to a ResurrectStore.
 * Keeps only string items; falls back to empty set on any parse error.
 * Round-trip: deserialiseStore(serialiseStore(s)) equals s.
 * Feature: graveyard-ui, Requirement 13.3
 */
export function deserialiseStore(raw: string): ResurrectStore {
  try {
    const parsed = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      const stringItems = parsed.filter((item): item is string => typeof item === 'string');
      return new Set(stringItems) as ResurrectStore;
    }
  } catch {
    // Fall back to empty set on parse error
  }
  return new Set() as ResurrectStore;
}
