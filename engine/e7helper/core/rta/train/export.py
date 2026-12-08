"""把训练好的 Transformer 导出成随包模型（B14b）：model.onnx + meta.json + parity.json。

- ONNX：`torch.onnx.export(dynamo=True, opset 18)`，批次维动态；输入 heroes [B, 17] / ctx [B, 3]（int64），
  输出 win_logit [B, 17]（B14g 起 [B, 17, 3]：先手方先动 / 后手方先动 / 不知道）/ pick_logits [B, 17, V]
  （每个位置都输出，运行时按局面取）。B14g 起模型不看 ctx 里的段位，但输入格式不变。
- B14i1 有后禁头的模型多一个输出 ban_logits [B, 10]（每一手被对方后禁的 logit，按整局第几手），meta 的 format 3、
  `ban_head: true`；因子分解机后禁后单独参数（`arch.post_sep`）不改输入输出。
- parity.json：几十个真实局面（DraftState）+ 编码结果 + torch 算出的期望输出，运行时 `rta model --check` 和测试用它
  核对编码和推理都没走样（有后禁头时选完的局面另存每一手被禁的概率 `ban`）。
- 导出后立刻用 onnxruntime 跑一遍，和 torch 比最大误差。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import time
from pathlib import Path

import numpy as np
import torch

from .. import encode
from ..model import MODEL_FILE, META_FILE, PARITY_FILE, ban_probs, mix, pick_probs, win_heads

ONNX_TOL = 1e-3  # onnxruntime 和 torch 的最大误差（logit / 概率）超过它就不导出；随包模型实测 ≤ 1.2e-5


class _Export(torch.nn.Module):
    def __init__(self, model: torch.nn.Module):
        super().__init__()
        self.model = model

    def forward(self, heroes: torch.Tensor, ctx: torch.Tensor):
        return self.model(heroes, ctx)


def export_onnx(model: torch.nn.Module, path: Path, opset: int = 18) -> None:
    model = model.cpu().eval()
    heroes = torch.full((4, encode.SEQ_LEN), encode.FIRST_HERO, dtype=torch.long)
    ctx = torch.zeros((4, 3), dtype=torch.long)
    batch = torch.export.Dim("batch", min=1, max=1 << 16)
    path.parent.mkdir(parents=True, exist_ok=True)
    names = ["win_logit", "pick_logits"] + (["ban_logits"] if getattr(model, "has_ban", False) else [])
    torch.onnx.export(_Export(model).eval(), (heroes, ctx), str(path), input_names=["heroes", "ctx"],
                      output_names=names, dynamic_shapes={"heroes": {0: batch}, "ctx": {0: batch}},
                      opset_version=opset, dynamo=True, external_data=False)


@torch.no_grad()
def torch_outputs(model: torch.nn.Module, heroes: np.ndarray, ctx: np.ndarray) -> tuple[np.ndarray, ...]:
    """→ (win, pick) 或有后禁头时 (win, pick, ban)，都是 numpy。"""
    model = model.cpu().eval()
    return tuple(t.numpy() for t in model(torch.as_tensor(heroes), torch.as_tensor(ctx)))


def make_parity(model: torch.nn.Module, vocab: encode.Vocab, calibration,
                states: list[encode.DraftState]) -> dict:
    """parity 样例：每个局面的输入、期望胜率（先手方，不知道谁先动时的）、期望下一手前 8 名；
    B14g 三头模型另存三种情况的胜率 heads。"""
    x = encode.encode_states(states, vocab)
    outs = torch_outputs(model, x["heroes"], x["ctx"])
    win, pick = outs[0], outs[1]
    bans = ban_probs(outs[2], x["state"]) if len(outs) > 2 else None
    heads = win_heads(win, x["state"], calibration)
    p_win = mix(heads, None)
    probs = pick_probs(pick, x["heroes"], x["state"], vocab.size)
    cases = []
    for i, st in enumerate(states):
        case = {"state": st.to_dict(), "heroes": x["heroes"][i].tolist(), "ctx": x["ctx"][i].tolist(),
                "win": float(p_win[i])}
        if win.ndim == 3:
            case["heads"] = [float(v) for v in heads[i]]
        if st.state < encode.N_PICKS:
            top = np.argsort(-probs[i])[:8]
            case["top"] = [[vocab.code(int(j)), float(probs[i, j])] for j in top]
        elif bans is not None:
            case["ban"] = [float(v) for v in bans[i]]
        cases.append(case)
    return {"tolerance": 1e-5, "cases": cases}


def onnx_vs_torch(model: torch.nn.Module, path: Path, heroes: np.ndarray, ctx: np.ndarray) -> dict:
    """onnxruntime 和 torch 在同一批输入上的最大误差（logit 和概率）。"""
    import onnxruntime as ort

    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    out_t = torch_outputs(model, heroes, ctx)
    out_o = sess.run(None, {"heroes": heroes, "ctx": ctx})
    if len(out_t) != len(out_o):
        raise RuntimeError(f"ONNX 输出 {len(out_o)} 个，torch {len(out_t)} 个")
    win_t, pick_t, win_o, pick_o = out_t[0], out_t[1], out_o[0], out_o[1]
    sig = lambda z: 1 / (1 + np.exp(-z))  # noqa: E731
    res = {"n": int(len(heroes)), "win_logit": float(np.abs(win_t - win_o).max()),
           "pick_logit": float(np.abs(pick_t - pick_o).max()), "win_prob": float(np.abs(sig(win_t) - sig(win_o)).max())}
    if len(out_t) > 2:
        res["ban_logit"] = float(np.abs(out_t[2] - out_o[2]).max())
    return res


def write_bundle(model: torch.nn.Module, vocab: encode.Vocab, ckpt: dict, out: Path, *, states: list[encode.DraftState],
                 check_inputs: tuple[np.ndarray, np.ndarray], info: dict, allow_identity_calibration: bool = False) -> dict:
    """导出到 out/（随包是 engine/assets/data/rta/）：model.onnx、meta.json、parity.json；返回一致性检查结果。
    先全部写到 out 同级的临时目录，校准齐全、onnxruntime 和 torch 的误差有限且 < ONNX_TOL，才逐个换进 out；
    失败时 out 里的文件原样不动（out 里的 priors / speed / second/ 本来就不碰）。"""
    cfg = ckpt["config"]
    first = bool(cfg.get("first", False))
    ban = bool(getattr(model, "has_ban", False))
    calibration = ckpt.get("calibration")
    if not isinstance(calibration, dict):  # None 或只有温度标量（效果等于恒等校准）都算缺校准
        if not allow_identity_calibration:
            raise ValueError("checkpoint 里没有校准参数（只有温度标量也不行；全量重训要在 `rta train --full` 时带 "
                             "--calibration-from <切分训练的 run>），拒绝导出恒等校准")
        ident = {"scale": [1.0] * encode.N_STATES, "bias": [0.0] * encode.N_STATES}
        calibration = {h: ident for h in encode.FIRST_HEADS} if first else ident
    tmp = out.parent / f".{out.name}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    try:
        onnx_path = tmp / MODEL_FILE
        export_onnx(model, onnx_path)
        parity = make_parity(model, vocab, calibration, states)
        (tmp / PARITY_FILE).write_text(json.dumps(parity, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        check = onnx_vs_torch(model, onnx_path, *check_inputs)
        bad = {k: v for k, v in check.items() if k != "n" and not (math.isfinite(v) and v < ONNX_TOL)}
        if bad:
            raise RuntimeError(f"onnxruntime 和 torch 的误差超限（要求有限且 < {ONNX_TOL:g}）：{bad}；没有导出，{out} 保持原样")
        meta = {
            "format": 3 if ban else 2 if first else 1, "kind": cfg["model"], "built": time.strftime("%Y-%m-%d %H:%M:%S"),
            "torch": torch.__version__, "grades": bool(cfg.get("grades", True)),
            **({"first_heads": list(encode.FIRST_HEADS)} if first else {}),
            **({"ban_head": True} if ban else {}),
            "opset": 18, "calibration": calibration, "vocab": vocab.to_dict(), "params": ckpt.get("params"),
            "arch": {k: cfg[k] for k in ("d", "layers", "heads", "dropout", "lam", "k")}
            | {k: cfg.get(k, d) for k, d in (("ban_lam", 0.0), ("ban_wide", 0), ("ban_detach", False), ("post_sep", False),
                                                   ("post_residual", False))},
            "epoch": ckpt.get("epoch"),
            "sha256": hashlib.sha256(onnx_path.read_bytes()).hexdigest(), "onnx_vs_torch": check, **info,
        }
        (tmp / META_FILE).write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        out.mkdir(parents=True, exist_ok=True)
        for name in (MODEL_FILE, PARITY_FILE, META_FILE):
            os.replace(tmp / name, out / name)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return check
