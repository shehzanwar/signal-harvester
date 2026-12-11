// A finger rarely lands and lifts on the same pixel. Movement up to this many
// pixels is still a tap: a drag handler that captures the pointer sooner takes
// the click away from the button under the finger.
export const TAP_SLOP = 10;
