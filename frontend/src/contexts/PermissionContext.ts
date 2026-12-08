import { createContext, useContext } from "react";

export const PermissionContext = createContext<readonly string[]>([]);

export function useCurrentPermissions(): readonly string[] {
  return useContext(PermissionContext);
}
