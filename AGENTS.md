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

## 评审口径

e7helper 是本机单用户的桌面应用：引擎接口只由自带的 GUI 带 token 调用；用户数据目录里的文件由程序自己写；`tools/`、训练、采集、`rta sim` 等只有开发者用。

- 只报**玩家正常使用会碰到**的问题。每条要写出触发路径：GUI 里的哪个操作，或哪种常见的网络 / 数据情况 → 哪段代码 → 玩家看到什么。写不出触发路径的不报。
- 不报：直接调接口传非法参数、手改或损坏本地文件、数据源被篡改、开发工具的健壮性、纯理论的并发。确实值得一提的在 `summary` 里一句话带过，最多 3 条，不进 `findings`。
- 严重度按对玩家的影响定：major = 推荐算错、数据丢失或被冲掉、崩溃、明显卡顿；其他都是 minor。
- 不要求为玩家碰不到的路径加校验或防御；建议的修法选最简单的那种，不为了「更稳妥」把简单的代码改复杂。

## 测试

- 引擎（在 `engine/` 下）：`python -m uv run pytest tests/<相关文件>.py -q`。全量很慢（20 分钟以上），除非任务要求，只跑相关的测试文件。
- 真机测试（`-m device`）需要运行中的 MuMu，自动化环境里不要跑。
- 前端（在 `app/` 下）：`pnpm test`、`pnpm typecheck`。
- 装依赖要走镜像：`UV_DEFAULT_INDEX=https://repo.huaweicloud.com/repository/pypi/simple`。
