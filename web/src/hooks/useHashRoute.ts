import { useState, useEffect } from "react";

export type Route = "/" | "/graveyard";

/**
 * Hash-based routing hook.
 * Returns the current route and a function to navigate to a new route.
 * Defaults to "/" if hash is empty or invalid.
 */
export function useHashRoute(): [Route, (route: Route) => void] {
  const [route, setRoute] = useState<Route>(getRouteFromHash);

  useEffect(() => {
    const handleHashChange = () => {
      setRoute(getRouteFromHash());
    };

    window.addEventListener("hashchange", handleHashChange);
    return () => window.removeEventListener("hashchange", handleHashChange);
  }, []);

  const navigate = (newRoute: Route) => {
    window.location.hash = newRoute === "/" ? "" : newRoute;
    setRoute(newRoute);
  };

  return [route, navigate];
}

function getRouteFromHash(): Route {
  const hash = window.location.hash.slice(1); // remove leading #
  if (hash === "/graveyard") return "/graveyard";
  return "/";
}
