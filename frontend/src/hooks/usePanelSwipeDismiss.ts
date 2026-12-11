import { useRef, useState } from "react";
import { TAP_SLOP } from "../lib/gestures";
import { useIsMobile } from "../lib/hooks";

const DISMISS_THRESHOLD = 150;
export const MAX_DRAG = 300;

/**
 * Swipe-down-to-dismiss for the detail panel (mobile only — see
 * onPointerDown's isMobile guard). Only arms when the panel is scrolled to
 * the very top: a downward drag there is otherwise a dead gesture (can't
 * scroll further up anyway), so repurposing it for dismiss doesn't fight the
 * panel's own scrolling.
 */
export function usePanelSwipeDismiss(onClose: () => void) {
  const isMobile = useIsMobile();
  const panelRef = useRef<HTMLElement>(null);
  const [dragY, setDragY] = useState(0);
  const [dragging, setDragging] = useState(false);
  const dragStartY = useRef(0);
  const dragArmed = useRef(false);
  const activePointerId = useRef<number | null>(null);

  const onPointerDown = (e: React.PointerEvent) => {
    if (!isMobile) return;
    if (!panelRef.current || panelRef.current.scrollTop > 0) return;
    dragStartY.current = e.clientY;
    dragArmed.current = true;
    activePointerId.current = e.pointerId;
  };

  const onPointerMove = (e: React.PointerEvent) => {
    if (!dragArmed.current || activePointerId.current !== e.pointerId) return;
    const dy = e.clientY - dragStartY.current;
    if (dy <= TAP_SLOP) return; // upward/no movement — leave native scroll alone
    // The panel is a modal overlay mounted alongside the page's own
    // pull-to-refresh handler (App.tsx) — without this, dragging the panel
    // down to dismiss would also bubble up and open the pull-to-refresh
    // indicator behind it.
    e.stopPropagation();
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      // best-effort only, see SwipeableCard's identical guard
    }
    setDragging(true);
    setDragY(Math.min(dy, MAX_DRAG));
  };

  const endDrag = () => {
    if (dragY > DISMISS_THRESHOLD) {
      onClose();
    }
    setDragY(0);
    setDragging(false);
    dragArmed.current = false;
    activePointerId.current = null;
  };

  return {
    panelRef,
    dragY,
    dragging,
    handlers: { onPointerDown, onPointerMove, onPointerUp: endDrag, onPointerCancel: endDrag },
  };
}
