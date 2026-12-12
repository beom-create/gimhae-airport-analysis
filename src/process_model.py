"""Phase 4-B: 공항 내 소요시간 예측 모델 (선형 회귀 + 랜덤포레스트 회귀), feature 조정 전·후 비교.

입력: data/realtime/process_time.csv (15분 간격 수집), data/flights.csv, data/passengers.csv
출력: data/processed/process_time.csv — 측정 1건 = 1행 (feature + 타겟)
     outputs/process_model/ — 성능 비교표, feature 영향, 회귀 계수(가중치), 차트 PNG, 보고서 초안
     data/processed/orange/process_{train,test,all}.tab — Orange3용

원칙
- 대상: 김해공항(PUS) 국내선, 운영 중(OPR_STS_CD=1) 측정값만. 비운영·기본값 구간은 제외
- 타겟: proc_min = (1구간 + 2구간 + 3구간) / 60 분. 체크인→신분확인→보안검색→탑승. 계산기와 같은 정의
- feature: 며칠 전에도 알 수 있는 값만 (시각·요일·예정 출발편 수·예상 탑승객 수)
  · 같은 시점에 측정되는 혼잡도 레벨, 구간별 소요시간은 누수라 제외
  · 직전 측정값(15분 전 소요시간)은 잘 맞겠지만 계산기를 며칠 전에 쓸 때는 알 수 없어 제외
- 분할: 날짜 순서로 앞 75% 학습, 뒤 25% 테스트
- 평가: MAE(평균 몇 분 틀리나), RMSE, R², 5분 이내 적중률. 기준선 = 학습 데이터의 시각별 중앙값
- feature 조정은 학습 데이터만 보고 결정

실행: .venv/bin/python src/process_model.py
"""
import json
import warnings

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from sklearn.compose import ColumnTransformer  # noqa: E402
from sklearn.ensemble import RandomForestRegressor  # noqa: E402
from sklearn.linear_model import Ridge  # noqa: E402
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score  # noqa: E402
from sklearn.pipeline import Pipeline  # noqa: E402
from sklearn.preprocessing import OneHotEncoder, StandardScaler  # noqa: E402

import config as C  # noqa: E402
from common import DATA, ROOT, now_kst, ymd  # noqa: E402
from model import bar, md_table, split_by_date  # noqa: E402  (차트·표·날짜 분할은 지연 모델과 같은 함수)
from preprocess import time_band  # noqa: E402

# macOS 기본 선형대수 라이브러리가 행렬곱에서 내는 거짓 경고(결과 값은 정상, 계수·예측에 NaN 없음 확인)만 숨김
warnings.filterwarnings("ignore", message=".*encountered in matmul", category=RuntimeWarning)

OUT = ROOT / "outputs" / "process_model"
ORANGE = DATA / "processed" / "orange"
PROCESSED = DATA / "processed" / "process_time.csv"
TARGET = "proc_min"
META = ["date", "time"]
WITHIN_MIN = 5            # "5분 이내로 맞힘" 기준 (확인 필요: 서비스 허용 오차는 임의로 정함)
MIN_ROWS = 40             # 이보다 적으면 모델을 돌리지 않음

BEFORE_NUM = ["hour", "minute_of_day", "dow", "is_weekend", "is_holiday",
              "dom_dep_next30", "dom_dep_next60", "dom_dep_prev30", "all_dep_next60",
              "exp_pax_dom_hour", "exp_pax_dom_next_hour", "exp_pax_total_hour"]
BEFORE_CAT = []
FEATURE_KO = {
    "hour": "측정 시각(시)", "minute_of_day": "하루 중 경과 분", "dow": "요일(숫자)", "dow_name": "요일",
    "is_weekend": "주말 여부", "is_holiday": "공휴일 여부", "time_band": "시간대 구간",
    "dom_dep_next30": "30분 안에 출발 예정인 국내선 편수", "dom_dep_next60": "60분 안에 출발 예정인 국내선 편수",
    "dom_dep_prev30": "직전 30분에 출발 예정이던 국내선 편수", "all_dep_next60": "60분 안에 출발 예정인 전체 편수",
    "exp_pax_dom_hour": "예상 탑승객 수(같은 시각대 국내 출발)", "exp_pax_dom_next_hour": "예상 탑승객 수(다음 시각대 국내 출발)",
    "exp_pax_total_hour": "예상 탑승객 수(같은 시각대 전체 출발)",
}


# ── 데이터 만들기 ───────────────────────────────────────────────
def build():
    pt = pd.read_csv(DATA / "realtime" / "process_time.csv")
    pt = pt[(pt.IATA_APCD == C.AIRPORT) & (pt.OPR_STS_CD == 1)].copy()
    pt["ts"] = pd.to_datetime(pt["date"] + " " + pt["PRC_HR"])
    pt = pt[pt["date"] < now_kst().strftime("%Y-%m-%d")]  # 끝난 날짜만 (오늘은 아직 쌓이는 중)
    pt[TARGET] = (pt.STY_TCT_AVG_A + pt.STY_TCT_AVG_B + pt.STY_TCT_AVG_C) / 60
    pt = pt.sort_values("ts").drop_duplicates("ts")

    f = pd.read_csv(DATA / "flights.csv", dtype=str).fillna("")
    f = f[((f.masterflightid == "") | (f.masterflightid == f.flightid)) & (f.io == "O")]
    f = f[~f.rmkKor.str.contains("사전결항")]  # 미리 알려진 결항은 예정편에서 제외
    sched = pd.to_datetime(f.scheduledatetime, format="%Y%m%d%H%M")
    dom = np.sort(sched[f.line == "국내"].values)
    alls = np.sort(sched.values)

    def count(arr, a, b):  # [a, b) 사이 예정 출발편 수
        return np.searchsorted(arr, b.values, "left") - np.searchsorted(arr, a.values, "left")

    t = pt["ts"]
    m = pd.Timedelta(minutes=1)
    pt["dom_dep_next30"] = count(dom, t, t + 30 * m)
    pt["dom_dep_next60"] = count(dom, t, t + 60 * m)
    pt["dom_dep_prev30"] = count(dom, t - 30 * m, t)
    pt["all_dep_next60"] = count(alls, t, t + 60 * m)

    p = pd.read_csv(DATA / "passengers.csv", dtype={"SDT": str, "HH": str})
    p = p[p.AOD == "D"].copy()
    p["PCT"] = pd.to_numeric(p.PCT, errors="coerce")
    domp = p[p.TOF == "D"].set_index(["SDT", "HH"]).PCT
    totp = p.groupby(["SDT", "HH"]).PCT.sum()
    key = lambda s: list(zip(s.dt.strftime("%Y%m%d"), s.dt.strftime("%H")))  # noqa: E731
    pt["exp_pax_dom_hour"] = [domp.get(k) for k in key(t)]
    pt["exp_pax_dom_next_hour"] = [domp.get(k) for k in key(t + 60 * m)]
    pt["exp_pax_total_hour"] = [totp.get(k) for k in key(t)]

    pt["time"] = pt["PRC_HR"]
    pt["hour"] = t.dt.hour
    pt["minute_of_day"] = t.dt.hour * 60 + t.dt.minute
    pt["dow"] = t.dt.dayofweek
    pt["dow_name"] = pt["dow"].map(dict(enumerate("월화수목금토일")))
    pt["is_weekend"] = (pt["dow"] >= 5).astype(int)
    pt["is_holiday"] = t.dt.date.isin(C.HOLIDAYS).astype(int)
    pt["time_band"] = pt["hour"].map(time_band)
    cols = META + BEFORE_NUM + ["dow_name", "time_band", TARGET]
    return pt[cols].reset_index(drop=True)


# ── 모델 ────────────────────────────────────────────────────────
def make_pipe(kind, num, cat):
    from sklearn.impute import SimpleImputer
    num_steps = [("imp", SimpleImputer(strategy="median"))] + ([("sc", StandardScaler())] if kind == "lr" else [])
    trans = [("num", Pipeline(num_steps), num)]
    if cat:
        trans.append(("cat", OneHotEncoder(handle_unknown="ignore"), cat))
    model = Ridge(alpha=1.0) if kind == "lr" else RandomForestRegressor(
        n_estimators=500, min_samples_leaf=3, random_state=C.RANDOM_STATE, n_jobs=-1)
    return Pipeline([("pre", ColumnTransformer(trans)), ("model", model)])


def names(pipe, num, cat):
    if not cat:
        return list(num)
    oh = pipe.named_steps["pre"].named_transformers_["cat"]
    return list(num) + [f"{c}={v}" for c, vals in zip(cat, oh.categories_) for v in vals]


def scores(y, pred):
    err = np.abs(y - pred)
    return {"mae": mean_absolute_error(y, pred), "rmse": float(np.sqrt(mean_squared_error(y, pred))),
            "r2": r2_score(y, pred) if len(y) > 1 else float("nan"),
            f"within_{WITHIN_MIN}min_pct": float((err <= WITHIN_MIN).mean() * 100)}


def baseline(train, test):
    """기준선: 학습 데이터의 시각별 중앙값 (지금 계산기가 쓰는 방식과 같은 발상). 없는 시각은 전체 중앙값."""
    by_h = train.groupby("hour")[TARGET].median()
    return test["hour"].map(by_h).fillna(train[TARGET].median()).values


def evaluate(kind, train, test, num, cat):
    pipe = make_pipe(kind, num, cat).fit(train[num + cat], train[TARGET])
    pred = pipe.predict(test[num + cat])
    return pipe, scores(test[TARGET].values, pred), pred


def importance_table(pipe, num, cat):
    imp = pd.DataFrame({"column": names(pipe, num, cat), "importance": pipe.named_steps["model"].feature_importances_})
    imp["feature"] = [c if c in num else c.split("=", 1)[0] for c in imp["column"]]
    g = imp.groupby("feature", as_index=False)["importance"].sum().sort_values("importance", ascending=False)
    g["importance_share_pct"] = (g["importance"] / g["importance"].sum() * 100).round(1)
    g["feature_ko"] = g["feature"].map(FEATURE_KO)
    return g[["feature", "feature_ko", "importance_share_pct"]].reset_index(drop=True)


def coef_table(pipe, num, cat):
    """수치 feature는 표준화했으므로 계수 = '1 표준편차 늘 때 소요시간이 몇 분 변하나'. 범주는 해당 범주일 때의 가감(분)."""
    t = pd.DataFrame({"column": names(pipe, num, cat), "coef_min": pipe.named_steps["model"].coef_})
    t["feature_ko"] = [FEATURE_KO.get(c if c in num else c.split("=", 1)[0], c) for c in t["column"]]
    t["abs"] = t["coef_min"].abs()
    t["weight_share_pct"] = (t["abs"] / t["abs"].sum() * 100).round(1)
    t["coef_min"] = t["coef_min"].round(2)
    return t.sort_values("abs", ascending=False).drop(columns="abs").reset_index(drop=True)


def target_relation(df):
    """feature별 타겟 영향: 수치는 상관계수, 범주는 구간별 평균·중앙값."""
    corr = pd.DataFrame({"feature": BEFORE_NUM,
                         "feature_ko": [FEATURE_KO[c] for c in BEFORE_NUM],
                         "corr_with_proc_min": [round(df[c].corr(df[TARGET]), 3) if df[c].nunique() > 1 else None
                                                for c in BEFORE_NUM]})
    corr = corr.sort_values("corr_with_proc_min", key=lambda s: s.abs(), ascending=False)
    rows = []
    for c in ("time_band", "dow_name", "hour"):
        g = df.groupby(c)[TARGET].agg(n="size", mean_min="mean", median_min="median",
                                      p80_min=lambda s: s.quantile(0.8)).round(1).reset_index()
        g.insert(0, "feature", c)
        rows.append(g.rename(columns={c: "value"}))
    return corr, pd.concat(rows, ignore_index=True)


def adjust_features(train, imp_before, kind):
    """모델별 feature 조정 (학습 데이터로만 결정). 지연 모델과 같은 규칙.
    - 공통: 상수 제거 → 상관 0.8 초과 쌍 중 중요도 낮은 쪽 제외 → 조정 전 RF 중요도 2% 미만 제외
    - 선형 회귀만: 시각·요일을 범주로 (아침·저녁에 높고 낮에 낮은 식의 굽은 관계를 직선으로 못 잡음)
    - 랜덤포레스트: 원래 값 유지"""
    log, num, cat = [], list(BEFORE_NUM), list(BEFORE_CAT)
    if kind == "lr":
        num = [c for c in num if c not in ("hour", "minute_of_day", "dow")]
        cat += ["time_band", "dow_name"]
        log.append("측정 시각(hour, minute_of_day) → 시간대 구간(time_band) 범주로 변환 (시각과 소요시간이 직선 관계가 아님)")
        log.append("요일 숫자(dow) → 요일 범주(dow_name)로 변환")
    else:
        log.append("시각·요일은 원래 값 유지 (트리가 구간을 스스로 나눔)")
    for c in list(num):
        if train[c].nunique(dropna=True) <= 1:
            num.remove(c)
            log.append(f"{c}: 학습 데이터에서 값이 하나뿐(상수) → 제외")
    share = dict(zip(imp_before["feature"], imp_before["importance_share_pct"]))
    corr = train[num].corr().abs()
    for i, a in enumerate(list(num)):
        for b in list(num)[i + 1:]:
            if a in num and b in num and corr.loc[a, b] > 0.8:
                drop = a if share.get(a, 0) < share.get(b, 0) else b
                num.remove(drop)
                log.append(f"{a} ↔ {b} 상관 {corr.loc[a, b]:.2f} > 0.8 → 중요도 낮은 {drop} 제외")
    for c in list(num):
        if share.get(c, 0) < 2.0:
            num.remove(c)
            log.append(f"{c}: 조정 전 RF 중요도 {share.get(c, 0):.1f}% < 2% → 제외")
    return num, cat, log


def to_orange_tab(df, path, num, cat):
    cols = META + num + cat + [TARGET]
    types = ["string"] * len(META) + ["continuous"] * len(num) + ["discrete"] * len(cat) + ["continuous"]
    flags = ["meta"] * len(META) + [""] * (len(num) + len(cat)) + ["class"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\t".join(cols) + "\n" + "\t".join(types) + "\n" + "\t".join(flags) + "\n")
        df[cols].round(2).to_csv(f, sep="\t", header=False, index=False, na_rep="?")


def scatter(y, preds, path):
    fig, ax = plt.subplots(figsize=(5.2, 5))
    hi = max(float(np.max(y)), *(float(np.max(p)) for p in preds.values())) * 1.05
    for (name, p), color in zip(preds.items(), ("#2a78d6", "#eb6834")):
        ax.scatter(y, p, s=22, alpha=0.75, color=color, label=name, edgecolor="white", linewidth=0.5)
    ax.plot([0, hi], [0, hi], color="#898781", linewidth=1, linestyle="--")
    ax.set_xlim(0, hi), ax.set_ylim(0, hi)
    ax.set_xlabel("실제 소요시간(분)"), ax.set_ylabel("예측 소요시간(분)")
    ax.set_title("테스트 구간: 실제 vs 예측 (점선 = 완벽한 예측)", fontsize=10)
    ax.legend(fontsize=8, frameon=False)
    fig.tight_layout(), fig.savefig(path, dpi=150), plt.close(fig)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    df = build()
    df.to_csv(PROCESSED, index=False, encoding="utf-8")
    print(f"소요시간 측정 {len(df)}건 ({df['date'].min()} ~ {df['date'].max()}, {df['date'].nunique()}일)")
    if len(df) < MIN_ROWS or df["date"].nunique() < 4:
        print(f"표본이 {MIN_ROWS}건·4일 미만이라 모델을 돌리지 않음")
        return
    train, test, dates, test_dates = split_by_date(df)
    y = test[TARGET].values

    rows, logs, adj, preds = [], {}, {}, {}
    base = scores(y, baseline(train, test))
    rows.append({"단계": "기준선", "모델": "시각별 중앙값", "feature 수": 1, **base})
    pipes = {}
    for kind, name in (("lr", "선형 회귀(Ridge)"), ("rf", "랜덤포레스트")):
        pipes[kind], r, _ = evaluate(kind, train, test, BEFORE_NUM, BEFORE_CAT)
        rows.append({"단계": "조정 전", "모델": name, "feature 수": len(BEFORE_NUM), **r})
    imp_before = importance_table(pipes["rf"], BEFORE_NUM, BEFORE_CAT)
    after = {}
    for kind, name in (("lr", "선형 회귀(Ridge)"), ("rf", "랜덤포레스트")):
        num, cat, logs[kind] = adjust_features(train, imp_before, kind)
        adj[kind] = (num, cat)
        after[kind], r, preds[name] = evaluate(kind, train, test, num, cat)
        rows.append({"단계": "조정 후", "모델": name, "feature 수": len(num) + len(cat), **r})
    metrics = pd.DataFrame(rows).round(3)
    imp_after = importance_table(after["rf"], *adj["rf"])
    coef_after = coef_table(after["lr"], *adj["lr"])
    corr, groups = target_relation(train)

    metrics.to_csv(OUT / "metrics_comparison.csv", index=False, encoding="utf-8")
    imp_before.to_csv(OUT / "rf_importance_before.csv", index=False, encoding="utf-8")
    imp_after.to_csv(OUT / "rf_importance_after.csv", index=False, encoding="utf-8")
    coef_after.to_csv(OUT / "lr_coefficients_after.csv", index=False, encoding="utf-8")
    corr.to_csv(OUT / "feature_target_corr.csv", index=False, encoding="utf-8")
    groups.to_csv(OUT / "feature_target_groups.csv", index=False, encoding="utf-8")
    (OUT / "feature_adjustment_log.txt").write_text(
        "\n\n".join(f"[{'선형 회귀' if k == 'lr' else '랜덤포레스트'}]\n" + "\n".join(f"- {x}" for x in v)
                    for k, v in logs.items()) + "\n", encoding="utf-8")
    bar(imp_before, "importance_share_pct", "feature_ko", "랜덤포레스트 feature 중요도 (조정 전, %)", OUT / "rf_importance_before.png")
    bar(imp_after, "importance_share_pct", "feature_ko", "랜덤포레스트 feature 중요도 (조정 후, %)", OUT / "rf_importance_after.png")
    bar(coef_after.assign(label=coef_after["column"], a=coef_after["coef_min"].abs()), "a", "label",
        "선형 회귀 가중치 크기 (조정 후, 분)", OUT / "lr_coefficients_after.png")
    scatter(y, preds, OUT / "pred_vs_actual.png")
    hh = groups[groups.feature == "hour"]
    fig, ax = plt.subplots(figsize=(7, 3.2))
    ax.bar(hh["value"].astype(int), hh["median_min"], color="#2a78d6", label="중앙값")
    ax.plot(hh["value"].astype(int), hh["p80_min"], color="#eb6834", marker="o", label="80% 분위수")
    ax.set_xlabel("시각"), ax.set_ylabel("분"), ax.set_title("시각별 소요시간 (학습 데이터)", fontsize=10)
    ax.legend(fontsize=8, frameon=False), fig.tight_layout(), fig.savefig(OUT / "proc_by_hour.png", dpi=150), plt.close(fig)

    for kind in ("lr", "rf"):
        num, cat = adj[kind]
        to_orange_tab(train, ORANGE / f"process_train_{kind}.tab", num, cat)
        to_orange_tab(test, ORANGE / f"process_test_{kind}.tab", num, cat)
    to_orange_tab(df, ORANGE / "process_all.tab", BEFORE_NUM, ["time_band", "dow_name"])

    info = {"generated_at": now_kst().isoformat(timespec="seconds"), "rows": len(df),
            "period": [df["date"].min(), df["date"].max()], "days": int(df["date"].nunique()),
            "train": f"{len(train)}건 ({dates[0]} ~ {sorted(set(dates) - set(test_dates))[-1]})",
            "test": f"{len(test)}건 ({test_dates[0]} ~ {test_dates[-1]})",
            "target": {"mean": round(df[TARGET].mean(), 1), "median": round(df[TARGET].median(), 1),
                       "p80": round(df[TARGET].quantile(0.8), 1), "max": round(df[TARGET].max(), 1)},
            "features_before": BEFORE_NUM, "features_after": {k: v[0] + v[1] for k, v in adj.items()},
            "rows_per_day": df.groupby("date").size().to_dict()}
    (OUT / "run_info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
    write_report(info, metrics, corr, groups, imp_before, imp_after, coef_after, logs)
    print(metrics.to_string(index=False))


def write_report(info, metrics, corr, groups, imp_b, imp_a, coef_a, logs):
    w = f"within_{WITHIN_MIN}min_pct"
    m = metrics.rename(columns={"mae": "MAE(분)", "rmse": "RMSE(분)", "r2": "R²", w: f"{WITHIN_MIN}분 이내(%)"})
    best = metrics.loc[metrics["mae"].idxmin()]
    base = metrics.iloc[0]
    small = info["rows"] < 300
    tb = groups[groups.feature == "time_band"].drop(columns="feature")
    text = f"""# 소요시간 예측 모델 보고서 (초안)

> 생성 {info['generated_at']} · **{'임시 수치: 표본이 적어 결론을 내리기 이르다. 12월 최종 실행 값으로 교체할 것' if small else '최종 실행'}**

## 1. 모델링 목적
- 국내선 승객이 공항에 도착해 탑승구까지 가는 데 걸리는 시간(체크인→신분확인→보안검색→탑승)을 **며칠 전에 알 수 있는 정보만으로** 예측한다.
- 쓰임: ① 승객용 계산기의 권장 도착 시각 ② 공사의 시간대별 창구·검색대 인력 배치.

## 2. 데이터
- 한국공항공사 공항 소요시간 정보(15분 간격 수집), 김해공항 국내선, 운영 중 측정값 {info['rows']}건 ({info['period'][0]} ~ {info['period'][1]}, {info['days']}일).
- 타겟 `proc_min` = 1~3구간 합(분). 평균 {info['target']['mean']}분, 중앙값 {info['target']['median']}분, 80% 분위수 {info['target']['p80']}분, 최대 {info['target']['max']}분.
- 학습 {info['train']} / 테스트 {info['test']} (날짜 순서 분할).
- 날짜별 측정 건수: {', '.join(f"{k[5:]} {v}건" for k, v in info['rows_per_day'].items())}. 12/1부터 15분 간격이 끊기지 않아 건수가 늘었다.
- 3구간 값은 120초로 고정돼 있다(확인 필요). 국제선은 제공되지 않는다.

## 3. feature 추출
운항·측정 전에 알 수 있는 값만 사용했다.

{md_table(pd.DataFrame({'feature': BEFORE_NUM, '설명': [FEATURE_KO[c] for c in BEFORE_NUM]}))}

제외한 값: 같은 시점의 혼잡도 레벨·구간별 소요시간(누수), 직전 측정값(며칠 전에는 알 수 없음).

## 4. feature별 타겟 영향
### 수치 feature와 소요시간의 상관 (학습 데이터)
{md_table(corr)}

### 시간대 구간별 소요시간 (학습 데이터, 분)
{md_table(tb)}

![시각별 소요시간](proc_by_hour.png)

## 5. feature 조정
{chr(10).join(f"**{'선형 회귀' if k == 'lr' else '랜덤포레스트'}**" + chr(10) + chr(10).join(f"- {x}" for x in v) + chr(10) for k, v in logs.items())}
## 6. 성능 비교 (테스트 구간)
{md_table(m)}

- MAE = 예측이 실제와 평균 몇 분 차이 나는가. 기준선(시각별 중앙값)은 {base['mae']:.1f}분.
- 가장 낮은 MAE: {best['단계']} {best['모델']} {best['mae']:.1f}분 (기준선 대비 {base['mae'] - best['mae']:+.1f}분 개선).

![실제 vs 예측](pred_vs_actual.png)

## 7. 가중치와 중요도 (조정 후)
### 선형 회귀 계수 (분)
수치 feature는 표준화했으므로 계수는 "1 표준편차 늘 때 소요시간이 몇 분 변하나"이다.

{md_table(coef_a.head(12))}

### 랜덤포레스트 중요도 (%)
{md_table(imp_a)}

![중요도](rf_importance_after.png)

## 8. 결론
`docs/final_report.md` 3-5, 3-6(Q5) 참고.
- 조직이 할 일: (작성 예정) 소요시간이 길어지는 시간대·조건에 맞춘 창구 증원 기준.
- 계산기 반영: 모델 MAE가 기준선보다 뚜렷이 낮으면 시각별 분위수 대신 모델 예측값 + 여유 시간으로 교체한다.

## 9. 한계
- 수집 기간이 짧고(운영 중 값은 2026-11-24 18:30부터), 11월은 수집이 드문드문해 날짜별 건수가 고르지 않다.
- 국내선만 제공된다. 값의 측정 방식(센서·표본)은 명세에 설명이 없다(확인 필요).
- "{WITHIN_MIN}분 이내" 기준은 임의로 정했다(확인 필요).
"""
    (OUT / "process_report.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
