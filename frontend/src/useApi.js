import { useEffect, useState } from "react";

// Runs an API call when the component appears (and again when `deps` change).
// Returns { data, error, loading }. Results from an outdated call are ignored,
// so quickly switching stations never shows the wrong station's data.
export function useApi(call, deps = []) {
  const [state, setState] = useState({ data: null, error: null, loading: true });

  useEffect(() => {
    let current = true;
    setState((s) => ({ ...s, loading: true, error: null }));
    call()
      .then((data) => current && setState({ data, error: null, loading: false }))
      .catch((error) => current && setState({ data: null, error, loading: false }));
    return () => {
      current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  return state;
}
