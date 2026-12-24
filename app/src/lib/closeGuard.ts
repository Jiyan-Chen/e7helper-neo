// 有未保存的修改时，关窗口（×、Alt+F4、任务栏关闭）先确认。
import { isTauri } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { useEffect } from "react";
import { confirmDialog } from "@/components/ui/Confirm";

/** 只在 dirty 时监听关闭请求，平时关窗口不依赖前端。 */
export function useCloseGuard(dirty: boolean) {
  useEffect(() => {
    if (!dirty || !isTauri()) return;
    const win = getCurrentWindow();
    let unlisten: (() => void) | undefined;
    let alive = true;
    void win.onCloseRequested((event) => {
      event.preventDefault();
      // 确认框开着时又来一次：同时只显示一个确认框，新的顶替旧的，旧的不会再有结果，所以不用另外记「正在问」
      void confirmDialog("有没保存的修改", "关闭窗口会丢掉刚才的修改。", "不保存，关闭", true).then((ok) => {
        if (ok) void win.destroy();
      });
    }).then((u) => (alive ? (unlisten = u) : u()));
    return () => {
      alive = false;
      unlisten?.();
    };
  }, [dirty]);
}
