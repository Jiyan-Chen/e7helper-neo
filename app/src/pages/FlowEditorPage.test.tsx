import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { ConfirmHost } from "@/components/ui/Confirm";
import { Api, setApi } from "@/lib/api";
import { type Flow, newFlow } from "@/lib/flow";
import { qk } from "@/lib/query";
import { FlowEditorPage } from "./FlowEditorPage";

type Handler = (event: { preventDefault: () => void }) => void;

// 模拟窗口：handlers 是当前生效的关闭监听。
const win = vi.hoisted(() => ({ handlers: new Set<unknown>(), destroy: vi.fn(async () => {}) }));
vi.mock("@tauri-apps/api/core", () => ({ isTauri: () => true }));
vi.mock("@tauri-apps/api/window", () => ({
  getCurrentWindow: () => ({
    destroy: win.destroy,
    onCloseRequested: async (handler: unknown) => {
      win.handlers.add(handler);
      return () => win.handlers.delete(handler);
    },
  }),
}));

afterEach(() => {
  cleanup();
  win.handlers.clear();
  win.destroy.mockClear();
});

async function openEditor() {
  const flow: Flow = { ...newFlow("日常"), id: "f1" };
  const api = new Api("", null);
  vi.spyOn(api, "request").mockResolvedValue({});
  vi.spyOn(api, "saveFlow").mockImplementation(async (_id, f) => f as Flow);
  setApi(api);
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(qk.flow("f1"), flow);
  client.setQueryData(qk.userTemplates, { mine: [], common: [] });
  const router = createMemoryRouter([{ path: "/flows/:id", element: <FlowEditorPage /> }], { initialEntries: ["/flows/f1"] });
  render(
    <QueryClientProvider client={client}>
      <RouterProvider router={router} />
      <ConfirmHost />
    </QueryClientProvider>,
  );
  await act(async () => {});
}

const nameInput = () => screen.getByLabelText<HTMLInputElement>("流程名", { selector: "input" });
const rename = (value: string) => act(async () => { fireEvent.change(nameInput(), { target: { value } }); });

async function requestClose() {
  const preventDefault = vi.fn();
  await act(async () => { for (const h of win.handlers) (h as Handler)({ preventDefault }); });
  return preventDefault;
}

it("改了流程名再关窗口会先确认，取消后修改还在", async () => {
  await openEditor();
  expect(win.handlers.size).toBe(0);
  await rename("新名字");
  expect(await requestClose()).toHaveBeenCalledOnce();
  expect(screen.getByRole("dialog", { name: "有没保存的修改" })).toBeTruthy();
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "取消" })); });
  expect(win.destroy).not.toHaveBeenCalled();
  expect(nameInput().value).toBe("新名字");
});

it("保存后关窗口不再确认", async () => {
  await openEditor();
  await rename("新名字");
  expect(win.handlers.size).toBe(1);
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "保存" })); });
  expect(screen.getByText("已保存")).toBeTruthy();
  expect(win.handlers.size).toBe(0);
});
