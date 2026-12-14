import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import type { ComponentProps } from "react";
import { afterEach, expect, it, vi } from "vitest";
import type { Select } from "@/components/ui/Select";
import { Toaster } from "@/components/ui/Toast";
import { Api, ApiError, setApi } from "@/lib/api";
import { qk } from "@/lib/query";
import { ScheduleEditor } from "./SchedulesPage";

// 只测弹窗的状态和提交，用原生下拉框代替浮层。
vi.mock("@/components/ui/Select", () => ({
  Select: ({ label, value, onChange, options }: ComponentProps<typeof Select>) => (
    <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
      {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
    </select>
  ),
}));

afterEach(cleanup);

function openEditor() {
  const api = new Api("", null);
  vi.spyOn(api, "request").mockResolvedValue({});
  setApi(api);
  const client = new QueryClient();
  const moduleOptions = [{ value: "daily", label: "日常收取" }, { value: "flow", label: "自定义流程" }];
  for (const { value: id } of moduleOptions) {
    client.setQueryData(qk.module(id), { id, supports_next_due: id === "daily", config_schema: {}, config: {} });
  }
  render(
    <QueryClientProvider client={client}>
      <ScheduleEditor schedule={null} moduleOptions={moduleOptions} onClose={vi.fn()} onSaved={vi.fn()} />
      <Toaster />
    </QueryClientProvider>,
  );
  return { add: screen.getByRole<HTMLButtonElement>("button", { name: "添加" }), create: vi.spyOn(api, "createSchedule") };
}

const change = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });

it("换到不支持按游戏时间的功能时，显示并提交默认间隔", async () => {
  const { add, create } = openEditor();
  change("触发方式", "module");
  expect(screen.getByText("由功能自己决定什么时候运行。")).toBeTruthy();
  change("功能", "flow");
  expect(screen.getByLabelText<HTMLInputElement>("间隔分钟").value).toBe("30");
  await act(async () => { fireEvent.click(add); });
  expect(create).toHaveBeenCalledWith(expect.objectContaining({ module: "flow", trigger: { type: "interval", minutes: 30 } }));
});

it("间隔允许 1 到 10080 分钟，含小数，非法时提示并阻止添加", async () => {
  const { add, create } = openEditor();
  for (const value of ["", "0.5", "10081", "abc"]) {
    change("间隔分钟", value);
    expect(add.disabled).toBe(true);
    expect(screen.getByRole("alert")).toBeTruthy();
    fireEvent.click(add);
  }
  expect(create).not.toHaveBeenCalled();
  for (const value of ["1", "10080", "1.5"]) {
    change("间隔分钟", value);
    expect(add.disabled).toBe(false);
  }
  await act(async () => { fireEvent.click(add); });
  expect(create).toHaveBeenCalledWith(expect.objectContaining({ trigger: { type: "interval", minutes: 1.5 } }));
});

it("每天时间必须是有效的 HH:MM，换功能时保留支持的触发方式", () => {
  const { add } = openEditor();
  change("触发方式", "daily");
  for (const value of ["", "12:34:56"]) {
    change("每天的时间", value);
    expect(add.disabled).toBe(true);
    expect(screen.getByRole("alert")).toBeTruthy();
  }
  change("每天的时间", "23:59");
  change("功能", "flow");
  expect(screen.getByLabelText<HTMLInputElement>("每天的时间").value).toBe("23:59");
  expect(add.disabled).toBe(false);
});

it("422 在计划弹窗内提示引擎返回的具体原因", async () => {
  const { add, create } = openEditor();
  create.mockRejectedValue(new ApiError(422, "http_422", "请求失败（422）", [
    { loc: ["body", "config"], msg: "请选择要运行的流程" },
  ]));
  fireEvent.click(add);
  const dialog = within(screen.getByRole("dialog"));
  expect((await dialog.findByRole("alert")).textContent).toBe("请选择要运行的流程");
});

it("修改表单或重新提交时清除弹窗内的上次错误", async () => {
  const { add, create } = openEditor();
  const dialog = within(screen.getByRole("dialog"));
  create.mockRejectedValue(new Error("连不上引擎"));
  fireEvent.click(add);
  expect((await dialog.findByRole("alert")).textContent).toBe("连不上引擎");
  change("名字", "新计划");
  expect(dialog.queryByRole("alert")).toBeNull();

  fireEvent.click(add);
  await dialog.findByRole("alert");
  fireEvent.click(add);
  expect(add.disabled).toBe(true);
  expect(dialog.queryByRole("alert")).toBeNull();
  expect((await dialog.findByRole("alert")).textContent).toBe("连不上引擎");
});
