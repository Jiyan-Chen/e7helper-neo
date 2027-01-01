// CR09-05：所选范围内一次刷新都没有时，图表显示空状态，不显示「最多 1」。
// FX-12：正在进行的运行显示「进行中」。
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Api, setApi } from "@/lib/api";
import type { ModuleDetail } from "@/lib/types";
import { type Bucket, dateKey, type ShopReport, type ShopRun } from "./report";
import { Chart, ShopHistory } from "./ShopHistory";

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

it("还没结束的运行显示「进行中」，结束的显示停止原因", async () => {
  const today = dateKey(new Date());
  const run = (time: string, extra: Partial<ShopRun>): ShopRun => ({
    started: `${today}T${time}`, ended: null, refreshes: 2, skystone_spent: 6, gold_spent: 0, pages: 3, bought: {},
    purchases: [], channel_switches: 0, max_misses: 0, failures: 0, stop_reason: "", ...extra,
  });
  const report: ShopReport = {
    days: [{ date: today, runs: 2, refreshes: 4, skystone_spent: 12, gold_spent: 0, pages: 6, bought: {}, channel_switches: 0 }],
    runs: [run("00:00:02", {}), run("00:00:01", { ended: `${today}T00:00:02`, stop_reason: "手动停止" })],
    run_count: 2,
  };
  const api = new Api("", null);
  setApi(api);
  vi.spyOn(api, "moduleGet").mockResolvedValue(report);
  render(<QueryClientProvider client={new QueryClient()}><ShopHistory module={{} as ModuleDetail} config={{}} /></QueryClientProvider>);
  expect(await screen.findByText("手动停止")).toBeTruthy();
  expect(screen.getAllByText("进行中")).toHaveLength(1);
});
