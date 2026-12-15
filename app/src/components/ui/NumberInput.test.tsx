import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { Num } from "@/components/flow/StepPanel";
import { ConfigForm } from "@/components/module/ConfigForm";
import { fieldsOf } from "@/lib/schema";
import { moduleUI } from "@/modules/registry";

afterEach(cleanup);

it("流程次数越界时，失焦恢复到刚刚提交的合法值", () => {
  function Repeat() {
    const [count, setCount] = useState(10);
    return <Num int min={1} max={999} value={count} onChange={setCount} suffix="次" />;
  }
  render(<Repeat />);
  const input = screen.getByLabelText<HTMLInputElement>("次");
  fireEvent.change(input, { target: { value: "100" } });
  fireEvent.change(input, { target: { value: "1000" } });
  expect(input.getAttribute("aria-invalid")).toBe("true");
  fireEvent.blur(input);
  expect(input.value).toBe("100");
  expect(input.getAttribute("aria-invalid")).toBe("false");
});

it("模块和计划共用的整数框失焦时恢复原值并清除本地错误", () => {
  const fields = fieldsOf({ properties: { count: { type: "integer", title: "场数", minimum: 1 } } });
  const update = vi.fn();
  render(<ConfigForm fields={fields} config={{ count: 5 }} errors={{}} update={update} ui={moduleUI("test")} />);
  const input = screen.getByLabelText<HTMLInputElement>("场数");
  fireEvent.change(input, { target: { value: "2.5" } });
  expect(screen.getByText("请输入整数")).toBeTruthy();
  fireEvent.blur(input);
  expect(update).not.toHaveBeenCalled();
  expect(input.value).toBe("5");
  expect(screen.queryByText("请输入整数")).toBeNull();
});
