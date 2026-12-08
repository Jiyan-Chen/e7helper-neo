"""B14i2：`tools/rta_ban_mix.py`（对方会禁谁的常数）在合成快照 + 带后禁头的假模型上能算出来。"""

import importlib.util
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from rta_fakes import FakeModel, synthetic_dataset

TOOL = Path(__file__).resolve().parents[1] / "tools" / "rta_ban_mix.py"


@pytest.fixture
def tool():
    spec = importlib.util.spec_from_file_location("rta_ban_mix", TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_measure(tool, monkeypatch):
    ds = synthetic_dataset(n=600, heroes=30)
    codes = [f"c{i}" for i in range(30)]
    fake = FakeModel({c: 0.1 for c in codes}, {c: 0.0 for c in codes}, ban={c: 0.05 * i for i, c in enumerate(codes)})
    monkeypatch.setattr(tool, "load", lambda folder: fake)
    res = tool.measure(ds, Path("unused"), test_days=7)
    assert res["samples"] > 0 and res["causal_max_diff"] == 0  # 假模型的后禁头只看选秀的 10 手
    assert len(res["grid"]) == len(tool.TEMPS) * len(tool.MIXES) * len(tool.FLOORS)
    assert res["best"]["ll"] == min(g["ll"] for g in res["grid"]) <= res["current"]["ll"]
    assert set(res["subsets"]["best"]) == set(res["rates_only"])
    assert 0 <= res["calibration"]["current"]["ece"] <= 1


def test_needs_ban_head(tool, monkeypatch):
    fake = FakeModel({"c0": 0.1}, {"c0": 0.0})
    monkeypatch.setattr(tool, "load", lambda folder: fake)
    with pytest.raises(SystemExit):
        tool.measure(synthetic_dataset(n=50, heroes=30), Path("unused"))


def test_out_of_vocab_heroes_keep_their_samples(tool, monkeypatch):
    """切分模型词表外的英雄在模型里都是 UNK：同一方可禁的 4 名里有两名词表外、其中一名被禁时，也要算样本、目标列要对
    （按快照的原始编号比，B14i2 评审）。合成快照里被禁的总在可禁的 4 名里，所以样本数 = 场数 × 2。"""
    from e7helper.core.rta import encode

    ds = synthetic_dataset(n=600, heroes=30)
    codes = [f"c{i}" for i in range(20)]  # c20 ~ c29 不在词表里（快照里 c{i} 的编号就是 i）
    fake = FakeModel({c: 0.1 for c in codes}, {c: 0.0 for c in codes}, ban={c: 0.05 * i for i, c in enumerate(codes)})
    monkeypatch.setattr(tool, "load", lambda folder: fake)
    rows = ds.split(7)["test"]
    t = ds.tokens[rows].astype(int)
    both = 0
    for side in ("F", "S"):
        cand = t[:, [encode.PICK_POS + j for j in encode.BANNABLE[side]]]
        both += int((((cand >= 20).sum(axis=1) >= 2) & (t[:, encode.BAN_POS[side]] >= 20)).sum())
    assert both > 0  # 确实有「两名词表外、其中一名被禁」的样本
    s = tool.samples(ds, Path("unused"), 7, None)
    assert s["matches"] == len(rows) and len(s["t"]) == 2 * len(rows)
    k = 0  # 目标列指向的就是实际被禁的那名（样本按「每段先 F 后 S」排）
    for start in range(0, len(rows), tool.CHUNK):
        for side in ("F", "S"):
            r = t[start:start + tool.CHUNK]
            cand = r[:, [encode.PICK_POS + j for j in encode.BANNABLE[side]]]
            got = cand[np.arange(len(r)), s["t"][k:k + len(r)]]
            assert (got == r[:, encode.BAN_POS[side]]).all()
            k += len(r)


def test_empty_subset_writes_valid_json(tool, monkeypatch, tmp_path):
    """测试期没有含冷门英雄的样本时，那个子集给 n = 0、指标 None，--json 写出的是标准 JSON（没有 NaN），终端显示「无样本」。"""
    ds = synthetic_dataset(n=600, heroes=30)
    codes = [f"c{i}" for i in range(30)]
    fake = FakeModel({c: 0.1 for c in codes}, {c: 0.0 for c in codes}, ban={c: 0.05 * i for i, c in enumerate(codes)})
    fake.meta["training_picks"] = {c: 5000 for c in codes}  # 都不冷门
    monkeypatch.setattr(tool, "load", lambda folder: fake)
    monkeypatch.setattr(tool.Dataset, "load", staticmethod(lambda path: ds))
    out = tmp_path / "ban-mix.json"
    monkeypatch.setattr(sys, "argv", ["rta_ban_mix.py", "unused.npz", "unused", "--json", str(out)])
    tool.main()

    def no_nan(x):
        raise ValueError(f"非标准 JSON 常量 {x}")

    res = json.loads(out.read_text(encoding="utf-8"), parse_constant=no_nan)
    assert res["rates_only"]["4 名里有冷门"] == {"n": 0, "ll": None, "top1": None, "p_true": None}
    assert res["subsets"]["best"]["4 名里有冷门"]["n"] == 0 and res["rates_only"]["全部"]["n"] > 0
