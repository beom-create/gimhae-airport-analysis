"""당일 경보 검증: '앞 비행기가 늦으면 다음 출발도 늦다'(chain_delay.py)를 학습에 쓰지 않은 기간에서 확인한다.

입력: data/processed/departures.csv, data/flights.csv
출력: outputs/chain/alert.json

- 출발 60분 전·30분 전에 실제로 알 수 있던 정보만 쓴다. 앞 비행기가 그때까지 착륙했으면 실제 도착 지연,
  아직이면 '예정 도착에서 지금까지 지난 시간'을 지연으로 본다. (도착 예정 시각의 중간 변경값은 수집하지 않아 쓰지 못한다)
- 테스트 기간은 model.py와 같다. 기간을 하나 앞당겨서도 같은 비교를 한 번 더 한다.

실행: .venv/bin/python src/alert_check.py  (chain_delay.py 다음)
"""
import json

import numpy as np
import pandas as pd
from sklearn.metrics import f1_score

import config as C
from chain_delay import LATE_ARR_MIN, OUT, load_pairs
from model import BEFORE_CAT, BEFORE_NUM, TARGET, evaluate, outlier_days, split_by_date

LEADS = (60, 30)  # 출발 몇 분 전에 경보를 내는가
KEY = ["date", "flightid", "sched_hour"]


def add_known(p):
    """각 시점에 알 수 있는 앞 도착편 지연(분)과 착륙 여부."""
    p = p.assign(sched_hour=p["sched"].dt.hour, has_pair=1, known_final=p["delay_min_arr"])
    for m in LEADS:
        t = p["sched"] - pd.Timedelta(minutes=m)
        landed = p["est_arr"] <= t
        waited = ((t - p["sched_arr"]).dt.total_seconds() / 60).clip(lower=0)
        p[f"known_{m}"], p[f"landed_{m}"] = p["delay_min_arr"].where(landed, waited), landed.astype(int)
    return p


def rule(te, col):
    x = te[te["has_pair"] == 1]
    a = x[col] > LATE_ARR_MIN
    hit, total = int(x.loc[a, TARGET].sum()), int(x[TARGET].sum())
    return {"alerts": int(a.sum()), "hit": hit, "precision": round(hit / max(1, int(a.sum())) * 100, 1), "recall": round(hit / max(1, total) * 100, 1)}


def models(tr_full, te):
    od = outlier_days(tr_full)[0]
    tr = tr_full[~tr_full["date"].isin(od)]
    y, out, pred = te[TARGET].values, {}, {}
    for name, extra in [("base", [])] + [(str(m), ["has_pair", f"known_{m}", f"landed_{m}", "gap_min"]) for m in LEADS]:
        pipe, r = evaluate("rf", tr, te, BEFORE_NUM + extra, BEFORE_CAT)
        pred[name] = (pipe.predict_proba(te[BEFORE_NUM + extra + BEFORE_CAT])[:, 1] >= r["threshold"]).astype(int)
        out[name] = {"f1": round(r["f1"], 3), "precision": round(r["precision"] * 100, 1), "recall": round(r["recall"] * 100, 1),
                     "alerts": int(pred[name].sum()), "hit": int((pred[name] * y).sum())}
    # F1 차이의 95% 신뢰구간: 날짜 단위로 다시 뽑기
    idx, rng = [np.where(te["date"].values == d)[0] for d in sorted(te["date"].unique())], np.random.default_rng(C.RANDOM_STATE)
    for m in map(str, LEADS):
        diff = []
        for _ in range(2000):
            i = np.concatenate([idx[j] for j in rng.integers(0, len(idx), len(idx))])
            diff.append(f1_score(y[i], pred[m][i], zero_division=0) - f1_score(y[i], pred["base"][i], zero_division=0))
        out[m]["f1_diff_ci"] = [round(float(v), 3) for v in np.percentile(diff, [2.5, 97.5])]
    un = te["has_pair"].values == 0
    out["unpaired_f1"] = {k: round(f1_score(y[un], v[un], zero_division=0), 3) for k, v in pred.items()}
    return out


def main():
    dep, _, p = load_pairs()
    cols = ["has_pair", "known_final", "gap_min"] + [f"{k}_{m}" for m in LEADS for k in ("known", "landed")]
    d = dep.merge(add_known(p)[KEY + cols], on=KEY, how="left", validate="1:1")
    if int(d["has_pair"].sum()) != len(p):
        raise SystemExit(f"짝 연결 실패: {int(d['has_pair'].sum())} vs {len(p)}")
    d[cols] = d[cols].fillna(0)

    train, test, _, test_dates = split_by_date(d)
    prev = train[train["date"] >= sorted(train["date"].unique())[-len(test_dates)]]
    pt = test[test["has_pair"] == 1]
    out = {"late_arr_min": LATE_ARR_MIN, "test": [test_dates[0], test_dates[-1]], "n": len(test), "pairs": len(pt), "pair_delayed": int(pt[TARGET].sum()),
           "pair_rate": round(float(pt[TARGET].mean()) * 100, 1),
           "rule": {k: rule(test, f"known_{k}") for k in [str(m) for m in LEADS] + ["final"]},
           "model": models(train, test),
           "prev": {"test": [prev["date"].min(), prev["date"].max()], "model": models(train[train["date"] < prev["date"].min()], prev)}}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "alert.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
