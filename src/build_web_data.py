"""Phase 5: 웹사이트용 JSON 생성 → web/data/*.json (웹은 API를 직접 부르지 않고 이 파일만 읽음)

입력: data/processed/departures.csv(preprocess.py), data/flights.csv, data/passengers.csv,
     data/realtime/process_time.csv, outputs/model/*(model.py), data/external/airportal_gimhae_monthly.csv
출력: web/data/summary.json, calculator.json, dashboard.json, business.json

실행 순서: preprocess.py → model.py → process_model.py → build_web_data.py → build_report.py (한 번에: run_all.py)
"""
import json

import numpy as np
import pandas as pd

import config as C
from common import DATA, ROOT, now_kst
from model import outlier_days

WEB = ROOT / "web" / "data"
OUTM = ROOT / "outputs" / "model"
DOW = list("월화수목금토일")
HOURS = list(range(6, 23))

# ── 계산기 기준값 (모두 변수. 출처는 docs/decisions.md 2026-12-15, 출처가 없는 값은 화면에 "임의 설정"으로 표시) ──────────
CALC = {
    "domestic": {
        "boarding_close_min": 10,   # 출발 몇 분 전 탑승구 마감 — 아시아나·제주항공 국내선 안내 10분 전 (항공사마다 다를 수 있음)
        "buffer_min": 10,           # 주차·이동·화장실 등 여유 — 임의 설정값
        "percentile": 80,           # 소요시간을 보수적으로 잡을 분위수
        "fallback_note": "해당 시각 표본이 3건 미만이면 전체 운영시간 값을 사용",
    },
    "international": {
        "base_min": 120,            # 국제선 기본 권장 도착(출발 2시간 전) — 한국공항공사 권고 (뉴시스 2025-10-02 보도)
        "add_min_by_level": {"보통": 0, "혼잡": 10, "매우 혼잡": 20},  # 예상 탑승객 등급별 가산 — 임의 설정값
        "level_rule": "1년치 국제선 출발 예상 탑승객(요일×시각 평균)을 3등분: 하위 1/3 보통, 중간 혼잡, 상위 1/3 매우 혼잡",
    },
    "sources": [
        "소요시간: 한국공항공사 공항 소요시간 정보 GW (김해 국내선, 1~3구간 합 = 체크인→신분확인→보안검색→탑승, 운영중 값만)",
        "예상 탑승객 수: 한국공항공사 전국공항 시간대별 탑승승객 수 조회 GW (공사 사전 예상치, 실측 아님)",
        "지연: 한국공항공사 실시간 항공기 운항정보 조회 GW (이륙 기준 추정, 국내·국제 모두 30분 초과를 지연으로 봄)",
        "국내선 탑승 마감 10분 전: 아시아나항공·제주항공 국내선 이용 안내 (2026-12-15 확인)",
        "국제선 2시간 전 도착: 한국공항공사 권고 (뉴시스 2025-10-02 보도)",
    ],
}


def r(x, n=1):
    return None if x is None or (isinstance(x, float) and np.isnan(x)) else round(float(x), n)


def load():
    dep = pd.read_csv(DATA / "processed" / "departures.csv")
    f = pd.read_csv(DATA / "flights.csv", dtype=str).fillna("")
    f = f[((f.masterflightid == "") | (f.masterflightid == f.flightid))
          & (f.searchday >= C.ANALYSIS_START) & (f.searchday <= dep["date"].max().replace("-", ""))]
    pax = pd.read_csv(DATA / "passengers.csv", dtype={"SDT": str, "HH": str})
    pax["PCT"] = pd.to_numeric(pax["PCT"], errors="coerce")
    pt = pd.read_csv(DATA / "realtime" / "process_time.csv")
    pt = pt[(pt.IATA_APCD == "PUS") & (pt.OPR_STS_CD == 1)]
    # process_model.build()와 같은 기준: 끝난 날짜만, 같은 시각 중복 제거 → 보고서·웹의 측정 건수가 일치
    pt = pt[pt["date"] < now_kst().strftime("%Y-%m-%d")].drop_duplicates(["date", "PRC_HR"]).copy()
    pt["min"] = (pt.STY_TCT_AVG_A + pt.STY_TCT_AVG_B + pt.STY_TCT_AVG_C) / 60
    pt["hour"] = pt.PRC_HR.str[:2].astype(int)
    return dep, f, pax, pt


def summary(dep, f):
    f = f.copy()
    f["canc"] = f.rmkKor.str.contains("결항")
    s = {
        "generated_at": now_kst().strftime("%Y-%m-%d %H:%M"),
        "period": [dep["date"].min(), dep["date"].max()], "days": int(dep["date"].nunique()),
        "flights_total": int(len(f)), "departures": int(len(dep)),
        "delayed": int(dep.delayed.sum()), "delay_rate": r(dep.delayed.mean() * 100),
        "delay_rate_line": {k: r(v * 100) for k, v in dep.groupby("line").delayed.mean().items()},
        "gate15_ref_rate": r(dep.delayed_gate15_ref.mean() * 100),
        "median_delay_min_delayed": r(dep.loc[dep.delayed == 1, "delay_min"].median(), 0),
        "cancel_rate": r(f.canc.mean() * 100, 2), "cancelled": int(f.canc.sum()),
        "threshold": C.DELAY_THRESHOLD_MIN,
    }
    # 이상일(하루 지연율이 평소 범위를 크게 벗어난 날): 빼지 않고 따로 표시
    days, cut = outlier_days(dep)
    s["outlier_days"] = days
    s["delay_rate_excl_outlier"] = r(dep[~dep["date"].isin(days)].delayed.mean() * 100)
    s["outlier_delay_share"] = r(dep[dep["date"].isin(days)].delayed.sum() / max(1, dep.delayed.sum()) * 100)
    return s


def weather_types(dep):
    """날씨 종류별 출발 지연율. 안개 = 출발 1시간 전 시정 1km 이하(비가 같이 와도 안개로 분류), 나머지는 직전 3시간 강수로 나눈다.
    시정으로 추정한 것이며 기상청 현상번호(비·눈·안개 코드)는 수집하지 않았다. 눈은 적설 기록이 없으면 '기록 없음'."""
    od, _ = outlier_days(dep)
    out, fog = dep["date"].isin(od), dep.vs <= 100  # 시정 단위 10m → 100 = 1km
    md = ", ".join(f"{int(x[5:7])}/{int(x[8:])}" for x in od)
    rows = [("비 없음", ~out & ~fog & (dep.rain_3h_state == "없음"), False),
            ("비", ~out & ~fog & (dep.rain_3h_state == "비"), False),
            ("안개 (다른 날)" if od else "안개", ~out & fog, False)]
    if od:
        rows.append((f"안개 ({md})", out & fog, True))
    rows.append(("강수 기록 없음", ~out & ~fog & (dep.rain_3h_state == "기록결측"), False))
    w = pd.read_csv(DATA / "weather.csv", dtype=str, usecols=["tm", "dsnw", "hr3Fhsc"])
    w = w[(w.tm.str[:10] >= dep["date"].min()) & (w.tm.str[:10] <= dep["date"].max())]
    snow = int((w[["dsnw", "hr3Fhsc"]].apply(pd.to_numeric, errors="coerce") > 0).any(axis=1).sum())
    od_dep = dep[out]
    return {"rows": [{"state": k, "n": int(m.sum()), "delayed": int(dep[m].delayed.sum()), "days": int(dep[m]["date"].nunique()),
                      "rate": r(dep[m].delayed.mean() * 100), "outlier": o} for k, m, o in rows if m.sum()],
            "snow_hours": snow,
            "fog_rain_n": int((~out & fog & (dep.rain_3h_state == "비")).sum()), "fog_n": int((~out & fog).sum()),
            "outlier_rest": {"label": md, "n": int((out & ~fog).sum()), "rate": r(dep[out & ~fog].delayed.mean() * 100),
                             "day_rate": r(od_dep.delayed.mean() * 100)} if od else None}


def highlights(dep, dash):
    """핵심 요약(웹 첫 화면과 보고서 맨 앞이 같이 씀). 숫자는 모두 결과 파일에서 계산하고, 문장도 결과 방향에 따라 바뀐다.
    k = 본 것, v = 결과, d = 설명"""
    od, _ = outlier_days(dep)
    nm = dep[~dep["date"].isin(od)]
    p = lambda x: f"{x * 100:.1f}%"  # noqa: E731
    ex = "이상일 제외" if od else "전체 기간"
    out = []

    # 1) 지연율
    d = f"{len(dep):,}편 중 {int(dep.delayed.sum()):,}편이 30분 넘게 늦게 출발."
    if od:
        days = ", ".join(f"{int(x[5:7])}/{int(x[8:])}" for x in od)
        d += f" 이상일({days}{' 짙은 안개' if od == ['2026-12-03'] else ''})을 빼면 {p(nm.delayed.mean())}"
    out.append({"k": "출발 지연율", "v": p(dep.delayed.mean()), "d": d})

    # 2) 연쇄 지연
    ch = dash["chain"]
    a, sf = ch["all"], ch["all"]["same_flight"]
    strong = bool(sf) and sf["late_rate"] - sf["expected_rate"] >= 10  # build_report.chain_section과 같은 기준
    out.append({"k": "앞 비행기가 늦게 온 편", "v": f"{a['late']['rate']}%",
                "d": f"앞 도착편이 {ch['late_arr_min']}분 넘게 늦었을 때의 출발 지연율. 아닐 때는 {a['ok']['rate']}% (왕복으로 추정한 {a['pairs']:,}편)"})

    # 3) 시간대. 한 항공사가 몰려서 생긴 차이면 그렇다고 적는다 (build_report의 Q1과 같은 기준 2%p)
    g = nm.groupby("time_band").delayed.mean()
    hi, lo = g.idxmax(), g.idxmin()
    al = dep.groupby("airline").delayed.agg(["size", "mean"])
    top = al[al["size"] >= AIRLINE_MIN_N]["mean"].idxmax()
    rest = nm[(nm.time_band == hi) & (nm.airline != top)].delayed.mean()
    name = lambda b: f"{b.split()[0].replace('-', '~')}시대"  # noqa: E731
    d = f"{name(hi)} 출발편의 지연율로 하루 중 가장 높음. 가장 낮은 {name(lo)}는 {p(g[lo])} ({ex})"
    if g[hi] - rest >= 0.02:
        d += f". {top}을 빼면 {p(rest)}여서 항공사 영향이 큼"
    out.append({"k": "가장 늦는 시간대", "v": p(g[hi]), "d": d})

    # 4) 탑승객 수
    q = pd.qcut(dep.exp_pax_total_hour, 4, labels=False)
    pq = nm.groupby(q[nm.index]).delayed.mean()
    more = (pq[3] - pq[0]) * 100 >= 3.0  # build_report.PAX_FLAT_PP와 같은 기준
    out.append({"k": "탑승객이 많은 시간대", "v": p(pq[3]),
                "d": f"탑승객 상위 25% 시간대의 지연율. 하위 25%는 {p(pq[0])}로, 붐빌수록 더 늦는 경향은 {'보임' if more else '보이지 않음'} ({ex})"})

    # 할 일
    over = sorted([x for x in dash["staffing"]["hours"] if x["increase_pct"] > 0], key=lambda x: -x["increase_pct"])[:3]
    todo = []
    if strong:
        todo.append("늦게 도착한 비행기의 다음 출발편에 당일 지연 경보 표시")
    if over:
        todo.append(f"국내선 소요시간이 긴 시각대({', '.join(str(x['hour']) + '시' for x in over)} 순)에 창구 우선 증원")
    todo.append("안개(저시정) 예보가 나오면 승객에게 미리 안내")
    return {"items": out, "todo": todo}


def heat(df, value, how="mean"):
    g = df.groupby(["dow", "hour"])[value].agg([how, "size"])
    return [[{"v": r(g.loc[(d, h), how] * (100 if value == "delayed" else 1)) if (d, h) in g.index else None,
              "n": int(g.loc[(d, h), "size"]) if (d, h) in g.index else 0} for h in HOURS] for d in range(7)]


def calculator(dep, pax, pt):
    # 국내선 소요시간: 시각별 중앙값·분위수
    q = CALC["domestic"]["percentile"] / 100
    by_h = pt.groupby("hour")["min"].agg(n="size", median="median", pq=lambda s: s.quantile(q))
    overall = {"n": int(len(pt)), "median": r(pt["min"].median()), "pq": r(pt["min"].quantile(q))}
    proc = {int(h): {"n": int(v.n), "median": r(v["median"]), "pq": r(v.pq)} for h, v in by_h.iterrows()}

    # 국제선 예상 탑승객 등급 (1년, 국제 출발, 요일×시각 평균)
    p = pax[(pax.AOD == "D") & (pax.TOF == "I")].copy()
    p["dow"] = pd.to_datetime(p.SDT, format="%Y%m%d").dt.dayofweek
    p["hour"] = p.HH.astype(int)
    avg = p.groupby(["dow", "hour"]).PCT.mean()
    t1, t2 = avg.quantile([1 / 3, 2 / 3]).tolist()
    level = lambda v: "보통" if v <= t1 else ("혼잡" if v <= t2 else "매우 혼잡")  # noqa: E731
    intl = {f"{d}-{h}": {"pax": r(v, 0), "level": level(v)} for (d, h), v in avg.items()}

    # 같은 조건의 과거 출발 지연 (국내/국제 × 시각)
    dl = dep.groupby(["line", "sched_hour"]).agg(n=("delayed", "size"), rate=("delayed", "mean"),
                                                 med=("delay_min", "median"))
    delay = {f"{l}-{h}": {"n": int(v.n), "rate": r(v.rate * 100), "median_min": r(v.med, 0)} for (l, h), v in dl.iterrows()}
    return {"constants": CALC, "proc_by_hour": proc, "proc_overall": overall,
            "proc_period": [str(pt.date.min()), str(pt.date.max())] if len(pt) else None,
            "intl_pax": intl, "intl_level_cut": [r(t1, 0), r(t2, 0)], "delay": delay}


STAFF_MIN_N = 20          # 시각대별 소요시간 표본이 이보다 적으면 제안에서 뺀다 (임의 기준)
STAFF_TOL = 0.05          # 목표를 5% 미만으로 넘는 시각대는 표본 흔들림으로 보고 증원 대상에서 뺀다 (임의 기준)
STAFF_DEFAULT_COUNTERS = 10  # 현재 운영 창구 수 입력칸의 기본값 (가정값, 실제 인원 자료는 공개되지 않음)


def staffing(pt, ph, pax_h):
    """인력 배치 제안. 목표: 모든 시각대의 소요시간 80% 분위수를 전체 80% 분위수 이하로.
    환산: 소요시간이 처리 능력(운영 창구 수)에 반비례한다고 가정 → 필요 배율 = 시각대 80% 분위수 / 목표.
    추가 인원 = 올림(현재 창구 수 × (배율 − 1)). 반비례 가정은 단순화이며 실제 대기는 더 가파르게 변할 수 있다."""
    target = float(pt["min"].quantile(0.8))
    rows = []
    for h, v in ph.iterrows():
        if v.n < STAFF_MIN_N:
            continue
        ratio = float(v.p80) / target
        rows.append({"hour": int(h), "n": int(v.n), "median": r(v["median"]), "p80": r(v.p80), "ratio": r(ratio, 3),
                     "increase_pct": r((ratio - 1) * 100) if ratio - 1 >= STAFF_TOL else 0.0, "pax": r(pax_h[h], 0) if h in pax_h.index else None})
    # 구간별 분해: 1 체크인→신분확인, 2 신분확인→보안검색, 3 보안검색→탑승 (API 설명 기준)
    a, b, c = pt.STY_TCT_AVG_A / 60, pt.STY_TCT_AVG_B / 60, pt.STY_TCT_AVG_C / 60
    tot = float((a + b + c).sum())
    seg = {"a_mean": r(a.mean()), "b_mean": r(b.mean()), "c_mean": r(c.mean()),
           "a_share_pct": r(a.sum() / tot * 100), "b_share_pct": r(b.sum() / tot * 100), "c_share_pct": r(c.sum() / tot * 100),
           "corr_a": r(a.corr(pt["min"]), 2), "corr_b": r(b.corr(pt["min"]), 2), "c_fixed": bool(c.nunique() == 1)}
    return {"seg": seg, "target_p80": r(target), "min_n": STAFF_MIN_N, "default_counters": STAFF_DEFAULT_COUNTERS, "tol_pct": STAFF_TOL * 100,
            "period": [str(pt.date.min()), str(pt.date.max())] if len(pt) else None, "hours": rows}


def intl_priority(pax):
    """국제선 출국장 우선순위: 시각대별 국제선 출발 예상 탑승객(수집된 전체 기간 평균).
    실측 소요시간이 없어 순위만 말할 수 있다. 몇 분·몇 명은 말할 수 없다."""
    q = pax[pax.AOD == "D"].copy()
    q["hour"] = q.HH.astype(int)
    days = q.SDT.nunique()
    by = q.groupby(["TOF", "hour"]).PCT.sum().unstack(0).fillna(0) / days
    tot = float(by["I"].sum())
    avg = tot / int((by["I"] > 0).sum())
    rows = [{"hour": int(h), "intl": r(v.I, 0), "dom": r(v.D, 0), "share_pct": r(v.I / tot * 100),
             "vs_avg": r(v.I / avg, 2)} for h, v in by.sort_values("I", ascending=False).iterrows() if v.I > 0]
    for i, x in enumerate(rows):
        x["rank"] = i + 1
    return {"days": int(days), "period": [f"{x[:4]}-{x[4:6]}-{x[6:]}" for x in (q.SDT.min(), q.SDT.max())], "intl_day": r(tot, 0), "dom_day": r(by["D"].sum(), 0),
            "ratio": r(tot / float(by["D"].sum()), 1), "hour_avg": r(avg, 0), "hours": rows}


AIRLINE_MIN_N = 80   # 이 편수 이상만 순위 비교 (보고서·그래프와 같은 기준)
AIRLINE_REF_N = 30   # 이 편수 미만은 지연율을 표시하지 않음


def airline_table(dep):
    """항공사별 출발 지연 정리 (전체 항공사). 표본이 적은 곳은 level로 구분하고, 30편 미만이면 지연율을 비운다."""
    od, _ = outlier_days(dep)

    def rate(x):
        return r(x.delayed.mean() * 100) if len(x) >= AIRLINE_REF_N else None

    rows = []
    for name, g in dep.groupby("airline"):
        late = g[g.delayed == 1]
        rows.append({"name": name, "n": len(g), "delayed": int(g.delayed.sum()), "rate": rate(g),
                     "rate_excl_outlier": rate(g[~g["date"].isin(od)]),
                     "dom": {"n": int((g.line == "국내").sum()), "rate": rate(g[g.line == "국내"])},
                     "intl": {"n": int((g.line == "국제").sum()), "rate": rate(g[g.line == "국제"])},
                     "late_median_min": r(late.delay_min.median(), 0) if len(late) >= 10 else None,
                     "level": "비교" if len(g) >= AIRLINE_MIN_N else "참고" if len(g) >= AIRLINE_REF_N else "부족"})
    order = {"비교": 0, "참고": 1, "부족": 2}
    return sorted(rows, key=lambda x: (order[x["level"]], -(x["rate"] or 0), -x["n"]))


def dashboard(dep, pax, pt):
    d = dep.assign(hour=dep.sched_hour)
    p = pax[pax.AOD == "D"].groupby(["SDT", "HH"]).PCT.sum().reset_index()
    p["dow"] = pd.to_datetime(p.SDT, format="%Y%m%d").dt.dayofweek
    p["hour"] = p.HH.astype(int)
    al = dep.groupby("airline").delayed.agg(["size", "sum", "mean"]).query("size >= @AIRLINE_MIN_N").sort_values("mean", ascending=False)
    od, _ = outlier_days(dep)
    ph = pt.groupby("hour")["min"].agg(["size", "median", lambda s: s.quantile(0.8)])
    ph.columns = ["n", "median", "p80"]

    # 인력 배치 제안: 시각별 예상 출발 탑승객(1년 평균) 상위 3개 시각 + 그 시각의 소요시간·지연
    pax_h = p.groupby("hour").PCT.mean()
    del_h = d.groupby("hour").delayed.agg(["size", "mean"])
    staff = []
    for h in pax_h.sort_values(ascending=False).index[:3]:
        staff.append({"hour": int(h), "pax": r(pax_h[h], 0),
                      "proc_p80": r(ph.loc[h, "p80"]) if h in ph.index and ph.loc[h, "n"] >= 3 else None,
                      "proc_n": int(ph.loc[h, "n"]) if h in ph.index else 0,
                      "delay_rate": r(del_h.loc[h, "mean"] * 100) if h in del_h.index else None,
                      "delay_n": int(del_h.loc[h, "size"]) if h in del_h.index else 0})

    metrics = pd.read_csv(OUTM / "metrics_comparison.csv")
    imp = pd.read_csv(OUTM / "rf_importance_after.csv")
    imp_b = pd.read_csv(OUTM / "rf_importance_before.csv")
    coef = pd.read_csv(OUTM / "lr_coefficients_after.csv").head(10)
    rates = pd.read_csv(OUTM / "feature_target_rates.csv")
    ext = pd.read_csv(DATA / "external" / "airportal_gimhae_monthly.csv")
    return {
        "hours": HOURS, "dow": DOW,
        "delay_heat": heat(d[~d["date"].isin(od)], "delayed"),  # 이상일 제외: 하루짜리 안개가 그 요일의 특징처럼 보이지 않게
        "pax_heat": heat(p, "PCT"), "pax_days": int(p.SDT.nunique()),
        "airline": [{"name": n, "n": int(v["size"]), "delayed": int(v["sum"]), "rate": r(v["mean"] * 100)} for n, v in al.iterrows()],
        "airline_table": airline_table(dep),
        "chain": json.loads((DATA.parent / "outputs" / "chain" / "summary.json").read_text(encoding="utf-8")),
        "airline_min": {"rank": AIRLINE_MIN_N, "ref": AIRLINE_REF_N},
        "weather_types": weather_types(dep),
        "proc_by_hour": [{"hour": int(h), "n": int(v.n), "median": r(v["median"]), "p80": r(v.p80)} for h, v in ph.iterrows()],
        "proc_n": int(len(pt)),
        "pax_top": staff,
        "staffing": staffing(pt, ph, pax_h),
        "intl_priority": intl_priority(pax),
        "model": {
            "metrics": metrics[["단계", "모델", "feature 수", "threshold", "precision", "recall", "f1", "pr_auc"]].to_dict("records"),
            "importance_after": imp.head(10).to_dict("records"),
            "importance_before": imp_b.head(10).to_dict("records"),
            "coef_after": coef[["column", "feature_ko", "coef", "odds_ratio"]].to_dict("records"),
            "top_rates": rates[rates.n >= 50].sort_values("lift_vs_overall", ascending=False).head(8)
                         [["feature_ko", "value", "n", "delay_rate", "lift_vs_overall"]].to_dict("records"),
            "run_info": json.loads((OUTM / "run_info.json").read_text(encoding="utf-8")),
        },
        "baseline": {
            "source": "국토교통부 「2024년 항공교통서비스 보고서」 p.85·p.91 (게이트 기준 15분 초과, 출발+도착)",
            "rows": [{"line": "국내선", "rate": 17.8, "long": 2.1, "cancel": 0.77},
                     {"line": "국제선", "rate": 21.5, "long": 1.0, "cancel": 0.27}],
        },
        "monthly": ext.to_dict("records"),
        "monthly_source": "국토교통부 항공정보포털 항공통계(국내선 출발, 국제선 출발+도착)",
    }


def business(s, dash, calc):
    """서비스 기획 탭. 수치는 분석 결과·공식 통계에서만 가져옴. 근거 없는 수치는 넣지 않음."""
    ext = pd.DataFrame(dash["monthly"])
    def growth(line, col):  # noqa: E306
        a = ext[(ext.line == line) & ext.ym.between("2025-01", "2025-10")][col].sum()
        b = ext[(ext.line == line) & ext.ym.between("2026-01", "2026-10")][col].sum()
        return r((b / a - 1) * 100)
    st = dash["pax_top"]
    top_h = ", ".join(f"{x['hour']:02d}시" for x in st)
    po = calc["proc_overall"]
    gold = {
        "why": "김해공항은 아침 시간대에 출발편과 탑승객이 몰린다. 승객은 공항에 언제 도착해야 할지 모르고, 공사는 혼잡 시간대 인력 배치 근거가 부족하다.",
        "how": "공공 API 6개를 GitHub Actions로 자동 수집하고 날씨와 결합해, 운항 전에 알 수 있는 정보만으로 출발 지연을 예측하고 시간대별 혼잡·소요시간을 분석한다.",
        "what": "① 승객용 공항 도착시간 계산기 (국내선 = 실제 소요시간, 국제선 = 예상 탑승객 수) ② 공사용 혼잡·지연 대시보드와 인력 배치 제안",
    }
    c3 = {
        "Company": f"운항·탑승객·소요시간 데이터를 직접 가진 한국공항공사. {s['days']}일간 출발 {s['departures']:,}편을 자동 수집·분석",
        "Customer": "언제 집을 나서야 할지 모르는 출장객·여행객·가족·첫 이용객. 아침 출발편 이용객이 가장 많음 "
                    f"(1년 평균 출발 예상 탑승객 상위 시각: {top_h})",
        "Competitor": "항공사 앱·포털 항공편 조회는 '내 편 상태'만 알려줌. 공항 혼잡·소요시간 기반 '도착 권장 시각'과 지연 가능성은 제공하지 않음",
    }
    p7 = {
        "Product": "실제 소요시간 기반 도착시간 계산기(국제선은 예상 탑승객 수로 보완) + 혼잡·지연 대시보드",
        "Price": "승객에게 무료(공공서비스). 공사가 얻는 가치는 혼잡 시간대 민원 감소와 인력 운영 효율화",
        "Place": "웹(모바일 우선), 공항 키오스크, 항공권 예약 문자의 링크",
        "Promotion": "공항 내 안내 QR, 항공사 예약 확인 문자 연계",
        "People": "공사 운영기획 담당(대시보드 활용), 현장 보안검색·안내 인력(배치 대상), 데이터 관리자(수집 파이프라인)",
        "Process": "API 자동 수집(하루 2회 + 15분 실시간) → 전처리 → 지연 예측·혼잡 분석 → 계산기·대시보드 갱신 → 인력 배치 결정",
        "Physical Evidence": f"화면마다 '최근 {s['days']}일 출발 {s['departures']:,}편 기준' 같은 데이터 출처와 기간 표시, 공항 안내 QR",
    }
    # S: F1이 가장 높은 모델의 정밀도와 테스트 구간 지연율(=무작위 선택의 정밀도) 비교
    mrow = pd.read_csv(OUTM / "metrics_comparison.csv")
    best = mrow.loc[mrow["f1"].idxmax()]
    tn, fp, fn, tp = json.loads(best["tn_fp_fn_tp"])
    base = (fn + tp) / (tn + fp + fn + tp)
    lift = r(best["precision"] / base)
    pp = " ~ ".join(d[5:].replace("-", "/") for d in calc["proc_period"]) if calc.get("proc_period") else "기간 없음"
    swot = {
        "S": ["공사가 직접 가진 운항·탑승객·소요시간 데이터", "자동 수집 파이프라인(공개 API 6개)",
              f"지연 예측 모델이 고른 편은 무작위보다 {lift}배 자주 지연 (F1 최고 모델 정밀도 {r(best['precision'] * 100)}%, 테스트 구간 지연율 {r(base * 100)}%)"],
        "W": [f"수집 기간이 짧음({s['days']}일) → 성수기·계절 패턴 없음",
              f"소요시간 실측은 국내선만, 운영중 표본 {po['n']}건뿐({pp})", "지연 시각이 이륙 기준으로 추정되어 국토부 게이트 기준과 직접 비교 어려움",
              "예상 탑승객 수는 공사 사전 예상치(실측 아님)"],
        "O": [f"김해 국제선 여객 증가: 2026년 1~10월 전년 동기 대비 {growth('I', 'pax')}% (항공정보포털)",
              "가덕도신공항 개항 목표가 2035년으로 늦춰져(경향신문 2025-11-21) 그때까지 김해공항의 운영 효율화 필요: 국제선은 지난해 이미 적정 수용능력(연 830만 명)을 약 220만 명 초과(국민일보 2026-10-25)", "공공데이터 개방 확대"],
        "T": [f"국내선 여객 감소: 같은 기간 {growth('D', 'pax')}% (항공정보포털)", "항공사 앱·포털 등 기존 대안",
              "예측이 빗나가면 신뢰 하락"]
             + ([f"기상 이상일: {len(s['outlier_days'])}일이 전체 지연의 {s['outlier_delay_share']}%를 만들었고 사전 정보로 예측하지 못함"] if s.get("outlier_days") else [])
             + ["API 형식·정책 변경 (실제로 소요시간 API가 11/19~24, 12/3~4에 기본값만 제공한 사례)"],
        "SO": "국제선 여객 증가 시간대에 예상 탑승객 기반 계산기를 우선 제공해 혼잡 분산",
        "ST": "지연 가능성이 높은 조건(항공사·노선·시간대)을 공사가 먼저 공지하고, 저시정 예보 때는 전날 사전 안내를 보내 항공사 앱과 차별화",
        "WO": "수집을 계속해 성수기 데이터를 쌓고, 국제선 소요시간 데이터 개방을 공사 내부에 제안",
        "WT": "예측값 옆에 표본 수·기간·측정 기준을 항상 표시해 과신을 막고 신뢰를 유지",
    }
    bmc = {
        "핵심 파트너": "한국공항공사(데이터 제공), 기상청, 항공사(예약 문자 연계)",
        "핵심 활동": "API 자동 수집·전처리, 지연 예측 모델 갱신, 대시보드 운영",
        "핵심 자원": "공공 API 데이터, 수집 파이프라인(GitHub Actions), 분석 모델",
        "가치 제안": "승객: '몇 시에 도착하면 되는지' / 공사: '언제 어디에 인력이 필요한지'",
        "고객 관계": "셀프서비스 웹, 출처·기준 공개로 신뢰 형성",
        "채널": "모바일 웹, 공항 키오스크, 예약 문자 링크",
        "고객 세그먼트": "김해공항 출발 승객(국내·국제), 공사 운영기획·현장 부서",
        "비용 구조": "개발·운영 인력, 서버(정적 웹이라 낮음), API 트래픽(개발계정 무료)",
        "수익원": "직접 수익 없음 → 민원 감소·인력 운영비 절감·승객 만족도로 대체",
    }
    return {"golden": gold, "c3": c3, "p7": p7, "swot": swot, "bmc": bmc}


def main():
    WEB.mkdir(parents=True, exist_ok=True)
    dep, f, pax, pt = load()
    s, calc, dash = summary(dep, f), calculator(dep, pax, pt), dashboard(dep, pax, pt)
    s["highlights"] = highlights(dep, dash)
    biz = business(s, dash, calc)
    for name, obj in (("summary", s), ("calculator", calc), ("dashboard", dash), ("business", biz)):
        (WEB / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"web/data/: 출발 {s['departures']}편, 지연 {s['delay_rate']}%, 소요시간 표본 {calc['proc_overall']['n']}건, "
          f"국제선 혼잡 등급 기준 {calc['intl_level_cut']}")


if __name__ == "__main__":
    main()
