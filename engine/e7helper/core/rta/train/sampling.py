"""训练时的随机替换和评估时的样本选择。"""

from __future__ import annotations

import numpy as np

from .. import encode
from ..dataset import Dataset


def evaluation_rows(ds: Dataset, cfg: dict) -> dict[str, np.ndarray]:
    """按训练设置还原留出集。评估里的训练行只用来算基线和先动概率，排除按英雄补采的行。"""
    if cfg.get("full") or cfg["test_days"] <= 0:
        raise ValueError("全量重训没有留出验证集和测试集，不能评估训练过的对局，请改用切分训练的 run")
    parts = ds.split(cfg["test_days"], cfg["val_days"])
    train = parts["train"]
    parts["train"] = train[ds.extra[train] == 0]
    return parts


def unk_mask(heroes, draws, rate: float):
    """按选人位抽样，后禁位沿用对应选人位的结果。支持设备上的 torch 张量和 NumPy 数组。"""
    swap = (draws < rate) & (heroes >= encode.FIRST_HERO)
    picks = slice(encode.PICK_POS, encode.PICK_POS + encode.N_PICKS)
    for ban in encode.BAN_POS.values():
        hit = heroes[:, picks] == heroes[:, ban, None]
        swap[:, ban] = (hit & swap[:, picks]).any(1)
    return swap
