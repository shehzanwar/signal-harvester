// Private site only: the House trades written into the morning's export.
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { HouseFile } from "../lib/house";
import { IS_PRIVATE } from "../lib/session";

export function useHouseTrades(): HouseFile | null {
  const { data = null } = useQuery({
    queryKey: ["house-trades"], queryFn: api.houseTrades, enabled: IS_PRIVATE, staleTime: Infinity,
  });
  return data;
}
