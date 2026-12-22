// Private site only: insiders' trades and fund changes written into the morning's export.
import { useQuery } from "@tanstack/react-query";
import { api } from "../api/client";
import type { FundsFile, InsidersFile } from "../lib/insiders";
import { IS_PRIVATE } from "../lib/session";

export function useInsiders(): { insiders?: InsidersFile | null; funds?: FundsFile | null } {
  const options = { enabled: IS_PRIVATE, staleTime: Infinity };
  const insiders = useQuery({ queryKey: ["insiders"], queryFn: api.insiders, ...options });
  const funds = useQuery({ queryKey: ["funds"], queryFn: api.funds, ...options });
  return { insiders: insiders.data, funds: funds.data };
}
