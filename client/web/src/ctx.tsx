import { useQuery } from "@tanstack/react-query";
import { createContext, useContext } from "react";
import { api, type Group, type Row, type User } from "./api";

export type Ctx = { user: User; group: Group | null; groups: Group[]; setGroup: (id: number) => void };
export const AppCtx = createContext<Ctx>(null as never);
export const useApp = () => useContext(AppCtx);
export const useCanEdit = () => useApp().user.permissions.includes("records.write");
export const useCan = (p: string) => useApp().user.permissions.includes(p);
export const useCanAck = () => useApp().user.permissions.includes("alerts.ack");

/** Query scoped to the selected group; the group id is part of the cache key so groups never mix. */
export function useGroupQuery<T = Row[]>(path: string, opt: { refetch?: number; enabled?: boolean } = {}) {
  const gid = useApp().group!.id;
  return useQuery({
    queryKey: ["g", gid, path],
    queryFn: () => api<T>(`${path}${path.includes("?") ? "&" : "?"}group_id=${gid}`),
    refetchInterval: opt.refetch, enabled: opt.enabled ?? true,
  });
}
