import { useReducer, useEffect, useState } from "react";
import { appReducer, initialAppState, type AppState } from "./state/appReducer";
import { parseReport } from "./lib/parser";
import { deserialiseStore, serialiseStore } from "./lib/resurrect";
import { LandingScreen } from "./components/LandingScreen";
import { GraveyardScene } from "./components/GraveyardScene";
import { CoronerPanel } from "./components/CoronerPanel";
import { SparedSection } from "./components/SparedSection";
import { ReportNotices } from "./components/ReportNotices";
import { playActivationTone } from "./components/SoundToggle";

function initAppState(): AppState {
  // Read the saved resurrect list once, synchronously, so React StrictMode's
  // double-run of effects cannot overwrite it with an empty set.
  try {
    const stored = localStorage.getItem("zombiescope:resurrected");
    if (stored) {
      return { ...initialAppState, resurrected: deserialiseStore(stored) };
    }
  } catch {
    // Storage unavailable (blocked or private mode): start with an empty store
  }
  return initialAppState;
}

export default function App() {
  const [appState, dispatch] = useReducer(appReducer, undefined, initAppState);
  const [isDemo, setIsDemo] = useState(false);

  // Persist resurrected findings to localStorage on every change
  useEffect(() => {
    try {
      localStorage.setItem("zombiescope:resurrected", serialiseStore(appState.resurrected));
    } catch {
      // Silent fallback on quota error
    }
  }, [appState.resurrected]);

  // Set data-reduced-motion attribute on document root
  useEffect(() => {
    if (appState.motionReduced) {
      document.documentElement.setAttribute('data-reduced-motion', '');
    } else {
      document.documentElement.removeAttribute('data-reduced-motion');
    }
  }, [appState.motionReduced]);

  const handleLoadDemo = async () => {
    try {
      const demoPath = `${import.meta.env.BASE_URL ?? "/"}demo/report.json`;
      const response = await fetch(demoPath);
      if (!response.ok) {
        throw new Error("Failed to load demo report");
      }
      const text = await response.text();
      const result = parseReport(text);
      
      if (result.ok) {
        setIsDemo(true);
        dispatch({ type: "SET_REPORT", report: result.report });
      } else {
        dispatch({ type: "SET_PARSE_ERROR", error: result.error.message });
      }
    } catch (err) {
      dispatch({ type: "SET_PARSE_ERROR", error: err instanceof Error ? err.message : "Failed to load demo report" });
    }
  };

  const handleLoadFile = async (file: File) => {
    try {
      const text = await file.text();
      const result = parseReport(text);

      if (result.ok) {
        setIsDemo(false);
        dispatch({ type: "SET_REPORT", report: result.report });
      } else {
        dispatch({ type: "SET_PARSE_ERROR", error: result.error.message });
      }
    } catch (err) {
      dispatch({ type: "SET_PARSE_ERROR", error: err instanceof Error ? err.message : "Failed to read file" });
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
        <>
          <ReportNotices meta={appState.report.meta} isDemo={isDemo} />
          <GraveyardScene
            findings={appState.report.findings}
            filters={appState.filters}
            sort={appState.sort}
            resurrected={appState.resurrected}
            motionReduced={appState.motionReduced}
            soundEnabled={appState.soundEnabled}
            onTombstoneOpen={(finding) => {
              playActivationTone(appState.soundEnabled);
              dispatch({ type: "SET_PANEL_FINDING", finding });
            }}
            onResurrect={(displayId) => dispatch({ type: "RESURRECT", displayId })}
            onUpdateFilters={(filters) => dispatch({ type: "UPDATE_FILTERS", filters })}
            onUpdateSort={(sort) => dispatch({ type: "UPDATE_SORT", sort })}
            onToggleMotion={(reduced) => dispatch({ type: "SET_MOTION_REDUCED", reduced })}
            onToggleSound={(enabled) => dispatch({ type: "TOGGLE_SOUND", enabled })}
          />

          {appState.panelFinding && (
            <CoronerPanel
              finding={appState.panelFinding}
              onClose={() => dispatch({ type: "SET_PANEL_FINDING", finding: null })}
              onResurrect={(displayId) => {
                dispatch({ type: "RESURRECT", displayId });
                dispatch({ type: "SET_PANEL_FINDING", finding: null });
              }}
            />
          )}

          {appState.resurrected.size > 0 && (
            <SparedSection
              findings={appState.report.findings}
              resurrected={appState.resurrected}
              onUnresurrect={(displayId) => dispatch({ type: "UNRESURRECT", displayId })}
            />
          )}
        </>
      )}
    </div>
  );
}
