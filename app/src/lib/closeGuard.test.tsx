import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ConfirmHost } from "@/components/ui/Confirm";
import { useCloseGuard } from "./closeGuard";

type Handler = (event: { preventDefault: () => void }) => void;

const tauri = vi.hoisted(() => ({
  isTauri: vi.fn(),
  getCurrentWindow: vi.fn(),
  onCloseRequested: vi.fn(),
  destroy: vi.fn(),
  unlisten: vi.fn(),
}));
vi.mock("@tauri-apps/api/core", () => ({ isTauri: tauri.isTauri }));
vi.mock("@tauri-apps/api/window", () => ({ getCurrentWindow: tauri.getCurrentWindow }));

beforeEach(() => {
  vi.resetAllMocks();
  tauri.isTauri.mockReturnValue(true);
  tauri.getCurrentWindow.mockReturnValue({ onCloseRequested: tauri.onCloseRequested, destroy: tauri.destroy });
  tauri.onCloseRequested.mockResolvedValue(tauri.unlisten);
  tauri.destroy.mockResolvedValue(undefined);
});
afterEach(cleanup);

function Page({ dirty }: { dirty: boolean }) {
  useCloseGuard(dirty);
  return null;
}
const ui = (dirty: boolean) => <><Page dirty={dirty} /><ConfirmHost /></>;

/** 渲染并等监听注册完成。 */
async function open(dirty: boolean) {
  const view = render(ui(dirty));
  await act(async () => {});
  return view;
}

async function requestClose() {
  const preventDefault = vi.fn();
  const handler = tauri.onCloseRequested.mock.lastCall![0] as Handler;
  await act(async () => handler({ preventDefault }));
  return preventDefault;
}

const click = (name: string) => act(async () => { fireEvent.click(screen.getByRole("button", { name })); });

it("有未保存的修改时先确认：取消不关、下次还会问，确认才关", async () => {
  await open(true);
  expect(await requestClose()).toHaveBeenCalledOnce();
  expect(screen.getByRole("dialog")).toBeTruthy();
  expect(tauri.destroy).not.toHaveBeenCalled();

  await click("取消");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(tauri.destroy).not.toHaveBeenCalled();

  expect(await requestClose()).toHaveBeenCalledOnce();
  await click("不保存，关闭");
  expect(tauri.destroy).toHaveBeenCalledOnce();
});

it("确认框开着时再关一次，还是一个确认框，确认后只关一次", async () => {
  await open(true);
  await requestClose();
  expect(await requestClose()).toHaveBeenCalledOnce();
  expect(screen.getAllByRole("dialog")).toHaveLength(1);
  await click("不保存，关闭");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(tauri.destroy).toHaveBeenCalledOnce();
});

it("没有未保存的修改时不监听", async () => {
  await open(false);
  expect(tauri.onCloseRequested).not.toHaveBeenCalled();
});

it("保存后取消监听", async () => {
  const { rerender } = await open(true);
  expect(tauri.unlisten).not.toHaveBeenCalled();
  rerender(ui(false));
  expect(tauri.unlisten).toHaveBeenCalledOnce();
  expect(tauri.onCloseRequested).toHaveBeenCalledOnce();
});

it("卸载后取消监听", async () => {
  const { unmount } = await open(true);
  unmount();
  expect(tauri.unlisten).toHaveBeenCalledOnce();
});

it("卸载后才注册完成的监听也会取消", async () => {
  let registered!: (unlisten: () => void) => void;
  tauri.onCloseRequested.mockReturnValue(new Promise((resolve) => { registered = resolve; }));
  const { unmount } = await open(true);
  unmount();
  expect(tauri.unlisten).not.toHaveBeenCalled();
  await act(async () => registered(tauri.unlisten));
  expect(tauri.unlisten).toHaveBeenCalledOnce();
});

it("浏览器里不碰窗口接口", async () => {
  tauri.isTauri.mockReturnValue(false);
  await open(true);
  expect(tauri.getCurrentWindow).not.toHaveBeenCalled();
});
