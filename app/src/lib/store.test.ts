// CR09-01：引擎换了端口和 token 后（崩溃后被重新拉起、开两个窗口关掉先开的那个），WS 连续连不上时要重新取连接信息并换过去。
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { EngineConnection } from "./connection";

const resolveConnection = vi.fn<() => Promise<EngineConnection>>();
vi.mock("./connection", () => ({ resolveConnection: () => resolveConnection() }));

/** 只记录 url、由测试决定什么时候连上 / 断开的假 WebSocket */
class FakeWs {
  static OPEN = 1;
  static all: FakeWs[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onclose: (() => void) | null = null;
  onmessage: ((ev: { data: unknown }) => void) | null = null;
  constructor(public url: string) {
    FakeWs.all.push(this);
  }
  send() {}
  close() {
    this.readyState = 3;
  }
  /** 连不上 / 断开 */
  fail() {
    this.readyState = 3;
    this.onclose?.();
  }
  succeed() {
    this.readyState = 1;
    this.onopen?.();
  }
}

const last = () => FakeWs.all[FakeWs.all.length - 1];
const A: EngineConnection = { url: "http://127.0.0.1:1111", token: "aaa", spawned: true };
const B: EngineConnection = { url: "http://127.0.0.1:2222", token: "bbb", spawned: true };

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetModules();
  FakeWs.all = [];
  resolveConnection.mockReset();
  vi.stubGlobal("WebSocket", FakeWs);
  vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("offline"))));
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("引擎换了以后自动重连（CR09-01）", () => {
  it("连续连不上 → 重新取连接，换成新地址和 token", async () => {
    const { startEngine, useEngine } = await import("./store");
    const { api } = await import("./api");
    await startEngine(A);
    last().succeed();
    resolveConnection.mockResolvedValue(B);

    last().fail(); // 引擎没了
    await vi.advanceTimersByTimeAsync(1000);
    last().fail(); // 重连失败一次
    await vi.advanceTimersByTimeAsync(0);

    expect(resolveConnection).toHaveBeenCalledTimes(1);
    expect(useEngine.getState().connection).toEqual(B);
    expect(api().url).toBe(B.url);
    expect(api().token).toBe(B.token);
    expect(last().url).toBe("ws://127.0.0.1:2222/ws?token=bbb");
  });

  it("恢复同一时间只跑一次；取到的还是原来的引擎就不换", async () => {
    const { startEngine, useEngine } = await import("./store");
    await startEngine(A);
    let finish: (c: EngineConnection) => void = () => {};
    resolveConnection.mockImplementation(() => new Promise((r) => (finish = r)));

    last().fail();
    for (let i = 0; i < 4; i++) {
      await vi.advanceTimersByTimeAsync(5000);
      last().fail();
    }
    expect(resolveConnection).toHaveBeenCalledTimes(1); // 还在拉起：不重复调

    const before = FakeWs.all.length;
    finish(A);
    await vi.advanceTimersByTimeAsync(0);
    expect(useEngine.getState().connection).toEqual(A);
    expect(FakeWs.all.length).toBe(before); // 没有另开连接，WS 继续自己重连

    await vi.advanceTimersByTimeAsync(5000);
    last().fail();
    expect(resolveConnection).toHaveBeenCalledTimes(2); // 上一次结束后，下次失败再试
  });

  it("一次就重连上了：不去取连接", async () => {
    const { startEngine } = await import("./store");
    await startEngine(A);
    last().succeed();
    last().fail();
    await vi.advanceTimersByTimeAsync(1000);
    last().succeed();
    expect(resolveConnection).not.toHaveBeenCalled();
  });
});
