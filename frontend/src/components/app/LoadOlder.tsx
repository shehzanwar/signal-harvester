import { useCallback, useEffect, useRef } from "react";

/** Loads the next older month when scrolled to, or on tap. */
export function LoadOlder({ loading, onLoad }: { loading: boolean; onLoad: () => void }) {
  const latest = useRef(onLoad);
  useEffect(() => {
    latest.current = onLoad;
  }, [onLoad]);

  // One observer for the button's lifetime: it fires when the button comes into
  // view, not again while it stays there, so months do not load in a chain.
  const observer = useRef<IntersectionObserver | null>(null);
  const attach = useCallback((el: HTMLButtonElement | null) => {
    observer.current?.disconnect();
    if (!el) return;
    observer.current = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) latest.current();
    });
    observer.current.observe(el);
  }, []);

  return (
    <button
      ref={attach}
      onClick={onLoad}
      disabled={loading}
      className="mt-6 w-full rounded-lg border border-neutral-800 py-3 text-sm text-neutral-400 hover:text-neutral-200"
    >
      {loading ? "Loading older stories…" : "Load older stories"}
    </button>
  );
}
