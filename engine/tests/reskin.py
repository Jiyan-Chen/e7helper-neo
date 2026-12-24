"""旧字体截图「换字」：把 fixtures 里旧字体的文字换成现在模板里的新字体（B12d）。

游戏 2026-12-10 更新换了中文字体。之前采的截图覆盖了很多难以重现的状态（战斗中、结算、断线……），没法全部重采。
这些截图照旧用来测页面逻辑：`load_fixture` 读进来时，在旧模板命中的位置贴上新模板（按原处的明暗、色调做线性调整，
遮罩下的文字仍然是暗的）。所以**它们测不出模板在真机上认不认得出**，那由 `test_new_font.py` 用没改过的新截图来保证。

- `fixtures/old_font/<module_id>/cn/`：换字体前的旧模板，只用来定位旧文字
- `fixtures/old_font/patches.json`：截图名 -> [[模板引用, x, y], ...]，旧模板在旧截图上的命中位置

再重采模板时：先把旧模板拷进 old_font/，再在 engine/ 下运行 `python tests/reskin.py` 重新生成 patches.json。
"""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path

import cv2
import numpy as np

from e7helper.core.geometry import Rect
from e7helper.core.imageio import read_image
from e7helper.core.paths import module_assets_dir
from e7helper.core.vision.matcher import find_all
from e7helper.core.vision.template_store import Template, TemplateStore

FIXTURES = Path(__file__).parent / "fixtures"
OLD = FIXTURES / "old_font"
PATCHES = OLD / "patches.json"
NEW_FONT = ("nf_", "daily_mail_sort_")  # 换字体之后截的真机图，一律不改


@cache
def _patches() -> dict[str, list[list]]:
    return json.loads(PATCHES.read_text(encoding="utf-8"))


@cache
def _pair(ref: str) -> tuple[Template, Template]:
    """（旧模板，现在的模板）。"""
    module, name = ref.split(":")
    return TemplateStore(OLD / module / "cn").get(name), TemplateStore(module_assets_dir(module) / "cn").get(name)


def _target(old: Template, new: Template, x: int, y: int) -> Rect:
    """旧模板命中在 (x, y) 时，新模板应该贴的位置（两次采集的框不同时按差值平移）。"""
    b0, b1 = old.meta.box, new.meta.box
    return Rect(x + b1.x - b0.x, y + b1.y - b0.y, new.size[0], new.size[1])


def _toned(old: Template, new: Template, patch: np.ndarray) -> np.ndarray:
    """按「旧模板 → 截图原处」的线性关系（逐通道）调整新模板的明暗。"""
    out = np.empty(new.image.shape, np.float32)
    for c in range(3):
        gain, offset = np.polyfit(old.image[..., c].ravel().astype(np.float32), patch[..., c].ravel(), 1)
        out[..., c] = new.image[..., c] * gain + offset
    return np.clip(np.rint(out), 0, 255).astype(np.uint8)


def reskin(name: str, img: np.ndarray) -> np.ndarray:
    """把截图 name（1600x900 原图）里的旧字体文字换成新字体，返回新图；没有要换的原样返回。"""
    hits = _patches().get(name)
    if not hits:
        return img
    out = img.copy()
    for ref, x, y in hits:
        old, new = _pair(ref)
        toned = _toned(old, new, Rect(x, y, *old.size).crop(img))
        r = _target(old, new, x, y)
        out[r.y : r.bottom, r.x : r.right] = toned
    return out


def _overlap(a: Rect, b: Rect) -> bool:
    w = min(a.right, b.right) - max(a.x, b.x)
    h = min(a.bottom, b.bottom) - max(a.y, b.y)
    return w > 0 and h > 0 and w * h > 0.3 * min(a.area, b.area)


def _not_renewed(refs: list[str]) -> list[Template]:
    """还是旧字体（没重采到）或者没有文字的模板：它们命中得更准的地方不换。"""
    out = []
    for module in ("common", "daily", "repeat_battle", "secret_shop"):
        store = TemplateStore(module_assets_dir(module) / "cn")
        out += [store.get(n) for n in store.names() if f"{module}:{n}" not in refs]
    return out


def _scan(path: Path, refs: list[str], keep: list[Template]) -> list[list]:
    img = read_image(path)
    blocked = [m for t in keep for m in find_all(img, t, max_count=10)]
    found = []
    for ref in refs:
        old, new = _pair(ref)
        # 不看 max_diff：被遮罩压暗的文字也要换
        plain = Template(old.name, old.image, old.meta.model_copy(update={"max_diff": None}))
        for m in find_all(img, plain, max_count=10):
            r = _target(old, new, m.rect.x, m.rect.y)
            # 没重采的模板更像这里的文字：留着不换，等它重采
            if r == r.clip() and not any(b.score > m.score and _overlap(r, b.rect) for b in blocked):
                found.append((ref, m.rect.x, m.rect.y, r))
    # 大的优先；同一处文字只换一次（例如「准备战斗」里的「战斗」）。位置、大小都一样的两个模板例外（内容相同）
    found.sort(key=lambda f: (-f[3].area, f[0]))
    kept: list[tuple] = []
    for f in found:
        if all(not _overlap(f[3], k[3]) for k in kept):
            kept.append(f)
    return [[ref, x, y] for ref, x, y, _ in sorted(kept)]


def main() -> None:
    refs = sorted(f"{p.relative_to(OLD).parts[0]}:{'/'.join(p.relative_to(OLD).with_suffix('').parts[2:])}"
                  for p in OLD.rglob("*.png"))
    shots = sorted(p for p in FIXTURES.glob("*.png") if not p.stem.startswith(NEW_FONT))
    keep = _not_renewed(refs)
    with ThreadPoolExecutor(6) as ex:
        rows = dict(zip((p.stem for p in shots), ex.map(lambda p: _scan(p, refs, keep), shots), strict=True))
    lines = [f"  {json.dumps(k)}: {json.dumps(v)}" for k, v in rows.items() if v]
    PATCHES.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8", newline="\n")
    print(f"{len(refs)} 个模板，{len(lines)} 张截图")


if __name__ == "__main__":
    main()
