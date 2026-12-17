"""연쇄 지연 분석: 김해에 늦게 도착한 비행기가 다음 출발편도 늦게 만드는가.

입력: data/flights.csv (preprocess.load_flights와 같은 규칙), data/processed/departures.csv (분석 대상 날짜)
출력: outputs/chain/{pairs.csv, summary.json, dep_delay_by_arrival_delay.png}

API에는 기체 등록번호가 없어 같은 비행기인지 직접 알 수 없다. 그래서 '같은 항공사가 같은 도시에서 온 도착편과
그 도시로 돌아가는 출발편'을 왕복으로 추정해 짝지었다 (규칙과 근거: docs/decisions.md 2026-12-15).
도착 지연은 출발 직전에야 알 수 있는 값이라 지연 예측 모델(model.py)의 feature로는 쓰지 않는다. 당일 경보로 쓸 때의 성능은 alert_check.py에서 따로 본다.

실행: .venv/bin/python src/chain_delay.py  (preprocess.py 다음)
"""
import json

import numpy as np
import pandas as pd
from scipy.stats import chi2, chi2_contingency

import config as C
from common import DATA, ROOT
from model import outlier_days, plt
from preprocess import load_flights, time_band

OUT = ROOT / "outputs" / "chain"
GAP_MIN, GAP_MAX = 30, 180   # 예정 도착 → 예정 출발 간격(분). 이 범위만 같은 비행기의 왕복으로 본다 (임의 기준)
LATE_ARR_MIN = 15            # 예정보다 이만큼(분) 넘게 늦게 착륙하면 '늦은 도착' (임의 기준, 구간별 표도 함께 낸다)
MIN_PAIRS, MIN_LATE = 30, 5  # 항공사별 표에 싣는 최소 짝 수 / 늦은 도착 수
DOMESTIC_AIRLINES = {"대한항공", "아시아나항공", "에어부산", "이스타항공", "진에어", "제주항공", "트리니티항공", "티웨이항공", "에어서울", "에어로케이"}
BINS = [(-9999, 0, "정시·일찍"), (0, 15, "1~15분"), (15, 30, "16~30분"), (30, 60, "31~60분"), (60, 9999, "60분 초과")]


def rate(s):
    return round(float(s.mean()) * 100, 1) if len(s) else None


def make_pairs(dep, arr):
    """출발편마다 가장 가까운 도착편 하나. 도착편도 한 번만 쓴다."""
    m = dep.reset_index(names="dep_id").merge(
        arr.reset_index(names="arr_id")[["arr_id", "airline", "depAirportCode", "flightid", "sched", "est", "delay_min"]],
        left_on=["airline", "arrAirportCode"], right_on=["airline", "depAirportCode"], suffixes=("", "_arr"))
    m["gap_min"] = (m["sched"] - m["sched_arr"]).dt.total_seconds() / 60
    m = m[m["gap_min"].between(GAP_MIN, GAP_MAX)].sort_values(["gap_min", "dep_id", "arr_id"])
    used_d, used_a, keep = set(), set(), []
    for i, d, a in zip(m.index, m["dep_id"], m["arr_id"]):
        if d not in used_d and a not in used_a:
            used_d.add(d), used_a.add(a), keep.append(i)
    return m.loc[keep].sort_values(["sched", "flightid"])


def same_flight_compare(p):
    """같은 편명 안에서 비교: 늦은 도착이 있던 날의 지연율 vs 그 편이 제때 도착한 날의 지연율(늦은 날 수로 가중).
    원래 잘 늦는 항공사·노선이라서 생기는 차이를 줄인다."""
    t = p.groupby(["flightid", "arr_late"])["delayed"].agg(["size", "sum"]).unstack(fill_value=0)
    if not {0, 1} <= set(p["arr_late"]):
        return None
    t = t[(t["size"][1] > 0) & (t["size"][0] > 0)]
    if not len(t):
        return None
    w = t["size"][1]
    return {"flights": len(t), "late_days": int(w.sum()), "late_rate": round(float(t["sum"][1].sum() / w.sum() * 100), 1),
            "expected_rate": round(float((t["sum"][0] / t["size"][0] * w).sum() / w.sum() * 100), 1)}


def significance(p):
    """늦은 도착 여부와 출발 지연의 관계 검정.
    chi2_p: 카이제곱 검정 / cmh_p: 편명별로 층을 나눈 Cochran-Mantel-Haenszel 검정(편명 차이 통제)
    ci: 지연율 차이(%p)의 95% 신뢰구간. 같은 날 편들은 서로 닮아 있어 날짜 단위로 다시 뽑는다(부트스트랩 5,000회)."""
    tab = pd.crosstab(p["arr_late"], p["delayed"])
    if tab.shape != (2, 2):
        return None
    num = var = 0.0
    for _, g in p.groupby("flightid"):
        n, m1, d = len(g), int(g["arr_late"].sum()), int(g["delayed"].sum())
        if 0 < m1 < n:
            num += int((g["arr_late"] & g["delayed"]).sum()) - m1 * d / n
            var += m1 * (n - m1) * d * (n - d) / (n * n * (n - 1))
    day = p.groupby(["date", "arr_late"])["delayed"].agg(["sum", "size"]).unstack(fill_value=0).to_numpy()  # 지연0, 지연1, 편수0, 편수1
    rng = np.random.default_rng(C.RANDOM_STATE)
    boot = np.array([day[rng.integers(0, len(day), len(day))].sum(axis=0) for _ in range(5000)])
    boot = boot[(boot[:, 2] > 0) & (boot[:, 3] > 0)]
    diff = (boot[:, 1] / boot[:, 3] - boot[:, 0] / boot[:, 2]) * 100
    return {"chi2_p": float(chi2_contingency(tab)[1]),
            "cmh_p": float(chi2.sf(max(abs(num) - 0.5, 0) ** 2 / var, 1)) if var else None,
            "diff": round(float(p.loc[p.arr_late == 1, "delayed"].mean() - p.loc[p.arr_late == 0, "delayed"].mean()) * 100, 1),
            "ci": [round(float(x), 1) for x in np.percentile(diff, [2.5, 97.5])]}


def describe(p):
    ok, late = p[p.arr_late == 0], p[p.arr_late == 1]
    return {"pairs": len(p), "adjacent_pct": rate(p["adjacent"]), "rate": rate(p["delayed"]),
            "ok": {"n": len(ok), "delayed": int(ok["delayed"].sum()), "rate": rate(ok["delayed"])},
            "late": {"n": len(late), "delayed": int(late["delayed"].sum()), "rate": rate(late["delayed"])},
            "bins": [{"label": lb, "n": len(g), "delayed": int(g["delayed"].sum()), "rate": rate(g["delayed"])}
                     for lo, hi, lb in BINS for g in [p[(p["delay_min_arr"] > lo) & (p["delay_min_arr"] <= hi)]]],
            "same_flight": same_flight_compare(p), "test": significance(p)}


def load_pairs():
    """(분석 대상 출발편, 김해 출발편 원본, 왕복 추정 짝)"""
    target = pd.read_csv(DATA / "processed" / "departures.csv")
    f = load_flights()
    f["delay_min"] = (f["est"] - f["sched"]).dt.total_seconds() / 60
    f["date"] = f["sched"].dt.strftime("%Y-%m-%d")
    f = f[f["est"].notna()]
    dep = f[(f["io"] == "O") & (f["rmkKor"] == "출발") & f["date"].isin(set(target["date"]))].copy()
    if len(dep) != len(target):
        raise SystemExit(f"출발편 수가 departures.csv와 다름: {len(dep)} vs {len(target)} (preprocess.py를 먼저 실행)")
    dep["delayed"] = (dep["delay_min"] > dep["line"].map(C.DELAY_THRESHOLD_MIN)).astype(int)
    p = make_pairs(dep, f[(f["io"] == "I") & (f["rmkKor"] == "도착")])
    return target, dep, p


def main():
    target, dep, p = load_pairs()
    p["arr_late"] = (p["delay_min_arr"] > LATE_ARR_MIN).astype(int)
    num = lambda s: s.str.extract(r"(\d+)\D*$")[0].astype(float)  # noqa: E731
    p["adjacent"] = ((num(p["flightid"]) - num(p["flightid_arr"])).abs() == 1).astype(int)  # 왕복편은 보통 편명이 연속
    p["group"] = p["airline"].map(lambda a: "국내 항공사" if a in DOMESTIC_AIRLINES else "외국 항공사")
    p["time_band"] = p["sched"].dt.hour.map(time_band)

    od, _ = outlier_days(target)
    night = dep["sched"].dt.hour >= 21
    air = []
    for name, g in p.groupby("airline"):
        d = describe(g)
        if d["pairs"] >= MIN_PAIRS and d["late"]["n"] >= MIN_LATE:
            air.append({"name": name, "group": g["group"].iloc[0], "pairs": d["pairs"], "ok": d["ok"], "late": d["late"]})
    out = {
        "period": [target["date"].min(), target["date"].max()], "departures": len(dep),
        "gap": [GAP_MIN, GAP_MAX], "late_arr_min": LATE_ARR_MIN, "min_pairs": MIN_PAIRS, "min_late": MIN_LATE,
        "all": describe(p), "foreign": describe(p[p.group == "외국 항공사"]), "home": describe(p[p.group == "국내 항공사"]),
        "all_excl_outlier": describe(p[~p["date"].isin(od)]),
        "night": {"departures": int(night.sum()), "pairs": int((p["sched"].dt.hour >= 21).sum())},
        "airlines": sorted(air, key=lambda x: -(x["late"]["rate"] - x["ok"]["rate"])),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    p.rename(columns={"flightid_arr": "arr_flightid", "delay_min_arr": "arr_delay_min", "delay_min": "dep_delay_min", "arrAirportCode": "city"})[
        ["date", "airline", "group", "city", "arr_flightid", "flightid", "time_band", "gap_min", "arr_delay_min", "arr_late", "dep_delay_min", "delayed", "adjacent"]
    ].to_csv(OUT / "pairs.csv", index=False, encoding="utf-8")

    b = out["all"]["bins"]
    fig, ax = plt.subplots(figsize=(7, 3.4))
    bars = ax.bar([x["label"] for x in b], [x["rate"] or 0 for x in b], color="#2a78d6", width=0.6)
    for r, x in zip(bars, b):
        ax.text(r.get_x() + r.get_width() / 2, r.get_height() + 1.5, f"{x['rate']}%\n({x['n']:,}편)", ha="center", fontsize=8)
    ax.set_ylim(0, 118), ax.set_yticks(range(0, 101, 20))
    ax.set_xlabel("앞 도착편이 예정보다 늦은 시간"), ax.set_ylabel("출발 지연율 (%)")
    ax.set_title("앞 비행기가 늦게 올수록 다음 출발도 늦어진다" if out["all"]["late"]["rate"] > out["all"]["ok"]["rate"] else "앞 도착편 지연과 출발 지연율", fontsize=11)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout(), fig.savefig(OUT / "dep_delay_by_arrival_delay.png", dpi=150), plt.close(fig)

    a = out["all"]
    print(f"짝지은 출발편 {a['pairs']}편 / {len(dep)}편. 앞 도착이 {LATE_ARR_MIN}분 넘게 늦으면 출발 지연율 {a['late']['rate']}%, 아니면 {a['ok']['rate']}%")


if __name__ == "__main__":
    main()
