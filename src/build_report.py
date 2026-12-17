"""Phase 6: 최종 보고서와 핵심 수치 요약을 결과 파일에서 자동으로 만든다.

입력: data/processed/departures.csv, outputs/model/*, outputs/process_model/*, outputs/chain/{summary,alert}.json, web/data/{summary,business}.json
출력: docs/final_report.md (제출 형식: 가상 직군 / 모델링 목적 / 분석 보고서 / 데이터 출처)
     docs/key_numbers.md  (핵심 수치 요약, README에서 링크)

숫자는 전부 결과 파일에서 읽는다. 결론 문장도 숫자에 따라 갈리는 부분은 조건으로 나눠 두었지만,
데이터를 다시 돌린 뒤에는 "3-6 분석 질문" 문장이 여전히 맞는지 사람이 한 번 읽고 확인할 것.

실행 순서: preprocess.py → model.py → process_model.py → chain_delay.py → alert_check.py → build_web_data.py → build_report.py  (한 번에: run_all.py)
"""
import json

import pandas as pd

import config as C
from common import DATA, ROOT, now_kst
from model import TARGET, md_table, outlier_days, split_by_date

OC = ROOT / "outputs" / "chain"
OM, OP, DOCS = ROOT / "outputs" / "model", ROOT / "outputs" / "process_model", ROOT / "docs"
KO = {"threshold": "판정 기준값", "precision": "정밀도", "recall": "재현율", "f1": "F1", "pr_auc": "PR-AUC",
      "column": "항목(범주=값)", "coef": "계수", "note": "비고", "feature_ko": "feature",
      "importance_share_pct": "중요도(%)", "coef_min": "계수(분)", "weight_share_pct": "가중치 비중(%)"}
MIN_N = 80           # 표에 싣는 최소 편수 (이보다 적으면 비율이 크게 흔들림)
PAX_FLAT_PP = 3.0    # 탑승객 4분위 간 지연율 차이가 이보다 작으면 "관계가 뚜렷하지 않다"고 씀 (임의 기준)
# 한 줄이 너무 길면 Python 3.9가 한글 중간을 잘라 읽어 SyntaxError가 나므로 긴 문장은 따로 둔다
SEG3_NOTE = ("3구간은 모든 시각에 같은 값이고 다른 공항도 공항마다 한 값으로 고정돼 있어"
             "(김포·대구·청주 3분, 제주 5분) 실측이 아니라 공항별 고정값으로 본다")
PROC_GAIN_MIN = 1.0  # 소요시간 모델이 기준선보다 MAE를 이만큼(분) 이상 줄여야 "모델이 낫다"고 씀 (임의 기준)


def pct(x, d=1):
    return f"{x * 100:.{d}f}%"


def rate_table(dep, normal, col, label, min_n=MIN_N, order=None, sort=True):
    g = dep.groupby(col, observed=True)[TARGET].agg(n="size", d="sum", r="mean")
    g2 = normal.groupby(col, observed=True)[TARGET].mean().rename("r2")
    g = g.join(g2)[lambda t: t.n >= min_n]
    if order:
        g = g.reindex([o for o in order if o in g.index])
    elif sort:
        g = g.sort_values("r", ascending=False)
    return pd.DataFrame({label: g.index.astype(str), "편수": g.n.values, "지연 편수": g.d.astype(int).values,
                         "지연율": [pct(v) for v in g.r], "이상일 제외 지연율": [pct(v) for v in g.r2]}), g


def chain_section(ch):
    """연쇄 지연(Q6) 문단·결론 문장. 숫자는 outputs/chain/summary.json에서만 가져온다."""
    a, fo, ho, lim = ch["all"], ch["foreign"], ch["home"], ch["late_arr_min"]
    tab = pd.DataFrame([{"앞 도착편": x["label"], "짝 수": x["n"], "출발 지연율": f"{x['rate']}%", "외국 항공사": f"{y['rate']}% ({y['n']}편)", "국내 항공사": f"{z['rate']}% ({z['n']}편)"}
                        for x, y, z in zip(a["bins"], fo["bins"], ho["bins"])])
    air = pd.DataFrame([{"항공사": x["name"], "짝 수": x["pairs"], "제때 온 날 지연율": f"{x['ok']['rate']}% ({x['ok']['n']}편)",
                         f"{lim}분 넘게 늦게 온 날 지연율": f"{x['late']['rate']}% ({x['late']['n']}편)"} for x in ch["airlines"]])
    sf, n = a["same_flight"], ch["night"]
    share = a["late"]["delayed"] / (a["late"]["delayed"] + a["ok"]["delayed"]) * 100
    strong = bool(sf) and sf["late_rate"] - sf["expected_rate"] >= 10
    same = (f"- 원래 잘 늦는 편이어서 생긴 차이인지 보려고 같은 편명끼리 비교했다. 늦은 도착이 있던 {sf['late_days']}편의 출발 지연율은 {sf['late_rate']}%이고, "
            f"같은 편명이 제때 도착한 날 기준으로는 {sf['expected_rate']}%였다. {'편명·노선 차이를 줄여도 관계가 남는다.' if strong else '편명·노선 차이를 줄이면 관계가 뚜렷하지 않다.'}\n") if sf else ""
    pv = lambda v: "-" if v is None else "p < 0.001" if v < 0.001 else f"p = {v:.3f}"  # noqa: E731
    tests = [(nm, ch[k]["test"]) for nm, k in (("전체", "all"), ("외국 항공사", "foreign"), ("국내 항공사", "home"), ("이상일 제외", "all_excl_outlier")) if ch[k]["test"]]
    test_tab = pd.DataFrame([{"대상": nm, "지연율 차이": f"{t['diff']}%p", "95% 신뢰구간": f"{t['ci'][0]} ~ {t['ci'][1]}%p",
                              "카이제곱 검정": pv(t["chi2_p"]), "편명별 층화 검정(CMH)": pv(t["cmh_p"])} for nm, t in tests])
    t0 = a["test"]
    sig = bool(t0) and t0["ci"][0] > 0 and t0["chi2_p"] < 0.05 and (t0["cmh_p"] is None or t0["cmh_p"] < 0.05)
    sig_note = ", 통계적으로 유의" if sig else ""
    caught = a["late"]["delayed"] / a["late"]["n"] * 100
    text = f"""**Q6. 앞 비행기가 늦게 오면 다음 출발도 늦어지는가? (연쇄 지연)**
- 같은 항공사가 같은 도시에서 온 도착편과, {ch['gap'][0]}~{ch['gap'][1]}분 뒤 그 도시로 돌아가는 출발편을 한 비행기의 왕복으로 추정해 짝지었다. 전체 출발 {ch['departures']:,}편 중 {a['pairs']:,}편({a['pairs'] / ch['departures'] * 100:.0f}%)이 짝지어졌다.
- 앞 도착편이 {lim}분 넘게 늦은 {a['late']['n']}편은 **{a['late']['rate']}%**가 지연 출발했고, 그렇지 않은 {a['ok']['n']:,}편은 **{a['ok']['rate']}%**였다. 짝지은 편의 지연 중 {share:.0f}%가 늦은 도착 뒤에 나왔다.

{md_table(tab)}

![앞 도착편 지연과 출발 지연율](../outputs/chain/dep_delay_by_arrival_delay.png)

{same}- 항공사별로 보면 다음과 같다(짝 {ch['min_pairs']}편 이상, 늦은 도착 {ch['min_late']}편 이상). 늦은 도착 수가 적은 항공사는 비율이 크게 흔들린다.

{md_table(air)}

- 통계 검정: 늦은 도착이 있던 편과 없던 편의 출발 지연율 차이는 {"통계적으로 유의하다(유의수준 5%)" if sig else "통계적으로 유의하다고 보기 어렵다"}.

{md_table(test_tab)}

- 검정 방법: 카이제곱 검정은 두 집단의 지연율이 같은지 본다. CMH 검정은 편명별로 나눠 비교해 원래 잘 늦는 편의 영향을 줄인다. 신뢰구간은 같은 날 편들이 서로 닮은 점을 고려해 날짜 단위로 5,000번 다시 뽑아 구했다.
- 경보로 썼을 때: 앞 도착이 {lim}분 넘게 늦은 편에 '지연 주의'를 붙이면 {caught:.0f}%가 맞고, 짝지은 편의 지연 중 {share:.0f}%를 잡는다. 같은 데이터로 계산한 값이라, 새 기간에서도 맞는지는 아래 '당일 경보 검증'에서 따로 확인했다.
- 해석: 관련이 크다는 뜻이지 원인을 증명한 것은 아니다. 날씨나 공항 혼잡이 도착과 출발을 함께 늦췄을 수 있다. 짝지어지지 않은 편에는 그대로 적용할 수 없다.
- 이상일을 빼도 {ch['all_excl_outlier']['late']['rate']}% 대 {ch['all_excl_outlier']['ok']['rate']}%로 비슷하다.
- 주의: API에 기체 등록번호가 없어 같은 비행기인지는 추정이다. 외국 항공사는 짝의 {fo['adjacent_pct']}%가 연속된 편명이어서 왕복편으로 볼 근거가 있지만, 국내 항공사는 {ho['adjacent_pct']}%뿐이라 덜 확실하다.
- 밤 지연은 이 방법으로 설명하지 못한다. 21시 이후 출발 {n['departures']}편 중 짝지어진 것은 {n['pairs']}편뿐이다.
"""
    concl = (f"{'지연은 이어진다' if strong else '연쇄 지연은 뚜렷하지 않다'}. 왕복으로 추정한 편에서 앞 도착편이 {lim}분 넘게 늦으면 출발 지연율이 {a['late']['rate']}%, 아니면 {a['ok']['rate']}%였다(Q6{sig_note}). "
             "단, 짝은 기체 번호 없이 추정한 것이고 밤 지연의 원인은 아직 설명하지 못한다.")
    return text, concl, strong


def alert_section(al, strong):
    """당일 경보 검증 문단·결론 문장. 숫자는 outputs/chain/alert.json에서만 가져온다."""
    r, m, pv, lim = al["rule"], al["model"], al["prev"], al["late_arr_min"]
    md = lambda d: f"{int(d[5:7])}/{int(d[8:])}"  # noqa: E731
    per = f"{md(al['test'][0])}~{md(al['test'][1])}"
    rt = pd.DataFrame([{"경보 시점": lb, "경보": f"{r[k]['alerts']}편", "실제 지연": f"{r[k]['hit']}편", "정확도": f"{r[k]['precision']}%", "찾아낸 지연": f"{r[k]['recall']}%"}
                       for lb, k in (("출발 60분 전", "60"), ("출발 30분 전", "30"), ("도착 지연을 모두 알 때 (참고)", "final"))])
    mt = pd.DataFrame([{"모델에 넣은 정보": lb, "F1": f"{m[k]['f1']:.3f}", "정밀도": f"{m[k]['precision']}%", "재현율": f"{m[k]['recall']}%", "지연 예측": f"{m[k]['alerts']}편", "적중": f"{m[k]['hit']}편"}
                       for lb, k in (("기존 (운항 전 정보)", "base"), ("기존 + 60분 전 앞 비행기 상황", "60"), ("기존 + 30분 전 앞 비행기 상황", "30"))])
    ci = {k: m[k]["f1_diff_ci"] for k in ("60", "30")}
    useful = r["30"]["precision"] >= 2 * al["pair_rate"] and ci["30"][0] > 0
    word = lambda c: "늘었다" if c[0] > 0 else "줄었다" if c[1] < 0 else "차이가 뚜렷하지 않다"  # noqa: E731
    u = m["unpaired_f1"]
    text = f"""**당일 경보 검증** (모델 학습에 쓰지 않은 {per}, 출발 {al['n']:,}편)
- 위의 정확도는 관계를 찾은 데이터로 계산한 값이다. 그래서 테스트 기간만 떼어, 그 시점에 실제로 알 수 있던 정보(앞 비행기가 착륙했으면 도착 지연, 아직이면 예정보다 지난 시간)로 다시 확인했다.
- 규칙: 앞 도착편이 {lim}분 넘게 늦으면 경보. 짝지어진 {al['pairs']}편(지연 {al['pair_delayed']}편, 평균 지연율 {al['pair_rate']}%)에서 본 결과다.

{md_table(rt)}

- 모델: 조정 전 랜덤포레스트에 앞 비행기 상황을 넣고 전체 {al['n']:,}편으로 비교했다.

{md_table(mt)}

- F1 변화의 95% 신뢰구간(날짜 단위 재추출)은 30분 전이 {ci['30'][0]:+.3f} ~ {ci['30'][1]:+.3f}로 {word(ci['30'])}. 60분 전은 {ci['60'][0]:+.3f} ~ {ci['60'][1]:+.3f}로 {word(ci['60'])}. 앞선 기간({md(pv['test'][0])}~{md(pv['test'][1])})으로 같은 비교를 하면 F1은 기존 {pv['model']['base']['f1']:.3f}, 60분 전 {pv['model']['60']['f1']:.3f}, 30분 전 {pv['model']['30']['f1']:.3f}이다.
- 짝지어지지 않은 편의 F1은 {u['base']:.3f} → {u['30']:.3f}으로 {"나아지지 않았다" if u['30'] - u['base'] < 0.03 else "함께 올랐다"}. 이 경보는 짝을 찾은 편에만 쓸 수 있다.
- 한계: {lim}분 규칙은 12/13까지의 자료를 본 뒤 정했으므로, 규칙에 대해서는 완전히 새로운 기간의 검증이 아니다. 또 실제 착륙 시각으로 계산했다. 비행 중에 바뀌는 도착 예정 시각은 수집하지 않아, 그 정보를 쓰면 더 일찍 경보할 수 있는지는 확인하지 못했다.
"""
    use = ("출발 60분 전에는 앞 비행기가 아직 도착하지 않은 경우가 많아 대부분 놓치고, 30분 전쯤에야 쓸 만하다. 그래서 승객이 집을 나서기 전 안내가 아니라 탑승구 안내와 지상 조업 조정에 쓴다"
           if useful and r["60"]["recall"] < 20 else
           "출발 30분 전 경보는 쓸 만하다. 탑승구 안내와 지상 조업 조정에 쓴다" if useful else "새 기간에서는 효과가 뚜렷하지 않아 참고용으로만 쓴다")
    text += f"- → 공사: {'도착편이 ' + str(lim) + '분 넘게 늦어지면 이어지는 출발편을 ' + chr(39) + '지연 주의' + chr(39) + '로 표시한다. ' if strong else ''}{use}.\n"
    concl = (f"당일 경보는 {'출발 30분 전부터 쓸 만하다' if useful else '효과가 뚜렷하지 않다'}. 모델 학습에 쓰지 않은 기간에서 30분 전 경보의 {r['30']['precision']}%가 맞았고(60분 전 {r['60']['precision']}%), "
             f"예측 모델에 30분 전 앞 비행기 상황을 넣으면 F1이 {m['base']['f1']:.3f}에서 {m['30']['f1']:.3f}로 바뀐다. 짝을 찾은 편에만 해당한다.")
    return text, concl


def main():
    chain_text, chain_concl, chain_strong = chain_section(json.loads((OC / "summary.json").read_text(encoding="utf-8")))
    alert_text, alert_concl = alert_section(json.loads((OC / "alert.json").read_text(encoding="utf-8")), chain_strong)
    chain_text += "\n" + alert_text
    dep = pd.read_csv(DATA / "processed" / "departures.csv")
    odays, cut = outlier_days(dep)
    normal = dep[~dep.date.isin(odays)]
    base, base_n = dep[TARGET].mean(), normal[TARGET].mean()
    train, test, dates, test_dates = split_by_date(dep)
    s = json.loads((ROOT / "web" / "data" / "summary.json").read_text(encoding="utf-8"))

    # 원본 수집 규모 (수집 파일을 그대로 센다)
    def raw(path, col, label, note, cut=10):
        d = pd.read_csv(DATA / path, dtype=str, usecols=lambda c: c in (col, "IATA_APCD", "stnId"), low_memory=False)
        v = d[col].str.replace("-", "").str[:8]
        fmt = lambda x: f"{x[:4]}-{x[4:6]}-{x[6:8]}"  # noqa: E731
        return {"데이터": label, "행 수": f"{len(d):,}", "기간": f"{fmt(v.min())} ~ {fmt(v.max())}", "비고": note}, len(d)
    raw_spec = [
        ("flights.csv", "scheduledatetime", "운항편 (출발+도착)", "한국공항공사 운항정보, 하루 2회 누적"),
        ("passengers.csv", "SDT", "시간대별 예상 탑승객", "한국공항공사, 최근 1년"),
        ("weather.csv", "tm", "날씨 (시간별)", "기상청 ASOS 관측소 2곳(김해 253, 부산 159)"),
        ("realtime/process_time.csv", "collected_at_kst", "공항 내 소요시간", "15분 간격, 5개 공항"),
        ("realtime/congestion.csv", "collected_at_kst", "혼잡도", "15분 간격, 5개 공항"),
    ]
    raw_rows, raw_total = [], 0
    for path, col, label, note in raw_spec:
        row, n = raw(path, col, label, note)
        raw_rows.append(row); raw_total += n
    n_sched = len(pd.read_csv(DATA / "schedule.csv", dtype=str))
    raw_rows.append({"데이터": "운항 스케줄", "행 수": f"{n_sched:,}", "기간": "현재 시즌", "비고": "한국공항공사, 노선·요일별"})
    raw_total += n_sched
    raw_rows.append({"데이터": "**합계**", "행 수": f"**{raw_total:,}**", "기간": "", "비고": ""})
    biz = json.loads((ROOT / "web" / "data" / "business.json").read_text(encoding="utf-8"))
    sf = json.loads((ROOT / "web" / "data" / "dashboard.json").read_text(encoding="utf-8"))["staffing"]
    ip = json.loads((ROOT / "web" / "data" / "dashboard.json").read_text(encoding="utf-8"))["intl_priority"]
    ip_tab = pd.DataFrame([{"순위": x["rank"], "시각대": f"{x['hour']:02d}시", "국제선 예상 탑승객(명)": int(x["intl"]),
                            "하루 중 비중(%)": x["share_pct"], "시각대 평균 대비(배)": x["vs_avg"], "국내선(명, 비교)": int(x["dom"])}
                           for x in ip["hours"][:6]])
    wt = json.loads((ROOT / "web" / "data" / "dashboard.json").read_text(encoding="utf-8"))["weather_types"]
    t_wt = pd.DataFrame([{"날씨": x["state"], "일수": x["days"], "편수": x["n"], "지연 편수": x["delayed"], "지연율": f"{x['rate']}%"} for x in wt["rows"]])
    snow_note = "" if wt["snow_hours"] else " 눈은 이 기간 김해·부산 관측소에 적설 기록이 없어 비교할 수 없다."
    wt_rest = wt["outlier_rest"]
    fog_part = "은 모두" if wt["fog_rain_n"] == wt["fog_n"] else f" 중 {wt['fog_rain_n']}편은"
    fog_note = f" 다른 날의 안개 {wt['fog_n']}편{fog_part} 비도 함께 와서 안개만의 영향으로 보기 어렵다." if wt_rest and wt["fog_rain_n"] else ""
    rest_note = f" {wt_rest['label']}은 시정이 1km를 넘은 시각에 출발한 {wt_rest['n']}편도 {wt_rest['rate']}%가 지연됐다." if wt_rest else ""
    _od, _ = outlier_days(dep)
    thr_rows = []
    for ln in ("국내", "국제"):
        x = dep[dep["line"] == ln]; y = x[~x["date"].isin(_od)]
        thr_rows.append({"구분": ln, "편수": len(x),
                         **{f"{t}분 초과(%)": f"{(x.delay_min > t).mean() * 100:.1f} ({(y.delay_min > t).mean() * 100:.1f})" for t in (15, 30, 60)}})
    thr_tab = pd.DataFrame(thr_rows)
    sf_n = sf["default_counters"]
    sf_over = sorted([x for x in sf["hours"] if x["increase_pct"] > 0], key=lambda x: -x["increase_pct"])
    sf_tab = pd.DataFrame([{"시각대": f"{x['hour']:02d}시", "80% 분위수(분)": x["p80"], "실측 건수": x["n"],
                            "필요 증원율": f"+{x['increase_pct']:.0f}%",
                            f"추가 창구(현재 {sf_n}개 가정)": f"+{-(-sf_n * x['increase_pct'] // 100):.0f}개",
                            "증원 후 예상(분)": round(x["p80"] * sf_n / (sf_n + -(-sf_n * x["increase_pct"] // 100)), 1)} for x in sf_over])
    sf_ok = ", ".join(f"{x['hour']:02d}시" for x in sf["hours"] if x["increase_pct"] <= 0)
    info = json.loads((OM / "run_info.json").read_text(encoding="utf-8"))
    met = pd.read_csv(OM / "metrics_comparison.csv")
    sens = pd.read_csv(OM / "metrics_excl_outlier_days.csv") if (OM / "metrics_excl_outlier_days.csv").stat().st_size > 5 else pd.DataFrame()
    imp = pd.read_csv(OM / "rf_importance_after.csv")
    coef = pd.read_csv(OM / "lr_coefficients_after.csv")
    logs = (OM / "feature_adjustment_log.txt").read_text(encoding="utf-8").strip()
    pinfo = json.loads((OP / "run_info.json").read_text(encoding="utf-8"))
    pmet = pd.read_csv(OP / "metrics_comparison.csv")
    pimp = pd.read_csv(OP / "rf_importance_after.csv")
    pcoef = pd.read_csv(OP / "lr_coefficients_after.csv")
    plogs = (OP / "feature_adjustment_log.txt").read_text(encoding="utf-8").strip()
    pgrp = pd.read_csv(OP / "feature_target_groups.csv")

    # ── 이상일 설명 ──
    oday_rows = []
    for d in odays:
        x = dep[dep.date == d]
        am = x[x.sched_hour <= 11]
        oday_rows.append({"날짜": d, "출발 편수": len(x), "지연 편수": int(x[TARGET].sum()), "지연율": pct(x[TARGET].mean()),
                          "지연 시간 중앙값(분)": int(x.delay_min.median()), "오전 최저 시정(km)": round(am.vs.min() / 100, 2),
                          "오전 평균 습도(%)": int(am.hm.mean())})
    oshare = dep[dep.date.isin(odays)][TARGET].sum() / max(1, dep[TARGET].sum())

    # ── feature별 타겟 영향 ──
    bands = ["06-08 아침", "09-11 오전", "12-14 점심", "15-17 오후", "18-20 저녁", "21-23 밤"]
    t_band, g_band = rate_table(dep, normal, "time_band", "시간대", order=bands)
    # 요일은 이상일을 빼고 본다: 하루짜리 기상 사건이 그 요일의 특징처럼 보이기 때문. 이상일은 날씨 표에서 따로 다룬다
    t_dow, g_dow = rate_table(normal, normal, "dow_name", "요일", order=list("월화수목금토일"))
    t_dow = t_dow.drop(columns="이상일 제외 지연율")
    wx = [("평소 날", normal)] + [(f"이상일 {x}", dep[dep.date == x]) for x in odays]
    t_wx = pd.DataFrame([{"날": k, "편수": len(x), "지연 편수": int(x[TARGET].sum()), "지연율": pct(x[TARGET].mean())} for k, x in wx])
    t_line, g_line = rate_table(dep, normal, "line", "구분")
    t_air, g_air = rate_table(dep, normal, "airline", "항공사")
    t_rain, g_rain = rate_table(dep, normal, "rain_3h_state", "직전 3시간 강수", order=["없음", "비", "기록결측"])
    vs_lab = ["1km 이하", "1~5km", "5~10km", "10km 초과"]
    dv = dep.assign(vsb=pd.cut(dep.vs, [-1, 100, 500, 1000, 1e9], labels=vs_lab))
    t_vs, g_vs = rate_table(dv, dv[~dv.date.isin(odays)], "vsb", "시정(1시간 전)", min_n=30, order=vs_lab)
    q_lab = ["하위 25%", "25~50%", "50~75%", "상위 25%"]
    dq = dep.assign(pq=pd.qcut(dep.exp_pax_total_hour, 4, labels=q_lab))
    t_pax, g_pax = rate_table(dq, dq[~dq.date.isin(odays)], "pq", "같은 시각대 예상 탑승객", order=q_lab)
    pax_spread = (g_pax.r2.max() - g_pax.r2.min()) * 100
    # 가설은 "탑승객이 많으면 지연도 많다" → 구간 간 차이의 크기만이 아니라 방향(상위 25% − 하위 25%)으로 판단
    pax_top_low = (g_pax.r2["상위 25%"] - g_pax.r2["하위 25%"]) * 100
    pax_supported = pax_top_low >= PAX_FLAT_PP
    h6 = dep[dep.sched_hour == 6][TARGET].agg(["size", "mean"])

    # 시간대 차이가 특정 항공사·노선이 몰린 결과인지 확인 (이상일 제외)
    top_name = g_air.index[0]
    tn = normal[normal.airline == top_name]
    rest = normal[normal.airline != top_name]
    band2 = pd.DataFrame({
        "전체": normal.groupby("time_band")[TARGET].mean(),
        f"{top_name} 제외": rest.groupby("time_band")[TARGET].mean(),
        "국내선": normal[normal.line == "국내"].groupby("time_band")[TARGET].mean(),
        "국제선": normal[normal.line == "국제"].groupby("time_band")[TARGET].mean(),
        f"국제선({top_name} 제외)": rest[rest.line == "국제"].groupby("time_band")[TARGET].mean(),
    }).reindex(bands)
    t_band2 = band2.apply(lambda c: c.map(lambda v: "-" if pd.isna(v) else pct(v))).reset_index().rename(columns={"time_band": "시간대", "index": "시간대"})
    t_band2.insert(1, "편수", normal.groupby("time_band").size().reindex(bands).fillna(0).astype(int).values)
    worst_all = band2["전체"].idxmax()
    comp_effect = (band2.loc[worst_all, "전체"] - band2.loc[worst_all, f"{top_name} 제외"]) >= 0.02
    worst_rest, worst_dom = band2[f"{top_name} 제외"].idxmax(), band2["국내선"].idxmax()
    h6n = normal[normal.sched_hour == 6].groupby("dest")[TARGET].agg(n="size", d="sum", r="mean")
    h6n = h6n[h6n.n >= 20].sort_values("r", ascending=False)
    h6_sentence = ("06시대 출발편은 목적지에 따라 크게 갈린다: " + ", ".join(
        f"{d}행 {int(v.n)}편 중 {int(v.d)}편({pct(v.r)})" for d, v in h6n.iterrows()) + " (이상일 제외).") if len(h6n) >= 2 else ""
    if comp_effect:
        q1_main = (f"시간대만 놓고 보면 {worst_all}이 {pct(band2.loc[worst_all, '전체'])}로 가장 높다(이상일 제외). 그러나 이것은 시간대의 효과가 아니다. "
                   f"{top_name} {len(tn)}편이 모두 {int(tn.sched_hour.min())}~{int(tn.sched_hour.max())}시대 출발이고 지연율이 {pct(tn[TARGET].mean())}다. "
                   f"이 항공사를 빼면 {worst_all}은 {pct(band2.loc[worst_all, f'{top_name} 제외'])}로 내려가고, 가장 높은 시간대는 {worst_rest}({pct(band2[f'{top_name} 제외'].max())})로 바뀐다. "
                   f"국내선만 보면 가장 높은 시간대는 {worst_dom}({pct(band2['국내선'].max())})다.")
        q1_action = (f"아침 지연은 시간대 전체가 아니라 특정 항공사와 특정 편에 몰려 있다. {top_name}의 아침 편과 06시대 지연이 잦은 노선을 대상으로 원인을 확인하고 협의한다. "
                     "원인이 지상 조업인지 활주로 대기인지는 이 데이터로 알 수 없다.")
        c1_factor = f"지연은 **항공사·노선**에 따라 가장 크게 갈린다. 시간대별 차이는 대부분 특정 항공사({top_name})와 특정 편이 몰린 결과다"
        c5_first = f"① 지연이 몰린 항공사·편({top_name} 아침 편, 06시대 지연 노선)의 원인 확인과 협의"
    else:
        q1_main = f"이상일을 빼고 보면 {worst_all}이 {pct(band2['전체'].max())}로 가장 높고 {band2['전체'].idxmin()}이 {pct(band2['전체'].min())}로 가장 낮다."
        q1_action = "지연율이 높은 시간대의 지연 원인을 항공사·노선별로 나눠 확인한다."
        c1_factor = "지연은 **시간대·항공사**에 따라 갈린다"
        c5_first = "① 지연율이 높은 시간대의 원인 확인"

    # 저시정 표본에서 이상일이 차지하는 몫
    lv = dep[dep.vs <= 100]
    lv_out, lv_norm = lv[lv.date.isin(odays)], lv[~lv.date.isin(odays)]

    # 지연 모델 기준선: 학습 구간의 항공사×국내/국제 지연율만으로 고르기 (모델과 같은 학습 구간, 평활 상수 20은 임의 기준)
    tr_b = train[~train.date.isin(info.get("outlier_days_train_excluded", []))]
    kb, m_s, p0 = ["airline", "line"], 20, tr_b[TARGET].mean()
    gb = tr_b.groupby(kb)[TARGET].agg(["sum", "size"])
    lut = ((gb["sum"] + m_s * p0) / (gb["size"] + m_s)).to_dict()
    sc = lambda df: pd.Series([lut.get(k, p0) for k in zip(df.airline, df.line)], index=df.index)  # noqa: E731
    def prf(y, pred):
        tp, fp, fn = int((pred & (y == 1)).sum()), int((pred & (y == 0)).sum()), int((~pred & (y == 1)).sum())
        p_, r_ = (tp / (tp + fp) if tp + fp else 0), (tp / (tp + fn) if tp + fn else 0)
        return (2 * p_ * r_ / (p_ + r_) if p_ + r_ else 0), p_, r_, tp, tp + fp
    s_tr, s_te = sc(tr_b), sc(test)
    b_thr = max(sorted(set(s_tr.round(4))), key=lambda c: prf(tr_b[TARGET], s_tr >= c)[0])
    b_f1, b_p, b_r, b_tp, b_n = prf(test[TARGET], s_te >= b_thr)

    # ── 모델 성능 ──
    best = met.loc[met.f1.idxmax()]
    test_rate = test[TARGET].mean()
    _, bfp, _, btp = json.loads(best["tn_fp_fn_tp"])
    f1 = met.set_index(["단계", "모델"]).f1
    adj_sentence = " ".join(
        f"{m}는 F1이 {f1[('조정 전', m)]:.3f} → {f1[('조정 후', m)]:.3f}로 "
        + ("올랐다." if f1[("조정 후", m)] - f1[("조정 전", m)] > 0.03 else "내렸다." if f1[("조정 전", m)] - f1[("조정 후", m)] > 0.03 else "거의 같았다.")
        for m in ("로지스틱 회귀", "랜덤포레스트"))
    mshow = met[["단계", "모델", "feature 수", "threshold", "precision", "recall", "f1", "pr_auc"]]
    if len(sens):
        sbest = sens.loc[sens.f1.idxmax()]
        sens_rate = sbest["지연 편수"] / sbest["테스트 편수"]
    pbase, pbest = pmet.iloc[0], pmet.iloc[1:].loc[pmet.iloc[1:].mae.idxmin()]
    pgain = pbase.mae - pbest.mae
    proc_better = pgain >= PROC_GAIN_MIN and pbest.r2 > 0
    pshow = pmet.rename(columns={"mae": "MAE(분)", "rmse": "RMSE(분)", "r2": "R²", "within_5min_pct": "5분 이내(%)"}).round(2)
    pband = pgrp[pgrp.feature == "time_band"].drop(columns="feature").rename(
        columns={"value": "시간대", "n": "측정 건수", "mean_min": "평균(분)", "median_min": "중앙값(분)", "p80_min": "80% 분위수(분)"})
    _pt = pd.read_csv(DATA / "processed" / "process_time.csv")
    pax_proc_corr = _pt["exp_pax_dom_hour"].corr(_pt["proc_min"])
    pb_max = pband.loc[pband["80% 분위수(분)"].idxmax()]

    top_air = g_air.iloc[0]
    worst_band, best_band = g_band.r2.idxmax(), g_band.r2.idxmin()
    rain_x = g_rain.loc["비", "r2"] / g_rain.loc["없음", "r2"] if {"비", "없음"} <= set(g_rain.index) else None
    low_vs = g_vs.loc["1km 이하"] if "1km 이하" in g_vs.index else None

    pax_sentence = (f"예상 탑승객이 많은 시각대라고 지연이 더 잦지는 않다. 4분위별 지연율 차이가 {pax_spread:.1f}%p로 작다(이상일 제외)."
                    if pax_spread < PAX_FLAT_PP else
                    f"예상 탑승객이 많을수록 지연이 잦은 경향은 {'보인다' if pax_supported else '보이지 않는다'}(이상일 제외). "
                    f"지연율은 탑승객이 가장 많은 구간(상위 25%)이 {pct(g_pax.r2['상위 25%'])}, 가장 적은 구간(하위 25%)이 {pct(g_pax.r2['하위 25%'])}이고, 4분위별 차이는 최대 {pax_spread:.1f}%p다.")
    proc_sentence = (f"모델이 기준선보다 MAE를 {pgain:.1f}분 줄였다. 계산기의 국내선 소요시간을 모델 예측값으로 바꿀 수 있다."
                     if proc_better else
                     f"가장 나은 모델({pbest['단계']} {pbest['모델']})의 MAE는 {pbest.mae:.1f}분으로 기준선({pbase.mae:.1f}분)보다 "
                     + (f"{-pgain:.1f}분 크고" if pgain < 0 else f"{pgain:.1f}분 작을 뿐이고") + f" R²가 {pshow.loc[pbest.name, 'R²']:.2f}이다. "
                     "며칠 전에 알 수 있는 정보만으로는 15분 단위 소요시간을 맞히지 못한다. 계산기는 시각별 80% 분위수를 그대로 쓴다.")

    hl = s["highlights"]
    hl_tab = pd.DataFrame([{"무엇을 봤나": x["k"], "결과": f"**{x['v']}**", "설명": x["d"]} for x in hl["items"]]
                          + [{"무엇을 봤나": "지연 예측 모델", "결과": f"**F1 {best['f1']:.3f}**",
                              "설명": f"\"지연\"이라고 한 {bfp + btp}편 중 {btp}편이 실제로 지연. 무작위보다 {best['precision'] / test_rate:.1f}배 잘 고르지만 편마다 정확히 맞히는 수준은 아님"}])
    hl_todo = "\n".join(f"{i}. {x}" for i, x in enumerate(hl["todo"], 1))

    gen = now_kst().strftime("%Y-%m-%d %H:%M")
    thr = C.DELAY_THRESHOLD_MIN
    report = f"""# 김해공항 운항 지연·혼잡 분석 — 최종 보고서

> 자동 생성 {gen} KST · 데이터 {s['period'][0]} ~ {s['period'][1]} ({s['days']}일) · `src/build_report.py`
> 학번·이름: (직접 기입)
> 웹사이트: https://gimhae-airport-analysis.pages.dev
> 웹사이트는 제출 뒤에도 새 데이터로 계속 갱신되므로 이 보고서의 숫자와 다를 수 있다. 보고서는 위 기간의 데이터로 고정한 것이다.

## 핵심 요약
{md_table(hl_tab)}

**그래서 공사가 할 일**

{hl_todo}

## 1. 가상 직군
한국공항공사 김해공항 운영기획부 데이터분석 담당자

## 2. 모델링 목적
- **왜**: 김해공항 승객은 공항에 언제 도착해야 할지 모르고, 공사는 어느 시간대에 인력이 필요한지 판단할 근거가 부족하다.
- **모델 1 — 출발 지연 예측(분류)**: 운항 전에 알 수 있는 정보만으로 출발편의 지연 여부를 예측하고, 어떤 조건이 지연 가능성을 높이는지 가중치로 설명한다.
- **모델 2 — 공항 내 소요시간 예측(회귀)**: 국내선 승객이 체크인부터 탑승까지 걸리는 시간을 며칠 전에 알 수 있는 정보로 예측할 수 있는지 확인하고, 단순 기준선보다 나으면 도착시간 계산기에 쓴다.
- **타겟 정의**: 출발 지연 = 실제 출발 − 예정 출발이 국내 {thr['국내']}분, 국제 {thr['국제']}분을 넘는 편. 운항정보 API의 실제 시각이 이륙 기준으로 추정되어(블록타임 비교, Flightradar24 14건 대조) 게이트 기준인 현행 국토부 기준(15분)은 쓸 수 없다. 이륙 기준이던 국토부 구 기준은 국내 30분·국제 60분이지만, 이 보고서는 국제선도 30분으로 통일했다. 승객이 느끼는 지연은 국내선과 국제선이 다르지 않고, 60분 기준으로는 국제선 지연편이 너무 적어 학습이 어렵기 때문이다. 공식 기준이 아니라 이 분석에서 정한 기준이다.

## 3. 분석 보고서

### 3-1. 데이터 개요

**원본 수집 규모**: 공공 API 6개에서 자동 수집한 원본은 모두 {raw_total:,}행이다.

{md_table(pd.DataFrame(raw_rows))}

이 가운데 분석 기간({s['period'][0]} ~ {s['period'][1]}, {s['days']}일)의 김해 출발 실제 운항편만 추린 것이 지연 모델의 분석 대상이다. 공동운항편(같은 비행기에 붙은 다른 편명)과 결항편, 아직 끝나지 않은 날짜는 뺐다.

**분석 대상**
- 출발 실제 운항편 {s['departures']:,}편(결항 제외), 지연 {int(dep[TARGET].sum()):,}편, **지연율 {pct(base)}** (국내 {s['delay_rate_line']['국내']}%, 국제 {s['delay_rate_line']['국제']}%). 지연 기준은 국내·국제 모두 30분 초과로 같다.
- 출발+도착 전체 {s['flights_total']:,}편, 결항률 {s['cancel_rate']}%.
- 기준을 바꾸면 지연율이 얼마나 달라지나 (괄호 안은 이상일 제외):

{md_table(thr_tab)}

  이 보고서의 타겟은 국내·국제 모두 30분 초과다. 국제선을 구 기준(60분)으로 보면 지연율이 약 1/3로 줄어든다. 15분 초과는 지상 이동 시간만으로도 넘기는 편이 많아 지연 기준으로 쓰지 않았다.
- 참고: 15분 초과 출발 비율은 {s['gate15_ref_rate']}%이지만 이륙 기준이라 국토부 현행 기준(게이트 15분)보다 높게 잡힌다.

**이상일**: 하루 지연율이 평소 범위(일별 지연율의 Q3 + 3×IQR = {pct(cut)})를 넘은 날. 삭제하지 않고 표마다 "이상일 제외" 값을 함께 적었다. 요일 비교에서는 빼고, 날씨 영향(3-3, Q3)에서 따로 다뤘다.

{md_table(pd.DataFrame(oday_rows)) if oday_rows else "해당 기간에 이상일 없음."}

{f"이상일 {len(odays)}일이 전체 지연편의 {pct(oshare)}를 차지한다. 이상일을 빼면 지연율은 {pct(base_n)}이다. 오전 시정이 1km 아래로 떨어지고 습도가 높았던 날이어서 안개로 봤고, 당일 보도에서도 짙은 안개와 낮은 구름으로 김해공항에 저시정 특보가 발효된 것을 확인했다(연합뉴스 2026-12-03, 3-10 참고)." if odays else ""}

### 3-2. Feature 추출
운항·측정 전에 알 수 있는 값만 썼다. 실제·변경 시각, 운항 상태, 지연 분은 결과가 나온 뒤에 정해지는 값(누수)이라 뺐다.

| 묶음 | feature | 출처 |
|---|---|---|
| 일정 | 예정 출발 시각·시간대 구간, 요일, 주말, 공휴일 | 운항정보 |
| 운항 계획 | 국내/국제, 항공사, 목적지, 코드쉐어 판매 편명 수 | 운항정보 |
| 혼잡 예상 | 같은 시각대 예정 출발·도착편 수, 예상 탑승객 수(공사 사전 예상치) | 운항정보, 탑승승객 수 |
| 날씨 | 기온·풍속·시정·습도(출발 1시간 전), 직전 3시간 강수 | 기상청 ASOS 김해시(253) |

소요시간 모델은 측정 시각, 요일, 30·60분 안에 출발 예정인 국내선 편수, 예상 탑승객 수를 썼다. 같은 시점에 측정되는 혼잡도 레벨은 누수라 뺐다.

### 3-3. Feature별 타겟 영향 비율
전체 지연율 {pct(base)}(이상일 제외 {pct(base_n)})와 비교해 읽는다. {MIN_N}편 미만인 값은 뺐다.

**시간대**

{md_table(t_band)}

**요일** (이상일 제외{", " + ", ".join(odays) + "은 아래 날씨 표에서 따로 본다" if odays else ""})

{md_table(t_dow)}

**국내/국제**

{md_table(t_line)}

**항공사**

{md_table(t_air)}

**직전 3시간 강수**

{md_table(t_rain)}

**시정(출발 1시간 전)**

{md_table(t_vs)}

**날씨 종류별 (비·안개)**

{md_table(t_wt)}

안개는 출발 1시간 전 시정 1km 이하로 추정했고, 비와 겹치면 안개로 넣었다. 비는 직전 3시간 강수 기준이다. 기상청 현상번호(비·눈·안개 코드)는 수집하지 않았다.{" 이상일은 안개 행을 따로 두고 다른 행에서는 뺐다." if odays else ""}{rest_note}{fog_note}{snow_note}

{"**기상 이상일과 평소 날** (12/3은 짙은 안개로 저시정 특보가 발효된 날)" + chr(10) + chr(10) + md_table(t_wx) if odays else ""}

**같은 시각대 예상 탑승객 수(4분위)**

{md_table(t_pax)}

![시간대별 지연율](../outputs/model/delay_rate_by_time_band.png)

전체 표: `outputs/model/feature_target_rates.csv`

### 3-4. Feature 조정·가중치
조정은 학습 데이터만 보고 정했고, 모델별로 다르게 했다.

```
{logs}
```

**조정 전·후 성능** (테스트 {info['test']}, 지연 클래스 기준)

{md_table(mshow.rename(columns=KO))}

{f"- 학습 구간의 이상일({', '.join(info['outlier_days_train_excluded'])}, {info['train_excluded_rows']}편 중 지연 {info['train_excluded_delayed']}편)은 학습에서 뺐다. 하루짜리 기상 사건이 그날의 요일·시간대를 지연 조건으로 잘못 학습시키기 때문이다. 테스트 구간은 손대지 않았다." if info.get('outlier_days_train_excluded') else ""}
- 불균형 처리: 지연편에 가중치를 더 주고(`class_weight=balanced`), 판정 기준값을 학습 데이터 교차검증으로 정했다.
- 테스트 구간 지연율은 {pct(test_rate)}다. F1이 가장 높은 것은 {best['단계']} {best['모델']}(F1 {best['f1']:.3f}, 정밀도 {best['precision']:.3f})로, 이 모델이 "지연"이라고 한 {bfp + btp}편 중 {btp}편이 실제로 지연됐다. 모델이 "지연"이라고 한 편은 무작위로 고를 때보다 {best['precision'] / test_rate:.1f}배 자주 실제로 지연됐다.
- Feature 조정 효과: {adj_sentence} 랜덤포레스트는 난수에 따라 F1이 0.02~0.03쯤 흔들리므로 이 정도 차이로는 조정 효과가 있다고 말하기 어렵다.
- 비교 기준선: 학습 구간의 항공사×국내/국제 지연율만으로 고르면 F1 {b_f1:.3f}, 정밀도 {b_p:.3f}({b_n}편 중 {b_tp}편), 재현율 {b_r:.3f}이다.
{f"- 테스트 구간에 이상일({', '.join(info['outlier_days_test'])})이 들어 있다. 이 날을 빼고 같은 모델로 채점하면 다음과 같다." if len(sens) else ""}

{md_table(sens.rename(columns=KO)) if len(sens) else ""}

{f"- 이상일을 빼면 가장 나은 모델은 {sbest['단계']} {sbest['모델']}(F1 {sbest['f1']:.3f}, 재현율 {sbest['recall']:.3f})이고, 정밀도는 그 구간 지연율({pct(sens_rate)})의 {sbest['precision'] / sens_rate:.1f}배다." if len(sens) else ""}

**로지스틱 회귀 가중치** (조정 후, 크기 상위 10. 계수가 양수면 지연 가능성이 커진다)

{md_table(coef.head(10)[['column', 'coef', 'note']].rename(columns=KO))}

**랜덤포레스트 중요도** (조정 후, 합계 100%)

{md_table(imp[['feature_ko', 'importance_share_pct']].rename(columns=KO))}

![회귀 계수](../outputs/model/lr_coefficients_after.png)
![중요도](../outputs/model/rf_importance_after.png)

### 3-5. 두 번째 모델: 공항 내 소요시간 예측
- 데이터: 김해 국내선 운영 중 측정값 {pinfo['rows']}건({pinfo['period'][0]} ~ {pinfo['period'][1]}, {pinfo['days']}일). 타겟은 1~3구간 합(분). 중앙값 {pinfo['target']['median']}분, 80% 분위수 {pinfo['target']['p80']}분, 최대 {pinfo['target']['max']}분.
- 학습 {pinfo['train']} / 테스트 {pinfo['test']}.

**시간대별 소요시간** (학습 데이터)

{md_table(pband)}

**Feature 조정**

```
{plogs}
```

**성능** (기준선 = 학습 데이터의 시각별 중앙값)

{md_table(pshow)}

- {proc_sentence}

**선형 회귀 가중치 상위 8** (분 단위)

{md_table(pcoef.head(8).rename(columns=KO))}

**랜덤포레스트 중요도**

{md_table(pimp[['feature_ko', 'importance_share_pct']].rename(columns=KO))}

![실제 vs 예측](../outputs/process_model/pred_vs_actual.png)

### 3-6. 분석 질문과 "공사는 무엇을 해야 하나"

**Q1. 언제 지연이 많은가?**
- {q1_main}
- {h6_sentence}

{md_table(t_band2)}

- 지연 기준은 국내선과 국제선 모두 30분 초과로 같다. 21시 이후는 전부 국제선이다.
- 요일은 이상일을 빼고 비교했다. {g_dow.r.idxmax()}요일이 {pct(g_dow.r.max())}로 가장 높고 {g_dow.r.idxmin()}요일이 {pct(g_dow.r.min())}로 가장 낮다. 요일마다 {normal.groupby("dow_name").date.nunique().min()}~{normal.groupby("dow_name").date.nunique().max()}일치뿐이라 요일 효과로 단정하기는 어렵다.
- → 공사: {q1_action}

**Q2. 탑승객이 많은 시간대에 지연도 많은가?**
- {pax_sentence}
- → 공사: 탑승객이 많은 시간대라고 지연 대응 인력을 따로 늘릴 근거는 없다. 인력 배치는 지연율이 아니라 터미널 안 소요시간을 기준으로 정한다.

**Q3. 날씨는 얼마나 영향을 주는가?**
{f"- 가장 큰 영향은 안개였다. 짙은 안개가 낀 {', '.join(odays)}에는 {len(dep[dep.date.isin(odays)])}편 중 {int(dep[dep.date.isin(odays)][TARGET].sum())}편({pct(dep[dep.date.isin(odays)][TARGET].mean())})이 지연돼 평소 날({pct(base_n)})의 {dep[dep.date.isin(odays)][TARGET].mean() / base_n:.1f}배였다. 하루 사례여서 안개 낀 날이 모두 이렇다고 볼 수는 없다." if odays else "- 기상 이상일은 없었다."}
- {(f"직전 3시간에 비가 온 편과 비가 없던 편의 지연율은 차이가 없다({rain_x:.1f}배, 이상일 제외)." if 0.9 <= rain_x <= 1.1 else f"직전 3시간에 비가 온 편의 지연율은 비가 없던 편의 {rain_x:.1f}배다(이상일 제외).") if rain_x else "강수 비교 표본이 부족하다."}
- {f"시정 1km 이하에서 출발한 {int(low_vs.n)}편은 {pct(low_vs.r)}가 지연됐다." if low_vs is not None else "시정 1km 이하 표본이 30편 미만이다."} {f"다만 이 중 {len(lv_out)}편(지연 {int(lv_out[TARGET].sum())}편)이 이상일 하루다. 이상일을 빼면 {len(lv_norm)}편 중 {int(lv_norm[TARGET].sum())}편({pct(lv_norm[TARGET].mean())})이고 {lv_norm.date.nunique()}일치뿐이어서, 저시정의 영향은 이 기간 자료로 일반화하기 어렵다. 이상일 {len(odays)}일이 전체 지연의 {pct(oshare)}를 차지했다." if odays and len(lv_norm) else ""}
- → 공사: 저시정 예보가 나오면 전날 저녁에 승객 안내 문자와 계산기 경고를 띄우고, 대기 공간과 안내 인력을 미리 늘린다. 평소의 시간대별 배치와 별도로 "기상 이상일 대응 절차"를 둔다.

**Q4. 어느 항공사·노선이 자주 늦는가?**
- {MIN_N}편 이상 운항한 항공사 중 {g_air.index[0]}이 {pct(top_air.r)}로 가장 높다({int(top_air.n)}편 중 {int(top_air.d)}편). 가장 낮은 곳은 {g_air.index[-1]}({pct(g_air.iloc[-1].r)})이다.
- 로지스틱 회귀에서도 항공사·목적지 범주의 가중치가 가장 크다.
- → 공사: 지연율이 높은 항공사와 주기장·슬롯 배정을 협의하고, 해당 편 탑승구 주변 안내를 강화한다.

**Q5. 공항 안에서는 언제 오래 걸리는가?**
- 소요시간이 가장 긴 시간대는 {pb_max['시간대']}(80% 분위수 {pb_max['80% 분위수(분)']}분)이다.
- {proc_sentence}
- 예상 탑승객 수와 소요시간의 관계는 이 데이터에서 확인되지 않았다(상관계수 {pax_proc_corr:.2f}). 소요시간 측정은 07시~21시대만 있어 06시대는 알 수 없다.
- → 공사: 창구 증원 시각은 예상 탑승객 수가 아니라 시각별 소요시간 80% 분위수가 긴 시간대를 기준으로 잡는다. 승객에게는 시각별 80% 분위수에 여유 시간을 더한 도착 시각을 안내한다.

**인력 배치 기준** (Q5의 권고를 숫자로 옮긴 것)
- 목표: 모든 시각대의 소요시간 80% 분위수를 전체 80% 분위수({sf['target_p80']}분) 이하로 맞춘다. 목표값을 데이터에서 가져와 임의 숫자를 피했다.
- 환산: 소요시간이 운영 창구 수에 반비례한다고 가정한다. 필요 증원율 = 시각대 80% 분위수 ÷ 목표 − 1, 추가 창구 = 올림(현재 창구 수 × 증원율), 추가 인원 = 추가 창구 × 창구당 인원.
- 창구의 뜻: 소요시간 = 1구간(체크인→신분확인) + 2구간(신분확인→보안검색) + 3구간(보안검색→탑승)이다(API 설명 기준). 평균은 1구간 {sf['seg']['a_mean']}분({sf['seg']['a_share_pct']}%), 2구간 {sf['seg']['b_mean']}분({sf['seg']['b_share_pct']}%), 3구간 {sf['seg']['c_mean']}분이다. {SEG3_NOTE}. 소요시간과의 상관은 1구간 {sf['seg']['corr_a']}, 2구간 {sf['seg']['corr_b']}로, 시각대 차이는 거의 전부 1구간에서 생긴다. 따라서 여기서 창구는 1구간의 체크인 카운터·신분확인대를 뜻하고, 보안검색대 증설은 우선순위가 아니다. 1구간 시간이 체크인 대기인지 신분확인 대기인지는 API로 나눌 수 없다. 체크인 카운터는 항공사가 운영하므로 공사가 직접 조정할 수 있는 것은 신분확인대이고, 카운터는 항공사와 협의해야 한다.
- 현재 창구 수와 창구당 인원은 공개 자료가 없다. 아래 표는 창구 {sf_n}개로 가정한 예시이고, 웹 대시보드에서는 시각대마다 현재 창구 수와 추가 창구 수를 따로 넣어 다시 계산할 수 있다. 실측 {sf['min_n']}건 미만 시각대는 뺐고, 목표를 {sf['tol_pct']:.0f}% 미만으로 넘는 시각대는 표본 흔들림으로 보고 증원 대상에서 뺐다(임의 기준).

{md_table(sf_tab) if len(sf_tab) else "목표를 넘는 시각대가 없다."}

- 증원 후 예상 = 시각대 80% 분위수 × 현재 창구 수 ÷ (현재 + 추가). 인원별 소요시간 자료가 없어 학습한 예측 모델이 아니라 반비례 가정으로 계산한 값이다. 웹 대시보드에서 추가 인원을 바꿔 가며 볼 수 있다.
- 증원 대상 아님(목표 이내이거나 초과가 5% 미만): {sf_ok or "없음"}

**국제선 출국장 우선순위** (소요시간 실측이 없어 순위만 제시)
- 하루 출발 예상 탑승객은 국제선 {ip['intl_day']:,.0f}명, 국내선 {ip['dom_day']:,.0f}명으로 국제선이 {ip['ratio']}배다({ip['period'][0]} ~ {ip['period'][1]}, {ip['days']}일 평균, 공사 사전 예상치).
- 국제선은 구간별 소요시간이 공개되지 않아 필요 인원을 계산할 수 없다. 대신 시각대별 국제선 출발 예상 탑승객이 많은 순서로 참고 순위만 제시한다.

{md_table(ip_tab)}

- 주의: 탑승객이 많다고 반드시 줄이 긴 것은 아니다(국내선에서는 예상 탑승객 수와 소요시간의 상관이 {pax_proc_corr:.2f}였다). 이 순위는 배치 순서의 참고이고, 국제선 소요시간 데이터가 개방되면 국내선과 같은 방식으로 다시 계산해야 한다.
- 한계: 반비례 가정은 단순화다. 실제 대기는 창구가 부족할수록 더 가파르게 늘 수 있고, 창구 수와 소요시간의 관계를 이 데이터로 검증하지는 못했다. 증원율은 "어느 시각대에 먼저 배치할지"의 우선순위로 읽는 것이 안전하다.

{chain_text}
### 3-7. 결론
1. 김해공항 출발편의 지연율은 {pct(base)}이고, 기상 이상일을 빼면 {pct(base_n)}이다. {c1_factor}. 저시정이었던 하루(짙은 안개)가 전체 지연의 {pct(oshare)}를 차지했다. {'비와는 관계가 보이지 않았고, ' if rain_x and 0.9 <= rain_x <= 1.1 else ''}탑승객 수와는 {"관계가 있다" if pax_supported else "관계가 뚜렷하지 않다"}.
2. 지연 예측 모델은 개별 편을 정확히 맞히는 수준이 아니다(최고 F1 {best['f1']:.2f}). "지연"이라고 한 {bfp + btp}편 중 {btp}편이 맞아 무작위보다 {best['precision'] / test_rate:.1f}배 잘 골라내지만, 표본이 작아 이 배수는 크게 흔들린다. {"항공사별 과거 지연율만 쓰는 단순 기준선(F1 " + f"{b_f1:.2f}" + ")과 비슷한 수준이어서, 지금은 모델보다 '지연이 잦은 항공사·편 목록'이 더 간단하고 설명하기 쉽다." if b_f1 >= best['f1'] - 0.03 else "항공사별 과거 지연율만 쓰는 단순 기준선(F1 " + f"{b_f1:.2f}" + ")보다 나아 '주의가 필요한 편 목록'을 뽑는 용도로 쓸 수 있다."}
3. 기상 이상일은 이 모델로 다루지 못한다. 관측 기간에 그런 날이 하루뿐이어서 학습도 검증도 할 수 없었다(12/3이 테스트 구간에 있던 12/7 실행에서는, 당시 국제선 기준 60분으로, 최고 F1이 0.24였고 그날을 빼면 0.31이었다 — `docs/decisions.md`). 모델이 아니라 기상 예보에 연동한 대응 절차로 다뤄야 한다.
4. 소요시간은 {"모델 예측값" if proc_better else "시각별 80% 분위수"}를 계산기에 쓴다.
5. 공사가 할 일: {c5_first} ② 소요시간 80% 분위수가 목표를 넘는 시각대({', '.join(f"{x['hour']:02d}시" for x in sf_over[:3])} 순)에 창구 우선 증원 ③ 저시정 예보 시 사전 안내 ④ 계산기에는 시각별 80% 분위수 유지{' ⑤ 늦게 도착한 비행기의 다음 출발편에 당일 지연 경보' if chain_strong else ''}.
6. {chain_concl}
7. {alert_concl}

### 3-8. 기획서(11/16 제출) 가설과 달라진 점
기획서는 수집 6일치로 쓴 것이다. {s['days']}일치로 다시 확인한 결과는 다음과 같다.

| 항목 | 기획서 (6일치) | 최종 결과 ({s['days']}일치) | 바뀐 이유 |
|---|---|---|---|
| 지연 기준 | 예정보다 15분 초과(게이트 기준, 측정 시점 확인 중) | 30분 초과, 국내·국제 공통 | API의 실제 시각이 이륙 기준으로 추정된다(블록타임 비교, Flightradar24 14건 대조). 지상 이동 시간이 포함돼 15분 기준으로는 {s['gate15_ref_rate']}%가 지연으로 잡힌다 |
| 지연이 잦은 때 | 아침 시간대 | 가장 높은 시간대는 {band2['전체'].idxmax()}({pct(band2['전체'].max())}, 이상일 제외). 자세한 내용은 Q1 | 아침 지연은 시간대가 아니라 특정 항공사·노선에 몰려 있었다 |
| 탑승객 가설 | 탑승객이 많은 시간대에 지연도 많다 | {"일부 확인" if pax_supported else "기각"}: 상위 25%가 하위 25%보다 {abs(pax_top_low):.1f}%p {"높음" if pax_top_low >= 0 else "낮음"}, 4분위별 지연율 차이 {pax_spread:.1f}%p(이상일 제외) | 지연은 탑승객 수보다 항공사·노선에 따라 갈린다 |
| 공공 API | 4개 | 6개 | 공항 소요시간·혼잡도 API를 추가했다 |
| 보안검색 대기시간 | 데이터 없음 | 국내선 구간별 소요시간 {pinfo['rows']}건 확보 | 소요시간 API가 구간별 값을 준다. 국제선은 여전히 없다 |

- 가설이 기각된 것은 분석의 결과다. 그래서 인력 배치 기준을 지연율이나 탑승객 수가 아니라 터미널 안 소요시간으로 잡았다(Q2, Q5).

### 3-9. 한계
- 수집 기간이 {s['days']}일로 짧아 성수기·계절 패턴이 없다. 공휴일이 없어 공휴일 효과는 볼 수 없었다.
- 실제 시각이 이륙 기준으로 추정되어 국토부 공식 지연율(게이트 기준 15분, 2024년 김해 국내 17.8%·국제 21.5%)과 직접 비교할 수 없다.
- 예상 탑승객 수는 공사의 사전 예상치이며 실측이 아니다.
- 날씨 feature는 출발 1시간 전 관측값을 사후에 붙인 것이다. 기상청 ASOS API는 전날까지만 제공하므로, 실제 운영에 쓰려면 예보나 공항 기상 실황이 필요하다.
- 로지스틱 회귀의 항공사·목적지 계수는 서로 겹친다(특정 항공사가 특정 목적지만 운항). 개별 계수의 크기보다 "항공사·노선 범주가 가장 큰 요인"이라는 점만 읽어야 한다. 지연이 한 건도 없는 소표본 목적지는 음의 계수가 크게 나온다.
- 이상일을 학습에서 뺄지는 학습 구간의 계수(요일=목)와 교차검증 격차를 보고 정했지만, 테스트 성능 비교도 함께 봤다. 판정 기준값은 모델용(학습 구간)과 3-1의 설명용(전체 기간)이 조금 다르다.
- 소요시간은 국내선만 제공되고, 공사 시스템이 기본값만 내보낸 구간(11/19~24, 12/3 오후~12/4 저녁)은 쓸 수 없었다.
- 그래서 인력 배치 제안은 국내선에만 해당한다. 국제선은 실측 소요시간이 없어 예상 탑승객 수로 혼잡 정도만 나눴고, 필요 인원은 계산할 수 없어 참고 순위만 제시했다.
- 소요시간은 구간 체류시간이라 순수한 대기시간이 아니다(이동·처리 시간 포함). 시각대 차이를 만드는 1구간(체크인→신분확인)이 체크인 대기인지 신분확인 대기인지 나눌 수 없고, 체크인 카운터는 항공사가 운영해 공사가 직접 조정할 수 있는 범위가 제한된다.
- 현재 창구 수와 창구당 인원은 공개 자료가 없어 가정값이다. 추가 창구·인원 수는 예시이고, 가정에 의존하지 않는 결과는 시각대 우선순위와 필요 증원율이다.
- 연쇄 지연(Q6)의 왕복 짝은 항공사·도시·시간 간격으로 추정했다. 기체 등록번호가 없어 실제로 같은 비행기인지 확인할 수 없고, 간격(30~180분)과 늦은 도착 기준(15분)은 임의로 정했다.
- 계산기의 여유 시간 10분과 국제선 혼잡 가산(0·10·20분)은 출처가 없는 임의 설정값이다. 탑승 마감 시각은 항공사마다 다를 수 있다.
- 소요시간 3구간(보안검색→탑승)은 실측이 아닌 공항별 고정값(김해 2분)이라, 실제 탑승구까지 더 걸리면 계산기가 시간을 짧게 잡을 수 있다.

### 3-10. 기준값과 외부 사실의 출처
| 항목 | 이 보고서에서 쓴 값 | 근거 |
|---|---|---|
| 국내선 탑승 마감 | 출발 10분 전 | [아시아나항공 국내선 탑승수속 안내](https://m.flyasiana.com/C/KR/KO/contents/check-in-procedure-domestic-flights), [제주항공 빠른 탑승 안내](https://www.jejuair.net/ko/linkService/fastProcedure/guide.do) (2026-12-15 확인) |
| 국제선 공항 도착 | 출발 2시간 전 | 한국공항공사 권고, 2025년 추석 연휴 안내 ([뉴시스 2025-10-02](https://mobile.newsis.com/view/NISX20251002_0003353648)) |
| 여유 시간, 국제선 혼잡 가산 | 10분, 0·10·20분 | 출처 없음 (임의 설정) |
| 소요시간 3구간 | 김해 120초 고정 | 수집 데이터에서 확인: 공항마다 값이 하나뿐 |
| 이상일(2026-12-03)의 기상 | 짙은 안개·낮은 구름, 저시정 특보 | [연합뉴스 2026-12-03, 서플 전재](https://supple.kr/news/cmx6xg74efjpgqv7iw842onhg): 오전 10시 30분까지 국내선 14편 결항, 국제선 31편 회항 |
| 가덕도신공항 개항 목표 | 2035년 | [경향신문 2025-11-21](https://www.khan.co.kr/article/202511211753001) (국토교통부 발표) |
| 김해공항 국제선 수용능력 | 적정 연 830만 명, 지난해 약 220만 명 초과 | [국민일보 2026-10-25](https://www.kmib.co.kr/article/20261025500478) |

## 4. 서비스 기획 요약
**골든서클** — Why: {biz['golden']['why']} / How: {biz['golden']['how']} / What: {biz['golden']['what']}

**3C**

{md_table(pd.DataFrame(biz['c3'].items(), columns=['구분', '내용']))}

**7P**

{md_table(pd.DataFrame(biz['p7'].items(), columns=['구분', '내용']))}

**SWOT**

{md_table(pd.DataFrame([(k, ' / '.join(biz['swot'][k])) for k in 'SWOT'], columns=['구분', '내용']))}

교차전략 — SO: {biz['swot']['SO']} / ST: {biz['swot']['ST']} / WO: {biz['swot']['WO']} / WT: {biz['swot']['WT']}

**비즈니스 모델 캔버스**

{md_table(pd.DataFrame(biz['bmc'].items(), columns=['블록', '내용']))}

## 5. 데이터 출처
| 데이터 | 출처 | 쓰임 |
|---|---|---|
| 실시간 항공기 운항정보 조회 GW | 한국공항공사 (공공데이터포털) | 예정·실제 시각, 지연 타겟 |
| 전국공항 시간대별 탑승승객 수 조회 GW | 한국공항공사 (공공데이터포털) | 예상 탑승객 수(사전 예상치) |
| 항공기 운항 스케줄 정보 GW | 한국공항공사 (공공데이터포털) | 정기편 보조 확인 |
| 공항 소요시간 정보 GW, 공항 혼잡도 정보 GW | 한국공항공사 (공공데이터포털) | 국내선 소요시간(15분 간격 수집) |
| 지상(종관, ASOS) 시간자료 조회서비스 | 기상청 (공공데이터포털) | 기온·풍속·시정·습도·강수 |
| 항공통계, 「2024년 항공교통서비스 보고서」 | 국토교통부 항공정보포털 | 월별 여객, 지연율 기준선 |
| Flightradar24 운항 이력 | flightradar24.com | 실제 시각 측정 기준 검산(14건) |

수집: GitHub Actions (하루 2회 + 15분 간격 실시간), 코드 `src/`, 결정 기록 `docs/decisions.md`.
"""
    (DOCS / "final_report.md").write_text(report, encoding="utf-8")

    key = f"""# 핵심 수치 요약

> 자동 생성 {gen} KST · `src/build_report.py`

| 항목 | 값 |
|---|---|
| 분석 기간 | {s['period'][0]} ~ {s['period'][1]} ({s['days']}일) |
| 출발 실제 운항편 | {s['departures']:,}편 |
| 출발 지연율 (국내 {thr['국내']}분·국제 {thr['국제']}분 초과) | {pct(base)} (이상일 제외 {pct(base_n)}) |
| 이상일 | {', '.join(odays) if odays else '없음'} |
| 지연율이 가장 높은 시간대 (이상일 제외) | {worst_band} {pct(g_band.r2.max())} → {top_name} 제외 시 {worst_rest} {pct(band2[f'{top_name} 제외'].max())} |
| 지연 모델 기준선 F1 (항공사별 과거 지연율) | {b_f1:.3f} |
| 지연율이 가장 높은 항공사 ({MIN_N}편 이상) | {g_air.index[0]} {pct(top_air.r)} |
| 비 온 편 / 안 온 편 지연율 (이상일 제외) | {pct(g_rain.loc['비', 'r2']) if '비' in g_rain.index else '-'} / {pct(g_rain.loc['없음', 'r2']) if '없음' in g_rain.index else '-'} |
| 지연 모델 최고 F1 (테스트) | {best['f1']:.3f} ({best['단계']} {best['모델']}) |
| 소요시간 측정 | {pinfo['rows']}건, 중앙값 {pinfo['target']['median']}분, 80% 분위수 {pinfo['target']['p80']}분 |
| 소요시간 모델 MAE / 기준선 MAE | {pbest.mae:.1f}분 / {pbase.mae:.1f}분 |
"""
    ch = json.loads((OC / "summary.json").read_text(encoding="utf-8"))
    key += (f"| 연쇄 지연: 앞 도착 {ch['late_arr_min']}분 초과 지연 시 / 아닐 때 출발 지연율 | {ch['all']['late']['rate']}% ({ch['all']['late']['n']}편) / "
            f"{ch['all']['ok']['rate']}% ({ch['all']['ok']['n']:,}편), 왕복 추정 {ch['all']['pairs']:,}편 |\n")
    (DOCS / "key_numbers.md").write_text(key, encoding="utf-8")
    print(f"docs/final_report.md, docs/key_numbers.md 생성 ({s['days']}일, 이상일 {odays or '없음'})")


if __name__ == "__main__":
    main()
