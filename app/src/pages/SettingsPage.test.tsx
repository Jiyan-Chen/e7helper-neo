import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { Api, setApi } from "@/lib/api";
import { SettingsPage } from "./SettingsPage";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

it("设置页每 5 秒刷新 MuMu 启动状态，离开后停止", async () => {
  vi.useFakeTimers();
  const api = new Api("", null);
  setApi(api);
  const list = (started: boolean) => ({
    root: "", version: "1", instances: [{ index: 0, name: "MuMu", android_version: null, adb: null, started }],
  });
  const instances = vi.spyOn(api, "instances").mockResolvedValueOnce(list(false)).mockResolvedValue(list(true));
  const client = new QueryClient();
  const { unmount } = render(<QueryClientProvider client={client}><SettingsPage /></QueryClientProvider>);
  await act(() => vi.advanceTimersByTimeAsync(4999));
  expect(screen.getByText("未启动")).toBeTruthy();
  expect(instances).toHaveBeenCalledTimes(1);
  await act(() => vi.advanceTimersByTimeAsync(2));
  expect(screen.getByText("运行中")).toBeTruthy();
  unmount();
  await vi.advanceTimersByTimeAsync(5000);
  expect(instances).toHaveBeenCalledTimes(2);
});
