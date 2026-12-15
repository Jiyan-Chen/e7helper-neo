"""评估快照、留出集、基线和随机 UNK 的回归测试。只用合成数据，仅模型层用例需要 torch。"""

import json
import os
from types import SimpleNamespace

import numpy as np
import pytest
import typer

from e7helper import cli
from e7helper.core.rta import dataset, encode, model, search
from e7helper.core.rta.train import sampling
from rta_fakes import synthetic_dataset


@pytest.fixture
def snapshots(tmp_path, monkeypatch):
    monkeypatch.setattr(dataset, "default_dir", lambda: tmp_path)
    old, new = tmp_path / "old.npz", tmp_path / "new.npz"
    synthetic_dataset(n=40).save(old)
    synthetic_dataset(n=60).save(new)
    os.utime(old, (1000, 1000))
    return old, new


def test_eval_uses_each_runs_dataset(snapshots, tmp_path, monkeypatch):
    seen = []
    runs = []
    for path in snapshots:
        run = tmp_path / path.stem
        run.mkdir()
        (run / "best.pt").touch()
        (run / "config.json").write_text(json.dumps({"dataset": str(path)}), encoding="utf-8")
        runs.append(str(run))

    def evaluate_run(run, ds, *args, **kwargs):
        seen.append(len(ds))

    monkeypatch.setattr(cli, "_train_mod", lambda name: SimpleNamespace(evaluate_run=evaluate_run))
    cli.rta_eval(runs, as_json=True)
    assert seen == [40, 60]
    seen.clear()
    cli.rta_eval(runs, dataset=snapshots[1], as_json=True)
    assert seen == [60, 60]


@pytest.mark.parametrize("source", [None, "missing.npz"])
def test_run_requires_dataset_if_unavailable(snapshots, tmp_path, monkeypatch, source):
    errors = []
    monkeypatch.setattr(cli, "_fail", errors.append)
    (tmp_path / "config.json").write_text(json.dumps({"dataset": source} if source else {}), encoding="utf-8")
    with pytest.raises(typer.Exit):
        cli._run_dataset(tmp_path)
    assert "--dataset" in errors[0]


def test_export_uses_checkpoint_dataset(snapshots, tmp_path, monkeypatch):
    old, new = snapshots
    (tmp_path / "best.pt").touch()
    cfg = {"dataset": str(old), "model": "transformer"}
    fit = SimpleNamespace(load_run=lambda run: (None, None, {"config": cfg}))
    monkeypatch.setattr(cli, "_train_mod", lambda name: fit)
    seen = []

    class StopExport(Exception):
        pass

    def load(path):
        seen.append(path)
        raise StopExport

    monkeypatch.setattr(dataset.Dataset, "load", load)
    for path in (None, new):
        with pytest.raises(StopExport):
            cli.rta_export(str(tmp_path), dataset=path, out=tmp_path)
    assert seen == [old, new]


def test_audit_uses_split_model_dataset(snapshots, tmp_path, monkeypatch):
    old, new = snapshots
    monkeypatch.setattr(model, "bundled_dir", lambda: tmp_path)
    second = tmp_path / search.SECOND_DIR
    second.mkdir()
    for folder, path in ((tmp_path, new), (second, old)):
        (folder / model.META_FILE).write_text(json.dumps({"dataset": {"source": path.name}}), encoding="utf-8")
    assert cli._audit_dataset() == old
    (second / model.META_FILE).write_text("{}", encoding="utf-8")
    with pytest.raises(typer.Exit):
        cli._audit_dataset()


@pytest.mark.parametrize("full, test_days", [(True, 7), (False, 0)])
def test_eval_rejects_full_run(full, test_days):
    with pytest.raises(ValueError, match="全量重训.*没有留出"):
        sampling.evaluation_rows(synthetic_dataset(n=60), {"full": full, "test_days": test_days, "val_days": 7})


def test_eval_baselines_exclude_extra():
    ds = synthetic_dataset(n=100)
    ds.extra[[0, -1]] = 1
    original = ds.split()
    assert {0, len(ds) - 1} <= set(original["train"])
    parts = sampling.evaluation_rows(ds, {"test_days": 7, "val_days": 7})
    np.testing.assert_array_equal(parts["train"], original["train"][1:-1])
    for split in ("val", "test"):
        np.testing.assert_array_equal(parts[split], original[split])


def test_unk_mask_shares_draw_between_pick_and_ban():
    ds = synthetic_dataset(n=1)
    row = ds.encode(ds.vocab(np.arange(1), min_picks=1))["heroes"][0]
    heroes = np.tile(row, (2, 1))
    draws = np.ones_like(heroes, dtype=float)
    for i, ban in enumerate(encode.BAN_POS.values()):
        pick = np.flatnonzero(row == row[ban])[0]
        draws[i, pick] = 0
        draws[1 - i, ban] = 0  # 只有后禁位抽中时不应替换
    swap = sampling.unk_mask(heroes, draws, 0.5)
    for i, ban in enumerate(encode.BAN_POS.values()):
        np.testing.assert_array_equal(swap[i], row == row[ban])


def test_unk_mask_does_not_use_bans_to_choose_picks():
    ds = synthetic_dataset(n=2)
    heroes = ds.encode(ds.vocab(np.arange(2), min_picks=1))["heroes"]
    picks = [encode.PICK_POS + k for k in encode.SIDE_PICKS["F"]]
    ban = encode.BAN_POS["F"]
    heroes[:, ban] = heroes[:, picks[0]]
    heroes[1, ban] = heroes[1, picks[-1]]
    draws = np.ones_like(heroes)
    draws[:, [0, *picks[:2]]] = 0
    swap = sampling.unk_mask(heroes, draws, 0.5)
    assert swap[:, picks[:2]].all()
    assert swap[0, ban] and not swap[1, ban]
    assert not swap[:, 0].any()  # PAD


@pytest.mark.parametrize("kind", ["fm", "hybrid"])
def test_fm_drops_only_banned_hero_among_unknowns(kind, monkeypatch):
    torch = pytest.importorskip("torch")
    from e7helper.core.rta.train import nets

    ds = synthetic_dataset(n=2)
    vocab = ds.vocab(np.arange(2), min_picks=1)
    data = ds.encode(vocab)
    original = torch.as_tensor(data["heroes"])
    swap = sampling.unk_mask(original, torch.zeros_like(original), 0.5)
    masked = original.masked_fill(swap, encode.UNK)
    net = nets.build(kind, vocab.size, vocab.n_rules, first=False, ban=True)
    fm = net if kind == "fm" else net.fm
    members = fm._members
    seen = []

    def capture(heroes):
        mf, ms = members(heroes)
        seen.extend([mf[:, encode.POSTBAN].sum(1), ms[:, encode.POSTBAN].sum(1)])
        return mf, ms

    monkeypatch.setattr(fm, "_members", capture)
    nets.train_losses(net, masked, torch.as_tensor(data["ctx"]), torch.as_tensor(data["y"]), vocab.size,
                      original=original)
    assert len(seen) == 2 and all((counts == 4).all() for counts in seen)
