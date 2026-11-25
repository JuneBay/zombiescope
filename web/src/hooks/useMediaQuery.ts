import { useState, useEffect } from 'react';

/**
 * useMediaQuery hook for responding to media queries in the browser.
 * Returns true if the media query matches, false otherwise.
 *
 * @param query - A valid CSS media query string (e.g., "(prefers-reduced-motion: reduce)")
 * @returns true if the query matches, false otherwise
 */
export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState<boolean>(false);

  useEffect(() => {
    // Check if matchMedia is available (it's not available in all JS environments)
    if (!window.matchMedia) {
      return;
    }

    const mediaQueryList = window.matchMedia(query);

    // Set initial value
    setMatches(mediaQueryList.matches);

    // Define listener function
    const handleChange = (e: MediaQueryListEvent) => {
      setMatches(e.matches);
    };

    // Add listener (supports both old and new API)
    if (mediaQueryList.addEventListener) {
      mediaQueryList.addEventListener('change', handleChange);
      return () => {
        mediaQueryList.removeEventListener('change', handleChange);
      };
    } else if (mediaQueryList.addListener) {
      // Fallback for older browsers
      mediaQueryList.addListener(handleChange);
      return () => {
        mediaQueryList.removeListener(handleChange);
      };
    }
  }, [query]);

  return matches;
}
