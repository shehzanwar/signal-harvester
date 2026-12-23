import { useEffect, useRef, useState } from "react";
import { TAP_SLOP } from "../lib/gestures";
import { useIsMobile } from "../lib/hooks";

const DISMISS_THRESHOLD = 120;
export const MAX_DRAG = 300;

/**
 * Swipe-down-to-dismiss for the story page (mobile only). It arms only when the
 * page is scrolled to the very top: a downward drag there is otherwise a dead
 * gesture, so it does not fight the page's own scrolling.
 *
 * It uses touch events, not pointer events. On a phone the browser claims a
 * vertical drag for scrolling and sends the page a pointercancel part-way, so a
 * pointer-based drag worked only when the browser happened not to take over. A
 * non-passive touchmove can cancel that scroll, which makes the drag reliable.
 */
export function usePanelSwipeDismiss(onClose: () => void, page?: string) {
  const isMobile = useIsMobile();
  const panelRef = useRef<HTMLElement>(null);
  const [dragY, setDragY] = useState(0);
  const [dragging, setDragging] = useState(false);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    const el = panelRef.current;
    if (!el || !isMobile) return;
    let startX = 0;
    let startY = 0;
    let dy = 0;
    let armed = false;
    let locked = false;

    const reset = () => {
      armed = false;
      locked = false;
      dy = 0;
      setDragY(0);
      setDragging(false);
    };

    const start = (e: TouchEvent) => {
      if (e.touches.length !== 1 || el.scrollTop > 0) {
        // A second finger cancels a drag in progress: letting go must not close the page.
        reset();
        return;
      }
      startX = e.touches[0].clientX;
      startY = e.touches[0].clientY;
      dy = 0;
      armed = true;
      locked = false;
    };

    const move = (e: TouchEvent) => {
      if (!armed) return;
      const t = e.touches[0];
      const down = t.clientY - startY;
      const across = Math.abs(t.clientX - startX);
      if (!locked) {
        // Up, sideways, or a page that has since scrolled: leave it to the browser.
        if (el.scrollTop > 0 || down < -TAP_SLOP || (across > TAP_SLOP && across > down)) {
          armed = false;
          return;
        }
        if (down <= TAP_SLOP) return;
        locked = true;
        setDragging(true);
      }
      if (e.cancelable) e.preventDefault();
      dy = Math.max(0, Math.min(down, MAX_DRAG));
      setDragY(dy);
    };

    const end = () => {
      const shouldClose = locked && dy > DISMISS_THRESHOLD;
      reset();
      if (shouldClose) closeRef.current();
    };

    el.addEventListener("touchstart", start, { passive: true });
    el.addEventListener("touchmove", move, { passive: false });
    el.addEventListener("touchend", end);
    el.addEventListener("touchcancel", reset);
    return () => {
      el.removeEventListener("touchstart", start);
      el.removeEventListener("touchmove", move);
      el.removeEventListener("touchend", end);
      el.removeEventListener("touchcancel", reset);
      // A drag begun on one story must not carry over to the next.
      reset();
    };
  }, [isMobile, page]);

  return { panelRef, dragY, dragging, handlers: {} };
}
