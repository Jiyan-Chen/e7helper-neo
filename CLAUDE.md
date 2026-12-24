# e7helper-neo

第七史诗**国服（简中）**、**仅 MuMu 模拟器**的助手平台：先做日常自动化，后续接入 RTA BP 助手等模块。

## 新会话先读
1. `docs/HANDOFF.md`：当前进度、下一块任务、注意事项
2. `docs/ROADMAP.md`：任务块清单与状态
3. `docs/architecture.md`：模块契约与扩展方式
4. `docs/workflow.md`：多 agent 协作和评审问题裁决的细则（要改代码、要评审时读）

## 工作流（必须遵守）
- **每个会话只做一个任务块（Bxx）**，开始时在 ROADMAP 里把它标成「进行中」。
- **代码改动用多 agent 协作完成**（`multi-model-dev` skill，本项目的细则见 `docs/workflow.md`）：主控写计划和任务卡，**用户批准后**派实现者在各自的 worktree 里改；主控亲自预检，再由 GPT Astra 评审。只改文档、文案、注释时主控直接改，不走这套。
- **Astra 提出的问题先裁决再修**：由 Claude Opus 5.6 逐条核实，决定「修 / 不修 / 待用户定」并写下理由，裁决写完之后才能动手修。不管评审标的严重度是什么，都不能跳过裁决直接修，也不能不记录就略过。
- 完成后：
  1. 在 `docs/reviews/Bxx.md` 写审核记录，包括变更清单、验证命令、实测输出、已知问题、**评审问题裁决表**（每一条问题、决定和理由，不修的也要列）。
  2. ROADMAP 状态改为「待审核」。
  3. 交给用户审核后**停下等待**，不要自行开始下一块。交审时在对话里说明裁决结果：共几条、修了几条、不修的主要理由、哪些等用户定。
- 用户可以改判任何一条裁决；改成「修」的，在本块审核通过之前修完。
- 用户审核通过后：
  1. ROADMAP 改为「已通过」，在审核记录里补上用户意见（包括对裁决的改判）。
  2. 更新 `docs/HANDOFF.md`。
  3. 提交，推一个功能分支、开 PR（用户意见 2026-12-08：每个模块审核完后提 PR；这一步不用再问）。PR 由用户在 GitHub 上合并，之后把 `origin/main` 合进本地 main、删掉本地分支。
  4. 给出下一会话的启动提示词。由用户开新会话继续。
- 除了上面审核通过后的提交和 PR，不要自行 git commit / push，除非用户要求。例外：多 agent 流程里，任务分支上的提交、把任务分支合进本会话的功能分支，这两种本地提交不用问；审核通过之前不碰本地 main，不 push。

## 关键约定
- 基准坐标系 **1600×900**（`e7helper/core/geometry.py`）。模板、坐标、区域一律按基准记录，运行时由 `Scaler` 换算。
- 截图统一为 BGR uint8 `(H, W, 3)`。读写图片用 `core.imageio.read_image` / `write_image`，因为 `cv2.imread` / `imwrite` 不支持中文路径。
- 设备层：IPC（`external_renderer_ipc.dll`）为主，MuMu 自带的 `adb.exe` 为后备。上层只依赖 `e7helper.device.Device`。
- 进程入口必须先调用 `core.stdio.isolate_native_stdout()`，因为 DLL 会往原生 stdout/stderr 写调试信息。Rich Console 一律用 `core.log.make_console()` 创建。
- 依赖安装：本机直连 PyPI 只有约 3KB/s，所以要设置 `UV_DEFAULT_INDEX=https://repo.huaweicloud.com/repository/pypi/simple`。`uv.lock` 目前锁定的也是这个镜像。
- 功能一律写成模块：`TaskModule`（会点击游戏，同一时间只能跑一个）或 `AssistantModule`（只读帧，可以并行）。放在 `engine/e7helper/modules/<id>/`，会被自动发现。
- 模块资源放在 `engine/assets/<module_id>/cn/`，用户数据放在 `%LOCALAPPDATA%\e7helper\modules\<id>\`。
- 游戏包名：`com.zlongame.cn.epicseven`。
- 代码注释和文档用简体中文，标识符用英文。

## 常用命令（在 `engine/` 下）
uv 是用 `pip install --user` 装的，不在 PATH 上，所以统一用 `python -m uv` 调用。
```
python -m uv sync
python -m uv run pytest                        # 单元测试
E7_DEVICE_TESTS=1 python -m uv run pytest -m device   # 真机测试（需 MuMu 运行）
python -m uv run e7helper doctor | bench | screenshot | tap X Y | modules | run <id> | heroes [词]
python -m uv run e7helper serve [--no-connect]       # API 服务（B08），端口和 token 见 %LOCALAPPDATA%\e7helper\api.json
python -m uv run e7helper rta probe | crawl | report # RTA 对局采集（B14a，开发用），库在 F:\e7helper-data\rta\crawl.sqlite（E7_RTA_DB 可改）
python -m uv run e7helper rta dataset | model --check | predict | sim   # RTA 模型（B14b）：建快照（B14h 起只用国际服，`--exclude` 去掉还没养成的新英雄）、随包模型核对、试算、终端模拟 BP
python -m uv run e7helper rta advise --side F ... | preban | priors | audit   # RTA 选秀推荐（B14c）：推荐、预禁、生成 priors.json、验收统计
python -m uv run e7helper rta first --mine ... --theirs ... | herostats | speed | crawl --backfill   # 先动概率（B14d1）：试算、官方能力值快照、生成 speed.json（B14h 起默认国际服）、国服补开局行动条（采集前先问用户）
python -m uv run --group train e7helper rta train | eval | export | watch   # 训练（要 torch；GPU 用 .venv-rocm，见 tools/setup_rocm_venv.ps1）
```
- 装了 `--group train` 后，再跑不带它的 `uv sync` 会把 torch 删掉。

## GUI（在 `app/` 下，B09）
```
pnpm install
pnpm tauri dev      # 桌面应用；没有在运行的引擎时会自己拉起（不想碰真机：E7_ENGINE_ARGS="--no-connect --paused"）
pnpm test           # vitest
pnpm typecheck
```
- 正式版面向玩家：演练开关、模板采集、示例模块等开发者功能只在开发版显示（`src/lib/env.ts`）。

## 打包（B10，详见 architecture.md「打包发布」）
```
cd engine && python -m uv run --group build python packaging/build.py   # 冻结引擎 + 冒烟测试（加 --no-rta = 不带 RTA 的正式版）
cd app && pnpm bundle                                                    # NSIS 安装包（带上冻结引擎）
```
- 发布分两种（0.3.0 起）：正式版不带 RTA（`--no-rta`），测试版带 RTA（GitHub 上标预发布）；两种都是面向玩家的打包版，GUI 按引擎 `/api/status` 的 `features.rta` 显示 RTA 页面。仓库在 GitHub `Jiyan-Chen/e7helper-neo`（公开）。推送方式：main 和版本标签可以直接推；其他改动也可以走 PR，推一个功能分支、开 PR，在 GitHub 上合并后把 `origin/main` 合进本地 main、删掉本地分支（远程分支合并后会自动删除）。推送和开 PR 都要先经用户同意（例外：任务块审核通过后的 PR，见「工作流」）。
- 用 `python -m uv pip install` 装包时一定要加 `--python .venv/Scripts/python.exe`：经 `python -m uv` 调用时默认装进全局 Python。

## 本机环境（开发者）
- MuMu 6.8.7（B07 时 `doctor` 显示），安装在 `E:\MuMuPlayer-12.0`（新版 `nx_main` 结构），实例 0：Android 15，1600×900，adb `127.0.0.1:16384`。
- Python 3.13 x64；Node 24.19，pnpm 12.14（`npm i -g pnpm`），Rust 1.97.1（MSVC，cargo 用 rsproxy），WebView2 155。
