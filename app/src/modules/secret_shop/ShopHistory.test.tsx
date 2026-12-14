// CR09-05：所选范围内一次刷新都没有时，图表显示空状态，不显示「最多 1」。
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { Bucket } from "./report";
import { Chart } from "./ShopHistory";

const bar = (i: number, refreshes: number): Bucket => ({
  key: `d${i}`, label: `12/${i}`, title: `12月${i}日`, span: 1,
  refreshes, skystone: refreshes * 3, gold: 0, runs: refreshes > 0 ? 1 : 0, bought: {},
});

afterEach(cleanup);

describe("刷新次数图表", () => {
  it("全是 0：显示空状态", () => {
    render(<Chart bars={[1, 2, 3, 4, 5, 6, 7].map((i) => bar(i, 0))} weekly={false} />);
    expect(screen.getByText("这段时间没有刷新。")).toBeTruthy();
    expect(screen.queryByText(/最多/)).toBeNull();
  });

  it("有刷新：显示真实最大值", () => {
    render(<Chart bars={[bar(1, 0), bar(2, 37), bar(3, 12)]} weekly={false} />);
    expect(screen.getByText("最多 37")).toBeTruthy();
  });
});
