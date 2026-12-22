// Private site only: the totals written into the morning's export, with this phone's
// "Always show" and "Hide" taps on top.
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { api } from "../api/client";
import { IS_PRIVATE } from "../lib/session";
import { sendTap, unpulledTaps } from "../lib/taps";
import { pinOf, pinsNow, type Pin, type Trader, type TradersFile } from "../lib/traders";
import { useTapCount } from "./usePersonal";

export function useTraders(): {
  file: TradersFile | null | undefined;
  pins: Record<string, Pin>;
  setPin: (person: Trader, pin: Pin | null) => void;
} {
  const { data } = useQuery({ queryKey: ["traders"], queryFn: api.traders, enabled: IS_PRIVATE, staleTime: Infinity });
  const taps = useTapCount();
  const pins = useMemo(
    () => (data ? pinsNow(data, unpulledTaps(data.pulled_at)) : {}),
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `taps` marks a new tap
    [data, taps],
  );
  const setPin = (person: Trader, pin: Pin | null) => {
    if (pin) sendTap(pin === "show" ? "show_trader" : "hide_trader", null, person.id);
    // A pin set under an earlier seat's id is cleared too.
    for (const id of [person.id, ...person.ids.filter((other) => other !== person.id)]) {
      if (pins[id] && (!pin || id !== person.id)) sendTap("reset_trader", null, id);
    }
  };
  return { file: data, pins, setPin };
}

export { pinOf };
