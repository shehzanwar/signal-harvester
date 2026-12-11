import { useEffect, useState } from "react";
import { onSessionExpired, sessionExpired } from "../../lib/session";

/** Private site only: shown when the login has expired. */
export function SignInAgain() {
  const [expired, setExpired] = useState(sessionExpired);
  useEffect(() => onSessionExpired(() => setExpired(true)), []);
  if (!expired) return null;
  return (
    <div
      role="alert"
      className="fixed inset-x-0 top-0 z-[60] flex items-center justify-between gap-3 border-b border-amber-700 bg-amber-950 px-4 py-3 pt-[max(0.75rem,env(safe-area-inset-top))] text-sm text-amber-100"
    >
      <span>Your sign-in has expired. These stories may be out of date.</span>
      {/* A full page load goes to the Access login. */}
      <button
        onClick={() => window.location.reload()}
        className="shrink-0 rounded border border-amber-500 px-3 py-2 font-semibold"
      >
        Sign in again
      </button>
    </div>
  );
}
