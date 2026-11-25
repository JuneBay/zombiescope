import { useReducer, useEffect } from "react";
import { appReducer, initialAppState } from "./state/appReducer";
import { parseReport } from "./lib/parser";
import { deserialiseStore, serialiseStore } from "./lib/resurrect";
import { LandingScreen } from "./components/LandingScreen";
import { GraveyardScene } from "./components/GraveyardScene";

export default function App() {
  const [appState, dispatch] = useReducer(appReducer, initialAppState);

  // Hydrate resurrected findings from localStorage on mount
  useEffect(() => {
    const stored = localStorage.getItem("zombiescope:resurrected");
    if (stored) {
      const store = deserialiseStore(stored);
      dispatch({ type: "HYDRATE_RESURRECTED", store });
    }
  }, []);

  // Persist resurrected findings to localStorage
  useEffect(() => {
    if (appState.resurrected.size > 0) {
      try {
        localStorage.setItem("zombiescope:resurrected", serialiseStore(appState.resurrected));
      } catch {
        // Silent fallback on quota error
      }
    }
  }, [appState.resurrected]);

  const handleLoadDemo = async () => {
    try {
      const demoPath = `${import.meta.env.BASE_URL ?? "/"}demo/report.json`;
      const response = await fetch(demoPath);
      if (!response.ok) {
        throw new Error("Failed to load demo report");
      }
      const json = await response.json();
      const result = parseReport(json);
      
      if (result.ok) {
        dispatch({ type: "SET_REPORT", report: result.report });
      } else {
        const errorMsg = result.error.failingField 
          ? `Invalid field: ${result.error.failingField}` 
          : result.error.message;
        dispatch({ type: "SET_PARSE_ERROR", error: errorMsg });
      }
    } catch (err) {
      dispatch({ type: "SET_PARSE_ERROR", error: err instanceof Error ? err.message : "Failed to load demo report" });
    }
  };

  const handleLoadFile = async (file: File) => {
    try {
      const text = await file.text();
      const json = JSON.parse(text);
      const result = parseReport(json);

      if (result.ok) {
        dispatch({ type: "SET_REPORT", report: result.report });
      } else {
        const errorMsg = result.error.failingField 
          ? `Invalid field: ${result.error.failingField}` 
          : result.error.message;
        dispatch({ type: "SET_PARSE_ERROR", error: errorMsg });
      }
    } catch (err) {
      if (err instanceof SyntaxError) {
        dispatch({ type: "SET_PARSE_ERROR", error: "Invalid JSON format" });
      } else {
        dispatch({ type: "SET_PARSE_ERROR", error: err instanceof Error ? err.message : "Failed to read file" });
      }
    }
  };

  return (
    <div>
      {appState.phase === "landing" && (
        <LandingScreen
          onLoadDemo={handleLoadDemo}
          onLoadFile={handleLoadFile}
          parseError={appState.parseError}
        />
      )}

      {appState.phase === "graveyard" && appState.report && (
        <GraveyardScene
          findings={appState.report.findings}
          filters={appState.filters}
          sort={appState.sort}
          resurrected={appState.resurrected}
          onTombstoneOpen={(finding) => dispatch({ type: "SET_PANEL_FINDING", finding })}
          onResurrect={(displayId) => dispatch({ type: "RESURRECT", displayId })}
        />
      )}

      {appState.phase === "error" && appState.parseError && (
        <div style={{ padding: "2rem", color: "red", textAlign: "center" }}>
          <h2>Error</h2>
          <p>{appState.parseError}</p>
          <button onClick={() => dispatch({ type: "RESET_TO_LANDING" })}>
            Back to Landing
          </button>
        </div>
      )}
    </div>
  );
}
