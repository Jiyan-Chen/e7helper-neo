# AGENTS.md

给编码代理（Codex 等）看的项目约定，只写改代码、评审代码时需要的规则。
会话流程、任务块进度和交接记录在 `CLAUDE.md` 和 `docs/` 里，执行具体任务时不需要读。

## 项目

第七史诗国服（简中）、仅 MuMu 模拟器的助手平台。

- `engine/`：Python 引擎（uv 管理，Python 3.13）
- `app/`：Tauri 2 + React + TypeScript 桌面端

## 代码约定

- 代码注释和文档用简体中文，标识符用英文。
- 基准坐标系 1600×900（`e7helper/core/geometry.py`）：模板、坐标、区域一律按基准记录，运行时由 `Scaler` 换算。
- 截图统一为 BGR uint8 `(H, W, 3)`。读写图片用 `core.imageio.read_image` / `write_image`，因为 `cv2.imread` / `imwrite` 不支持中文路径。
- 上层只依赖 `e7helper.device.Device`。进程入口先调用 `core.stdio.isolate_native_stdout()`；Rich Console 用 `core.log.make_console()` 创建。
- 功能写成模块：`TaskModule`（会点击游戏，同一时间只能跑一个）或 `AssistantModule`（只读帧，可以并行），放在 `engine/e7helper/modules/<id>/`，会被自动发现。模块资源放在 `engine/assets/<module_id>/cn/`。
- 不要自行 git commit / push。

## 测试

- 引擎（在 `engine/` 下）：`python -m uv run pytest tests/<相关文件>.py -q`。全量很慢（20 分钟以上），除非任务要求，只跑相关的测试文件。
- 真机测试（`-m device`）需要运行中的 MuMu，自动化环境里不要跑。
- 前端（在 `app/` 下）：`pnpm test`、`pnpm typecheck`。
- 装依赖要走镜像：`UV_DEFAULT_INDEX=https://repo.huaweicloud.com/repository/pypi/simple`。
