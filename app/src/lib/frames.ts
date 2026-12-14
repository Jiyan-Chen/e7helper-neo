import { useEffect, useState } from "react";
import { api } from "./api";
import { useEngine } from "./store";

/**
 * /ws/frames 帧频道（二进制 JPEG）。返回最新一帧的 object URL；设备没连上时为 null。
 * 有任务时转发任务的截图，空闲时引擎自己截图（只读）。
 * 设备断开时调用方把 enabled 置为 false（LivePanel 跟着 status.device.connected），这里清掉最后一帧。
 */
export function useFrames(enabled: boolean, fps = 2, scale = 0.5): string | null {
  const [url, setUrl] = useState<string | null>(null);
  // 引擎换了端口和 token（store.ts 的 recoverEngine）时立刻用新连接重开
  const connection = useEngine((s) => s.connection);
  useEffect(() => {
    if (!enabled) {
      setUrl(null);
      return;
    }
    let ws: WebSocket | null = null;
    let current: string | null = null;
    let stopped = false;
    let retry: ReturnType<typeof setTimeout> | null = null;
    const clear = () => {
      if (current) URL.revokeObjectURL(current);
      current = null;
      setUrl(null);
    };
    const open = () => {
      ws = new WebSocket(api().wsUrl("/ws/frames", { fps, scale, quality: 70 }));
      ws.binaryType = "blob";
      ws.onmessage = (ev) => {
        // 文本 = 这一轮没截到图（设备没连上或截图失败）：不留着上一帧，免得看起来像还在更新
        if (typeof ev.data === "string") {
          clear();
          return;
        }
        const next = URL.createObjectURL(ev.data as Blob);
        if (current) URL.revokeObjectURL(current);
        current = next;
        setUrl(next);
      };
      ws.onclose = () => {
        if (stopped) return;
        clear();
        retry = setTimeout(open, 2000);
      };
    };
    open();
    return () => {
      stopped = true;
      if (retry) clearTimeout(retry);
      ws?.close();
      if (current) URL.revokeObjectURL(current);
    };
  }, [enabled, fps, scale, connection]);
  return url;
}
