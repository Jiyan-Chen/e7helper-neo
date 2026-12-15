import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { Api, setApi } from "@/lib/api";
import { newDraft } from "@/lib/draft";
import { useDraft } from "@/lib/draftStore";
import { qk } from "@/lib/query";
import { DraftPage } from "./DraftPage";

afterEach(() => {
  cleanup();
  useDraft.setState(useDraft.getInitialState());
});

it("我方预禁填满后隐藏我方推荐名次，保留英雄池标记", async () => {
  const api = new Api("", null);
  setApi(api);
  vi.spyOn(api, "rtaPreban").mockResolvedValue({
    phase: "preban", side: "F", recommend: [], theirs: {}, stats: { ms: 1, truncated: false },
    heroes: [{ code: "c", score: 1, win: 0.5, partner: "a" }],
  });
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  const codes = ["a", "b", "c"];
  client.setQueryData(qk.heroes, {
    heroes: codes.map((code) => ({ code, name: code, element: "fire" })),
    labels: { element: { fire: "火" }, role: {} },
  });
  client.setQueryData(qk.rtaModel, { codes });
  client.setQueryData(qk.rtaPriors, { heroes: {} });
  client.setQueryData(qk.rtaPool, { heroes: [{ code: "c" }] });
  useDraft.setState({ draft: { ...newDraft(), phase: "preban" } });
  render(<QueryClientProvider client={client}><MemoryRouter><DraftPage /></MemoryRouter></QueryClientProvider>);
  const cell = within(screen.getByTitle("c（英雄池）"));
  expect(await cell.findByText("1")).toBeTruthy();
  fireEvent.click(screen.getByTitle("a"));
  expect(await cell.findByText("1")).toBeTruthy();
  fireEvent.click(screen.getByTitle("b"));
  expect(screen.getByText("点英雄填对方预禁")).toBeTruthy();
  expect(cell.queryByText("1")).toBeNull();
  expect(cell.getByLabelText("英雄池")).toBeTruthy();
});
