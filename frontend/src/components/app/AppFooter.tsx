import { IS_STATIC_MODE } from "../../api/client";
import type { ProfileInfo } from "../../types";

export function AppFooter({ profile }: { profile?: ProfileInfo | null }) {
  return (
    <footer className="border-t border-neutral-800 mt-12 py-4 text-center text-xs text-neutral-700">
      {profile && (
        <>
          Profile: <code className="text-neutral-600">{profile.profile}</code>
          {" · "}Model: <code className="text-neutral-600">{profile.model}</code>
          {" · "}
        </>
      )}
      {!IS_STATIC_MODE && (
        <a href="/api/docs" className="hover:text-neutral-500 underline underline-offset-2" target="_blank">
          API docs
        </a>
      )}
    </footer>
  );
}
