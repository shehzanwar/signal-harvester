import { useLayoutEffect, useRef } from "react";
import { EditionBanner } from "./EditionBanner";
import { SignInAgain } from "./SignInAgain";

/**
 * The bars fixed to the top of the screen. Their height goes to the styles as
 * --banner, so the page starts below them. It is measured because the text can
 * wrap and both bars can show at once.
 */
export function Notices() {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const el = ref.current!;
    const root = document.documentElement;
    const observer = new ResizeObserver(() => root.style.setProperty("--banner", `${el.getBoundingClientRect().height}px`));
    observer.observe(el);
    return () => {
      observer.disconnect();
      root.style.removeProperty("--banner");
    };
  }, []);
  return (
    <div ref={ref} className="notices">
      <SignInAgain />
      <EditionBanner />
    </div>
  );
}
