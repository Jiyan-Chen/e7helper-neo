// CR09-03：运行记录按条数分开缓存（模块页最近运行 6 条，运行记录页 100 条）。
import { describe, expect, it } from "vitest";
import { qk } from "./query";

describe("qk.history", () => {
  it("条数不同的键不同，前缀都是 history", () => {
    const recent = qk.history("daily", 6);
    const page = qk.history("daily", 100);
    expect(recent).not.toEqual(page);
    expect(recent[0]).toBe("history");
    expect(page[0]).toBe("history");
    expect(qk.history(undefined, 100)).toEqual(["history", "*", 100]);
  });
});
