// CR09-02：持续收菜只认带标记的那条计划（兼容加标记之前建的），玩家自己建的同类计划不算。
import { describe, expect, it } from "vitest";
import type { Schedule, SchedulesSnapshot } from "@/lib/types";
import { CONTINUOUS_NAME, CONTINUOUS_TAG, findContinuous } from "./Continuous";

const plan = (id: string, over: Partial<Schedule> = {}): Schedule => ({
  id,
  module: "daily",
  module_name: "日常收取",
  name: "",
  enabled: true,
  trigger: { type: "module", min_interval_minutes: 10 },
  config: {},
  timeout: null,
  on_busy: "queue",
  max_wait_minutes: 30,
  state: { created: "2026-12-01T00:00:00Z" } as Schedule["state"],
  ...over,
});
const snap = (...schedules: Schedule[]): SchedulesSnapshot => ({ paused: false, schedules });

describe("findContinuous", () => {
  it("玩家自己建的「日常收取 + 按游戏时间」不算持续收菜", () => {
    expect(findContinuous(snap(plan("mine", { name: "不买商店" })))).toBeUndefined();
    expect(findContinuous(snap(plan("mine2", { tag: null })))).toBeUndefined();
  });

  it("有带标记的就只认它", () => {
    const own = plan("mine", { name: "不买商店" });
    const legacyLike = plan("named", { name: CONTINUOUS_NAME });
    const tagged = plan("cont", { name: CONTINUOUS_NAME, tag: CONTINUOUS_TAG });
    expect(findContinuous(snap(own, legacyLike, tagged))?.id).toBe("cont");
  });

  it("标记还在、触发方式被玩家改了也认", () => {
    const tagged = plan("cont", { tag: CONTINUOUS_TAG, trigger: { type: "daily", at: "18:00" } });
    expect(findContinuous(snap(plan("mine"), tagged))?.id).toBe("cont");
  });

  it("加标记之前建的持续收菜（名字没改）照样认", () => {
    const own = plan("mine", { name: "不买商店" });
    const legacy = plan("old", { name: CONTINUOUS_NAME });
    expect(findContinuous(snap(own, legacy))?.id).toBe("old");
  });

  it("换成别的功能的计划不认", () => {
    expect(findContinuous(snap(plan("x", { module: "secret_shop", tag: CONTINUOUS_TAG })))).toBeUndefined();
  });
});
