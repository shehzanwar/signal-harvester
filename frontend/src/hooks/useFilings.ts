// Private site only: the officials' trades written into the morning's export.
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { FilingsFile, Source } from "../lib/filings";
import { IS_PRIVATE } from "../lib/session";

export function useFilings(): Partial<Record<Source, FilingsFile | null>> {
  const options = { enabled: IS_PRIVATE, staleTime: Infinity };
  const house = useQuery({ queryKey: ["house-trades"], queryFn: api.houseTrades, ...options });
  const senate = useQuery({ queryKey: ["senate-trades"], queryFn: api.senateTrades, ...options });
  const exec = useQuery({ queryKey: ["oge-trades"], queryFn: api.ogeTrades, ...options });
  return { house: house.data, senate: senate.data, exec: exec.data };
}
