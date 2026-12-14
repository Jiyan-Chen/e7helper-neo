import { QueryClient } from "@tanstack/react-query";

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: { staleTime: 10_000, retry: 1, refetchOnWindowFocus: false },
  },
});

// 查询键集中放在这里，事件到来时按键失效
export const qk = {
  modules: ["modules"] as const,
  module: (id: string) => ["module", id] as const,
  timers: (id: string) => ["timers", id] as const,
  stats: (id: string) => ["stats", id] as const,
  /** 条数不同的列表分开缓存（模块页「最近运行」和运行记录页条数不同）；前缀 ["history"] 用来整体失效 */
  history: (module: string | undefined, limit: number) => ["history", module ?? "*", limit] as const,
  schedules: ["schedules"] as const,
  instances: ["instances"] as const,
  flows: ["flows"] as const,
  flow: (id: string) => ["flows", id] as const,
  userTemplates: ["user-templates"] as const,
  heroes: ["heroes"] as const,
  heroDetail: (code: string) => ["heroes", code, "detail"] as const,
  heroBuilds: (code: string) => ["heroes", code, "builds"] as const,
  rtaModel: ["rta", "model"] as const,
  rtaPriors: ["rta", "priors"] as const,
  rtaPool: ["rta", "pool"] as const,
};
