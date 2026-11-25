import { Report, Finding } from "../types/report";

export type SortKey = "cost_desc" | "age_desc";

export interface FilterState {
  regions: string[];
  resourceTypes: string[];
  minCostUsd: number | null;
  maxCostUsd: number | null;
}

export type ResurrectStore = ReadonlySet<string>;

export interface AppState {
  phase: "landing" | "graveyard" | "error";
  report: Report | null;
  parseError: string | null;
  filters: FilterState;
  sort: SortKey;
  resurrected: ResurrectStore;
  panelFinding: Finding | null;
  soundEnabled: boolean;
  motionReduced: boolean;
}

export type AppAction =
  | { type: "SET_REPORT"; report: Report }
  | { type: "SET_PARSE_ERROR"; error: string }
  | { type: "RESET_TO_LANDING" }
  | { type: "NAVIGATE_TO_GRAVEYARD" }
  | { type: "UPDATE_FILTERS"; filters: FilterState }
  | { type: "UPDATE_SORT"; sort: SortKey }
  | { type: "SET_PANEL_FINDING"; finding: Finding | null }
  | { type: "RESURRECT"; displayId: string }
  | { type: "UNRESURRECT"; displayId: string }
  | { type: "HYDRATE_RESURRECTED"; store: ResurrectStore }
  | { type: "TOGGLE_SOUND"; enabled: boolean }
  | { type: "SET_MOTION_REDUCED"; reduced: boolean };

export const initialAppState: AppState = {
  phase: "landing",
  report: null,
  parseError: null,
  filters: {
    regions: [],
    resourceTypes: [],
    minCostUsd: null,
    maxCostUsd: null,
  },
  sort: "cost_desc",
  resurrected: new Set(),
  panelFinding: null,
  soundEnabled: false,
  motionReduced: false,
};

export function appReducer(state: AppState, action: AppAction): AppState {
  switch (action.type) {
    case "SET_REPORT":
      return {
        ...state,
        report: action.report,
        phase: "graveyard",
        parseError: null,
      };

    case "SET_PARSE_ERROR":
      return {
        ...state,
        parseError: action.error,
        phase: "error",
      };

    case "RESET_TO_LANDING":
      return {
        ...initialAppState,
        resurrected: state.resurrected,
        soundEnabled: state.soundEnabled,
        motionReduced: state.motionReduced,
      };

    case "NAVIGATE_TO_GRAVEYARD":
      return {
        ...state,
        phase: "graveyard",
      };

    case "UPDATE_FILTERS":
      return {
        ...state,
        filters: action.filters,
      };

    case "UPDATE_SORT":
      return {
        ...state,
        sort: action.sort,
      };

    case "SET_PANEL_FINDING":
      return {
        ...state,
        panelFinding: action.finding,
      };

    case "RESURRECT":
      return {
        ...state,
        resurrected: new Set(state.resurrected).add(action.displayId),
      };

    case "UNRESURRECT":
      const newSet = new Set(state.resurrected);
      newSet.delete(action.displayId);
      return {
        ...state,
        resurrected: newSet,
      };

    case "HYDRATE_RESURRECTED":
      return {
        ...state,
        resurrected: action.store,
      };

    case "TOGGLE_SOUND":
      return {
        ...state,
        soundEnabled: action.enabled,
      };

    case "SET_MOTION_REDUCED":
      return {
        ...state,
        motionReduced: action.reduced,
      };

    default:
      return state;
  }
}
