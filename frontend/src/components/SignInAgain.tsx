import { useEffect, useState } from "react";
import { onSessionExpired, sessionExpired } from "../lib/session";

/** Private site only: shown when the login has expired. */
export function SignInAgain() {
  const [expired, setExpired] = useState(sessionExpired);
  useEffect(() => onSessionExpired(() => setExpired(true)), []);
  if (!expired) return null;
  return (
    <div role="alert" className="banner">
      <span>Your sign-in has expired. These stories may be out of date.</span>
      {/* A full page load goes to the Access login. */}
      <button type="button" onClick={() => window.location.reload()}>Sign in again</button>
    </div>
  );
}
