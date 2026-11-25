import { useReducer } from "react";
import { appReducer, initialAppState } from "./state/appReducer";
import { useHashRoute } from "./hooks/useHashRoute";

export default function App() {
  const [appState] = useReducer(appReducer, initialAppState);
  const [route] = useHashRoute();

  return (
    <div>
      <h1>ZombieScope Graveyard</h1>
      <p>Route: {route}</p>
      <p>Phase: {appState.phase}</p>
    </div>
  );
}
