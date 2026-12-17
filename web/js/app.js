// 김해공항 지연·혼잡 분석 웹 — web/data/*.json 만 읽음 (src/build_web_data.py가 생성). API 직접 호출 없음.
const $ = (s) => document.querySelector(s);
const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
const pad = (n) => String(n).padStart(2, "0");
const fmt = (n, d = 0) => (n == null ? "–" : Number(n).toLocaleString("ko-KR", { maximumFractionDigits: d, minimumFractionDigits: d }));
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const tag = (t) => `<span class="check">${t}</span>`;
const T_AIRLINE = tag("항공사 안내"), T_KAC = tag("공사 권고"), T_SET = tag("임의 설정");
let D = {};

// ── 탭 ─────────────────────────────────────────────
function showTab(id) {
  document.querySelectorAll(".tab").forEach((t) => {
    const on = t.dataset.tab === id;
    t.classList.toggle("active", on);
    t.setAttribute("aria-selected", on);
  });
  document.querySelectorAll(".panel").forEach((p) => (p.hidden = p.id !== id));
  try { localStorage.setItem("tab", id); } catch (e) {}
  if (id === "dash" && !D.dashDrawn) { drawDashboard(); D.dashDrawn = true; }
  if (id === "airline" && !D.airlineDrawn) { drawAirline(); D.airlineDrawn = true; }
}
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));

// ── 툴팁 (히트맵 셀) ────────────────────────────────
const tip = $("#tip");
function showTip(e, html) {
  tip.innerHTML = html; tip.hidden = false;
  const r = (e.target.getBoundingClientRect ? e.target.getBoundingClientRect() : { left: e.clientX, top: e.clientY, width: 0 });
  const x = Math.min(window.innerWidth - tip.offsetWidth - 8, Math.max(8, r.left + r.width / 2 - tip.offsetWidth / 2));
  tip.style.left = x + "px";
  tip.style.top = Math.max(8, r.top - tip.offsetHeight - 6) + "px";
}
const hideTip = () => (tip.hidden = true);

// ── 계산기 ─────────────────────────────────────────
function initCalc() {
  const d = new Date(); d.setDate(d.getDate() + 1);
  $("#cDate").value = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  ["#cDate", "#cTime"].forEach((s) => $(s).addEventListener("input", calc));
  document.querySelectorAll('input[name="cLine"]').forEach((r) => r.addEventListener("change", calc));
  const c = D.calc.constants;
  $("#calcMethod").innerHTML = `
    <ul>
      <li><b>국내선</b>: 출발 시각 − 탑승구 마감 ${c.domestic.boarding_close_min}분${T_AIRLINE} − 공항 내 소요시간(같은 시각대 실측 ${c.domestic.percentile}% 분위수) − 여유 ${c.domestic.buffer_min}분${T_SET}.
        소요시간 = 체크인→신분확인→보안검색→탑승(1~3구간) 합. ${esc(c.domestic.fallback_note)}.</li>
      <li><b>국제선</b> (소요시간 실측 없음): 출발 시각 − 기본 ${c.international.base_min}분${T_KAC} − 혼잡 가산(${Object.entries(c.international.add_min_by_level).map(([k, v]) => `${k} +${v}분`).join(", ")})${T_SET}.
        혼잡 등급: ${esc(c.international.level_rule)} (경계 ${fmt(D.calc.intl_level_cut[0])}명 / ${fmt(D.calc.intl_level_cut[1])}명).</li>
      <li>"임의 설정" 값은 공식 기준이 없어 직접 정한 값입니다. 탑승 마감은 항공사마다 다를 수 있으니 이용하는 항공사 안내가 우선합니다.</li>
    </ul>
    <p class="cap">출처: ${c.sources.map(esc).join(" · ")}</p>`;
  calc();
}

// 권장 도착 시각 계산 (계산기와 질문 도우미가 같이 씀)
function computeArrival(dateV, timeV, line) {
  const [hh, mm] = timeV.split(":").map(Number);
  const dep = new Date(`${dateV}T${timeV}:00`);
  const dow = (dep.getDay() + 6) % 7; // 월=0
  const h = Math.min(22, Math.max(6, hh));
  const c = D.calc.constants;
  const steps = []; let total = 0; let basis = ""; const info = {};

  if (line === "국내") {
    const byH = D.calc.proc_by_hour[h];
    const use = byH && byH.n >= 3 ? byH : D.calc.proc_overall;
    const proc = Math.ceil(use.pq);
    total = c.domestic.boarding_close_min + proc + c.domestic.buffer_min;
    steps.push(`탑승구 마감: 출발 <b>${c.domestic.boarding_close_min}분</b> 전 ${T_AIRLINE}`);
    steps.push(`공항 내 소요시간(체크인→보안검색→탑승): <b>${proc}분</b> <span class="cap">(${byH && byH.n >= 3 ? `${pad(h)}시대 실측 ${use.n}건` : `${pad(h)}시대 표본 부족 → 전체 ${use.n}건`}의 ${c.domestic.percentile}% 분위수, 중앙값 ${fmt(use.median)}분)</span>`);
    steps.push(`여유 시간: <b>${c.domestic.buffer_min}분</b> ${T_SET}`);
    info.proc = proc;
    info.procScope = byH && byH.n >= 3 ? `${pad(h)}시대 실측 ${use.n}건` : `${pad(h)}시대 표본 부족으로 전체 ${use.n}건`;
    const p = D.calc.proc_period;
    basis = `한국공항공사 공항 소요시간 실측 기준 (${p ? p[0] + " ~ " + p[1] : "-"}, 운영 중 값).`;
  } else {
    const ip = D.calc.intl_pax[`${dow}-${h}`] || { level: "보통", pax: null };
    const add = c.international.add_min_by_level[ip.level];
    total = c.international.base_min + add;
    info.add = add; info.level = ip.level;
    steps.push(`국제선 기본 권장: 출발 <b>${c.international.base_min}분</b> 전 ${T_KAC}`);
    steps.push(`혼잡 가산: <b>+${add}분</b> — ${"월화수목금토일"[dow]}요일 ${pad(h)}시 국제선 출발 예상 탑승객 평균 ${fmt(ip.pax)}명 → <b>${ip.level}</b>`);
    basis = `국제선은 소요시간 실측이 없어 한국공항공사 예상 탑승객 수(1년 평균, 사전 예상치)로 추정했습니다.`;
  }
  const arr = new Date(dep.getTime() - total * 60000);
  return { ...info, hh, mm, total, steps, basis, time: `${pad(arr.getHours())}:${pad(arr.getMinutes())}`, prevDay: arr.getDate() !== dep.getDate() };
}

function calc() {
  const dateV = $("#cDate").value, timeV = $("#cTime").value;
  const line = document.querySelector('input[name="cLine"]:checked').value;
  if (!dateV || !timeV) return;
  const { hh, mm, total, steps, basis, time } = computeArrival(dateV, timeV, line);
  $("#rTime").textContent = time;
  $("#rSub").textContent = `${line}선 ${pad(hh)}:${pad(mm)} 출발 → 출발 ${total}분 전까지 공항 도착`;
  $("#rSteps").innerHTML = steps.map((s) => `<li>${s}</li>`).join("");
  const dl = D.calc.delay[`${line}-${hh}`];
  $("#rDelay").innerHTML = dl && dl.n >= 10
    ? `참고: 최근 ${D.sum.days}일 같은 시각대 ${line}선 출발 ${dl.n}편 중 <b>${fmt(dl.rate, 1)}%</b>가 ${D.sum.threshold[line]}분 넘게 늦게 이륙했습니다(지연 시간 중앙값 ${fmt(dl.median_min)}분).
       <br><span class="cap">비행기가 늦어져도 탑승 수속은 예정 시각 기준으로 마감되니 권장 시각에 맞춰 도착하세요.</span>`
    : `참고: 이 시각대 ${line}선 출발편 표본이 적어 지연 정보를 표시하지 않습니다.`;
  $("#rBasis").textContent = basis;
}

// ── 대시보드 ────────────────────────────────────────
function chartDefaults() {
  Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
  Chart.defaults.color = css("--ink-2");
  Chart.defaults.borderColor = css("--grid");
  Chart.defaults.font.size = 12;
  Chart.defaults.plugins.tooltip.backgroundColor = css("--navy");
  Chart.defaults.plugins.tooltip.titleColor = css("--on-navy");
  Chart.defaults.plugins.tooltip.bodyColor = css("--on-navy");
  Chart.defaults.plugins.tooltip.padding = 10;
  Chart.defaults.plugins.tooltip.cornerRadius = 8;
  Chart.defaults.maintainAspectRatio = false;
}
const barOpts = (axisLabel, horizontal = true, extra = {}) => ({
  indexAxis: horizontal ? "y" : "x",
  plugins: { legend: { display: false } },
  scales: {
    [horizontal ? "x" : "y"]: { beginAtZero: true, title: { display: !!axisLabel, text: axisLabel }, grid: { color: css("--grid") } },
    [horizontal ? "y" : "x"]: { grid: { display: false }, ticks: { autoSkip: false } },
  },
  ...extra,
});
const bar = (color) => ({ backgroundColor: color, borderRadius: 4, borderSkipped: "start", maxBarThickness: 22, borderColor: css("--surface"), borderWidth: 0 });

// 단일 색상 램프 (sequential: 밝음 → 진함)
const RAMP_BLUE = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"];
const RAMP_ORANGE = ["#fde3d6", "#f9bfa5", "#f39a74", "#eb6834", "#c4501f", "#9a3c15", "#6f2a0e"];
function rampColor(ramp, v, lo, hi) {
  if (v == null) return null;
  const t = hi > lo ? Math.min(1, Math.max(0, (v - lo) / (hi - lo))) : 0;
  return ramp[Math.round(t * (ramp.length - 1))];
}

function drawHeat(el, grid, ramp, unit, minN, label) {
  const hours = D.dash.hours, dow = D.dash.dow;
  const vals = grid.flat().filter((c) => c.v != null && c.n >= minN).map((c) => c.v);
  const lo = Math.min(...vals), hi = Math.max(...vals);
  let html = `<div></div>` + hours.map((h) => `<div class="lab">${h % 3 === 0 ? h : ""}</div>`).join("");
  grid.forEach((row, d) => {
    html += `<div class="lab">${dow[d]}</div>`;
    row.forEach((c, i) => {
      const ok = c.v != null && c.n >= minN;
      const t = `${dow[d]}요일 ${pad(hours[i])}시 · ${ok ? `${label} <b>${fmt(c.v, unit === "%" ? 1 : 0)}${unit}</b>` : "표본 부족"} (n=${fmt(c.n)})`;
      html += `<div class="cell${ok ? "" : " na"}" tabindex="0" data-t="${esc(t)}" style="${ok ? `background:${rampColor(ramp, c.v, lo, hi)}` : ""}" aria-label="${esc(t.replace(/<[^>]+>/g, ""))}"></div>`;
    });
  });
  el.innerHTML = html;
  el.insertAdjacentHTML("afterend", `<div class="legend-ramp">${fmt(lo, unit === "%" ? 1 : 0)}${unit}<span class="bar" style="background:linear-gradient(90deg,${ramp.join(",")})"></span>${fmt(hi, unit === "%" ? 1 : 0)}${unit}<span>· 빗금 = 표본 ${minN}편 미만</span></div>`);
  el.querySelectorAll(".cell").forEach((c) => {
    const on = (e) => showTip(e, c.dataset.t);
    c.addEventListener("mouseenter", on); c.addEventListener("focus", on);
    c.addEventListener("mouseleave", hideTip); c.addEventListener("blur", hideTip);
  });
}

function drawDashboard() {
  chartDefaults();
  const s = D.sum, d = D.dash;
  // KPI
  const kpi = [
    ["수집 기간", `${s.days}일`, `${s.period[0]} ~ ${s.period[1]}`],
    ["출발 실제 운항편", fmt(s.departures), `결항 제외 · 출+도착 전체 ${fmt(s.flights_total)}편`],
    ["출발 지연율", `${fmt(s.delay_rate, 1)}%`, `국내 ${fmt(s.delay_rate_line["국내"], 1)}% · 국제 ${fmt(s.delay_rate_line["국제"], 1)}% (이륙 기준 30분 초과)` + ((s.outlier_days || []).length ? ` · 이상일 제외 ${fmt(s.delay_rate_excl_outlier, 1)}%` : "")],
    ["15분 초과 출발", `${fmt(s.gate15_ref_rate, 1)}%`, "참고용 · 이륙 기준이라 게이트 기준보다 높게 잡힘"],
    ["결항률", `${fmt(s.cancel_rate, 2)}%`, `출+도착 ${fmt(s.cancelled)}편 · 부정기 포함 가능`],
  ];
  $("#kpis").innerHTML = kpi.map(([k, v, dd]) => `<div class="tile"><p class="k">${k}</p><p class="v">${v}</p><p class="d">${dd}</p></div>`).join("");

  // 인력 배치 제안
  const sf = d.staffing;
  // 시각대마다 현재 창구 수와 추가 창구 수를 따로 넣는다.
  // 증원 후 예상 = 80% 분위수 × 현재 ÷ (현재 + 추가). 반비례 가정이며 학습된 모델이 아님
  $("#staffRule").textContent = `목표: 모든 시각대의 소요시간 80% 분위수를 전체 수준(${fmt(sf.target_p80, 1)}분) 이하로. ` +
    `필요 창구 = 올림(현재 창구 × (시각대 80% 분위수 ÷ 목표 − 1)).`;
  const nIn = $("#staffN"), perIn = $("#staffPer"), sim = $("#staffSim");
  nIn.value = sf.default_counters;
  const clamp = (v, lo, hi, dflt) => { const x = Math.round(Number(v)); return Number.isFinite(x) ? Math.max(lo, Math.min(hi, x)) : dflt; };
  const need = (x, cur) => Math.ceil(cur * x.increase_pct / 100);
  sim.innerHTML = `<thead><tr><th>시각대</th><th>현재 80% 분위수</th><th>현재 창구</th><th>필요 창구</th><th>추가 창구</th><th>추가 인원</th><th>증원 후 예상</th><th>목표 ${fmt(sf.target_p80, 1)}분</th></tr></thead><tbody>` +
    sf.hours.map((x) => `<tr data-h="${x.hour}" class="${x.increase_pct > 0 ? "over" : ""}">
      <td>${pad(x.hour)}시</td><td>${fmt(x.p80, 1)}분</td>
      <td><input type="number" class="cur" min="1" max="99" step="1" inputmode="numeric" aria-label="${pad(x.hour)}시 현재 창구 수"></td>
      <td class="need"></td>
      <td><input type="number" class="add" min="0" max="99" step="1" inputmode="numeric" aria-label="${pad(x.hour)}시 추가 창구 수"></td>
      <td class="ppl"></td><td class="after"></td><td class="goal"></td></tr>`).join("") + `</tbody>`;
  const rows = [...sim.querySelectorAll("tbody tr")].map((tr) => ({ tr, x: sf.hours.find((h) => h.hour === Number(tr.dataset.h)) }));
  const calcStaff = () => {
    const per = clamp(perIn.value, 1, 20, 1);
    let totC = 0, okN = 0;
    rows.forEach(({ tr, x }) => {
      const cur = clamp(tr.querySelector(".cur").value, 1, 99, sf.default_counters);
      const add = clamp(tr.querySelector(".add").value, 0, 99, 0);
      const after = x.p80 * cur / (cur + add);
      const nd = need(x, cur);
      tr.querySelector(".need").textContent = nd > 0 ? `+${nd}개` : "–";
      tr.querySelector(".ppl").textContent = add > 0 ? `+${fmt(add * per)}명` : "–";
      tr.querySelector(".after").innerHTML = add > 0 ? `<b>${fmt(after, 1)}분</b> (−${fmt(x.p80 - after, 1)})` : `${fmt(after, 1)}분`;
      const ok = after <= sf.target_p80 * (1 + sf.tol_pct / 100);
      tr.querySelector(".goal").textContent = after <= sf.target_p80 ? "이내" : ok ? `${fmt(sf.tol_pct, 0)}% 미만 초과` : "초과";
      tr.classList.toggle("miss", !ok);
      totC += add; okN += ok ? 1 : 0;
    });
    $("#staffSum").textContent = `합계: 추가 창구 ${fmt(totC)}개·시간, 추가 인원 ${fmt(totC * per)}명·시간 (창구당 ${per}명). ` +
      `목표 이내(${fmt(sf.tol_pct, 0)}% 미만 초과 포함) 시각대 ${okN} / ${rows.length}.`;
  };
  const fillStaff = (mode) => {
    rows.forEach(({ tr, x }) => {
      const cur = clamp(tr.querySelector(".cur").value, 1, 99, sf.default_counters);
      tr.querySelector(".add").value = mode === "need" ? need(x, cur) : 0;
    });
    calcStaff();
  };
  rows.forEach(({ tr }) => { tr.querySelector(".cur").value = sf.default_counters; });
  fillStaff("need");
  sim.addEventListener("input", calcStaff);
  perIn.addEventListener("input", calcStaff);
  nIn.addEventListener("input", () => {
    const n = clamp(nIn.value, 1, 99, sf.default_counters);
    rows.forEach(({ tr }) => { tr.querySelector(".cur").value = n; });
    fillStaff("need");
  });
  $("#staffFill").addEventListener("click", () => fillStaff("need"));
  $("#staffZero").addEventListener("click", () => fillStaff("zero"));
  const ip = d.intl_priority;
  const ipMax = Math.max(...ip.hours.map((x) => x.intl));
  $("#intlRule").textContent = `국제선은 소요시간 실측이 없어 인력 수를 계산할 수 없습니다. 대신 시각대별 국제선 출발 예상 탑승객으로 어느 시각대부터 인력을 둘지 순위를 냈습니다. ` +
    `하루 출발 예상 탑승객은 국제선 ${fmt(ip.intl_day)}명, 국내선 ${fmt(ip.dom_day)}명으로 국제선이 ${fmt(ip.ratio, 1)}배입니다.`;
  $("#intlPri").innerHTML = `<thead><tr><th>순위</th><th>시각대</th><th>국제선 예상 탑승객</th><th></th><th>하루 중 비중</th><th>시각대 평균 대비</th><th>국내선 (비교)</th></tr></thead><tbody>` +
    ip.hours.map((x) => `<tr class="${x.rank <= 3 ? "over" : ""}"><td>${x.rank}</td><td>${pad(x.hour)}시</td><td>${fmt(x.intl)}명</td>
      <td class="barcell"><span class="bar" style="width:${Math.round(x.intl / ipMax * 100)}%"></span></td>
      <td>${fmt(x.share_pct, 1)}%</td><td>${fmt(x.vs_avg, 2)}배</td><td>${fmt(x.dom)}명</td></tr>`).join("") + `</tbody>`;
  $("#intlNote").textContent = `기준: 한국공항공사 시간대별 예상 탑승객 수, ${ip.period[0]} ~ ${ip.period[1]} (${fmt(ip.days)}일) 평균. 사전 예상치이며 실측이 아닙니다. ` +
    `탑승객이 많다고 반드시 줄이 긴 것은 아니어서(국내선에서는 탑승객 수와 소요시간의 상관이 거의 없었음), 이 순위는 배치 순서의 참고로만 쓰는 것이 안전합니다.`;
  $("#staffSeg").textContent = `창구의 뜻: 소요시간은 1구간(체크인→신분확인) ${fmt(sf.seg.a_mean, 1)}분 + 2구간(신분확인→보안검색) ${fmt(sf.seg.b_mean, 1)}분 + 3구간(보안검색→탑승) ${fmt(sf.seg.c_mean, 1)}분입니다. ` +
    `시각대 차이는 거의 전부 1구간에서 생겨서(상관 ${fmt(sf.seg.corr_a, 2)}, 2구간 ${fmt(sf.seg.corr_b, 2)}) 여기서 창구는 체크인 카운터·신분확인대를 뜻합니다. ` +
    `체크인 카운터는 항공사 운영이라 공사가 직접 조정할 수 있는 것은 신분확인대입니다. 1구간이 어느 쪽 대기인지는 API로 나눌 수 없습니다.`;
  $("#staffNote").textContent = `가정: 소요시간이 운영 창구 수에 반비례한다고 단순화했습니다(실제 대기는 더 가파르게 변할 수 있음). 인원별 소요시간 자료가 없어 학습한 예측 모델이 아니라 이 가정으로 계산한 값입니다. ` +
    `현재 창구 수와 창구당 인원은 공개 자료가 없어 직접 입력하는 가정값입니다. 합계의 '개·시간'은 창구 1개를 1시간 더 여는 단위입니다. 표본 ${sf.min_n}건 미만 시각대와 목표를 ${fmt(sf.tol_pct, 0)}% 미만으로 넘는 시각대는 뺐습니다` +
    (sf.period ? ` (${sf.period[0]} ~ ${sf.period[1]} 실측).` : ".");

  drawHeat($("#heatDelay"), d.delay_heat, RAMP_BLUE, "%", 10, "지연율");
  $("#heatDelayCap").textContent = `최근 ${s.days}일, 칸마다 같은 요일·시각 출발편. 요일당 약 ${Math.round(s.days / 7)}일치라 칸별 값은 흔들림이 큼.` +
    ((s.outlier_days || []).length ? ` 안개로 지연이 급증한 ${s.outlier_days.join(", ")}은 요일 특성이 아니어서 빼고, 아래 '날씨 영향'에서 따로 보여줘요.` : "");
  drawHeat($("#heatPax"), d.pax_heat, RAMP_ORANGE, "명", 1, "예상 탑승객");
  $("#heatPaxCap").textContent = `${fmt(d.pax_days)}일 평균, 국내+국제 출발. 공사 사전 예상치(실측 아님).`;

  // 소요시간 (같은 단위 '분' → 한 축)
  const ph = d.proc_by_hour;
  new Chart($("#chProc"), {
    type: "bar",
    data: {
      labels: ph.map((x) => `${x.hour}시`),
      datasets: [
        { label: "중앙값", data: ph.map((x) => x.median), ...bar(css("--series-1")), order: 2 },
        { label: "80% 분위수", type: "line", data: ph.map((x) => x.p80), borderColor: css("--series-2"), backgroundColor: css("--series-2"), borderWidth: 2, pointRadius: 4, order: 1 },
      ],
    },
    options: {
      plugins: { legend: { position: "top", align: "start", labels: { boxWidth: 12 } },
        tooltip: { callbacks: { afterBody: (it) => `실측 ${ph[it[0].dataIndex].n}건` } } },
      scales: { y: { beginAtZero: true, title: { display: true, text: "분" }, grid: { color: css("--grid") } }, x: { grid: { display: false } } },
    },
  });
  $("#procCap").textContent = `김해 국내선 1~3구간 합(체크인→신분확인→보안검색→탑승), 운영 중 실측 ${d.proc_n}건.`;


  // 모델
  const m = d.model, best = Math.max(...m.metrics.map((x) => x.f1));
  const ri = m.run_info;
  $("#modelCap").innerHTML = `타겟: 출발 지연(국내 ${ri.threshold["국내"]}분·국제 ${ri.threshold["국제"]}분 초과). 학습 ${esc(ri.train)} / 테스트 ${esc(ri.test)}. 지연 클래스 기준 평가, 판정 기준값은 학습 데이터 교차검증으로 결정.`;
  $("#tMetrics").innerHTML = `<tr><th>단계</th><th>모델</th><th>feature</th><th>기준값</th><th>Precision</th><th>Recall</th><th>F1</th><th>PR-AUC</th></tr>` +
    m.metrics.map((x) => `<tr class="${x.f1 === best ? "best" : ""}"><td>${x["단계"]}</td><td>${x["모델"]}</td><td>${x["feature 수"]}</td><td>${fmt(x.threshold, 2)}</td><td>${fmt(x.precision, 3)}</td><td>${fmt(x.recall, 3)}</td><td>${fmt(x.f1, 3)}</td><td>${fmt(x.pr_auc, 3)}</td></tr>`).join("");
  new Chart($("#chImp"), {
    type: "bar",
    data: { labels: m.importance_after.map((x) => x.feature_ko), datasets: [{ label: "중요도", data: m.importance_after.map((x) => x.importance_share_pct), ...bar(css("--series-1")) }] },
    options: barOpts("%"),
  });
  const ko = (col) => { const [f, v] = col.split("="); const k = (m.coef_after.find((x) => x.column === col) || {}).feature_ko || f; return v ? `${k}=${v}` : k; };
  new Chart($("#chCoef"), {
    type: "bar",
    data: { labels: m.coef_after.map((x) => ko(x.column)), datasets: [{ label: "계수", data: m.coef_after.map((x) => x.coef), backgroundColor: m.coef_after.map((x) => (x.coef > 0 ? css("--pos") : css("--neg"))), borderRadius: 4, maxBarThickness: 22 }] },
    options: barOpts("계수 (0 = 영향 없음)", true, { plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => ` 계수 ${fmt(c.raw, 2)} · 오즈비 ${fmt(m.coef_after[c.dataIndex].odds_ratio, 2)}` } } } }),
  });

  // 날씨 종류별 (안개는 시정 1km 이하로 추정)
  const wt = d.weather_types, wr = wt.outlier_rest;
  const few = wt.rows.filter((x) => x.state.startsWith("안개")).map((x) => `${x.state} ${x.days}일`).join(", ");
  $("#wxCap").textContent = `안개 = 출발 1시간 전 시정 1km 이하(비와 겹치면 안개), 비 = 직전 3시간 강수. 표본이 적음: ${few}. ` +
    (wr ? `${wr.label}은 다른 막대에서 뺐고, 하루 전체 지연율은 ${fmt(wr.day_rate, 1)}%. ` : "") +
    (wt.snow_hours ? "" : "눈은 적설 기록이 없어 비교 불가.");
  new Chart($("#chRain"), {
    type: "bar",
    data: { labels: wt.rows.map((x) => `${x.state} (${fmt(x.n)}편)`), datasets: [{ label: "지연율", data: wt.rows.map((x) => x.rate), ...bar(wt.rows.map((x) => css(x.outlier ? "--series-2" : "--series-1"))) }] },
    options: barOpts("%"),
  });

  // 기준선
  $("#tBase").innerHTML = `<tr><th>김해 2024</th><th>지연율</th><th>장시간 지연</th><th>결항률</th></tr>` +
    d.baseline.rows.map((x) => `<tr><td>${x.line}</td><td>${fmt(x.rate, 1)}%</td><td>${fmt(x.long, 1)}%</td><td>${fmt(x.cancel, 2)}%</td></tr>`).join("") +
    `<tr><td>우리 데이터</td><td colspan="3">출발 지연 ${fmt(s.delay_rate, 1)}%(이륙 기준 30분 초과), 15분 초과 출발 ${fmt(s.gate15_ref_rate, 1)}%</td></tr>`;
  $("#baseCap").innerHTML = `${esc(d.baseline.source)}. <span class="warn">측정 시점(게이트 vs 이륙)·기간·대상이 달라 직접 비교하지 말고 규모를 가늠하는 기준선으로만 사용.</span>`;

  // 월별 여객 (같은 단위 '명' → 한 축, 2개 계열 → 범례)
  const months = [...new Set(d.monthly.map((x) => x.ym))];
  const series = (line) => months.map((ym) => (d.monthly.find((x) => x.ym === ym && x.line === line) || {}).pax ?? null);
  new Chart($("#chMonthly"), {
    type: "line",
    data: { labels: months, datasets: [
      { label: "국제선 (출+도착)", data: series("I"), borderColor: css("--series-1"), backgroundColor: css("--series-1"), borderWidth: 2, pointRadius: 3 },
      { label: "국내선 (출발)", data: series("D"), borderColor: css("--series-2"), backgroundColor: css("--series-2"), borderWidth: 2, pointRadius: 3 },
    ] },
    options: { interaction: { mode: "index", intersect: false },
      plugins: { legend: { position: "top", align: "start", labels: { boxWidth: 12 } }, tooltip: { callbacks: { label: (c) => ` ${c.dataset.label}: ${fmt(c.raw)}명` } } },
      scales: { y: { beginAtZero: true, ticks: { callback: (v) => `${fmt(v / 10000)}만` }, grid: { color: css("--grid") } }, x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 8 } } } },
  });
  $("#monthlyCap").textContent = `${d.monthly_source}. 2025-01 ~ 2026-10.`;
}

// ── 항공사별 지연 ────────────────────────────────────
function drawAirline() {
  chartDefaults();
  const s = D.sum, d = D.dash;
  // 항공사
  new Chart($("#chAirline"), {
    type: "bar",
    data: { labels: d.airline.map((a) => a.name), datasets: [{ label: "지연율", data: d.airline.map((a) => a.rate), ...bar(css("--series-1")) }] },
    options: barOpts("%", true, { plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => ` ${fmt(c.raw, 1)}% (${d.airline[c.dataIndex].delayed}/${d.airline[c.dataIndex].n}편)` } } } }),
  });

  // 항공사별 지연 정리 (전체 항공사 표)
  const at = d.airline_table, am = d.airline_min;
  const pct = (v) => (v == null ? "–" : `${fmt(v, 1)}%`);
  const atMax = Math.max(...at.map((x) => x.rate || 0));
  const groups = { "비교": `${am.rank}편 이상 · 지연율 높은 순`, "참고": `${am.ref}~${am.rank - 1}편 · 표본이 적어 참고용`, "부족": `${am.ref}편 미만 · 지연율 표시 안 함` };
  $("#tAirline").innerHTML = `<thead><tr><th>항공사</th><th>출발</th><th>지연</th><th>지연율</th><th></th><th>이상일 제외</th><th>국내선</th><th>국제선</th><th>늦을 때 보통</th></tr></thead>` +
    Object.entries(groups).map(([lv, label]) => {
      const rows = at.filter((x) => x.level === lv);
      return rows.length ? `<tbody class="lv-${lv === "비교" ? "main" : "ref"}"><tr class="grp"><th colspan="9" scope="rowgroup">${label}</th></tr>` + rows.map((x) => `<tr>
        <td>${esc(x.name)}</td><td>${fmt(x.n)}편</td><td>${fmt(x.delayed)}편</td><td><b>${pct(x.rate)}</b></td>
        <td class="barcell">${x.rate == null ? "" : `<span class="bar" style="width:${Math.round(x.rate / atMax * 100)}%"></span>`}</td>
        <td>${pct(x.rate_excl_outlier)}</td><td>${pct(x.dom.rate)}</td><td>${pct(x.intl.rate)}</td>
        <td>${x.late_median_min == null ? "–" : `${fmt(x.late_median_min)}분`}</td></tr>`).join("") + `</tbody>` : "";
    }).join("");
  $("#airlineCap").textContent = `${s.period[0]} ~ ${s.period[1]} 출발 실제 운항편(공동운항은 실제 운항사 기준), 전체 평균 ${fmt(s.delay_rate, 1)}%. ` +
    ((s.outlier_days || []).length ? `'이상일 제외'는 저시정으로 지연이 급증한 ${s.outlier_days.join(", ")}을 뺀 값. ` : "") +
    `'늦을 때 보통'은 지연된 편만의 지연 시간 중앙값(지연 10편 이상일 때만). '–'는 운항이 없거나 표본 부족. ` +
    `항공사마다 노선과 시간대가 달라서, 지연율 차이가 모두 항공사 책임이라는 뜻은 아닙니다.`;

  // 연쇄 지연 (왕복으로 추정한 도착편-출발편 짝)
  const ch = d.chain, ca = ch.all, sf = ca.same_flight;
  $("#chainLead").innerHTML = `앞 비행기가 ${ch.late_arr_min}분 넘게 늦게 도착하면 다음 출발편의 <b>${fmt(ca.late.rate, 1)}%</b>가 지연됐어요. 그렇지 않으면 <b>${fmt(ca.ok.rate, 1)}%</b>였어요.`;
  new Chart($("#chChain"), {
    type: "bar",
    data: { labels: ca.bins.map((x) => x.label), datasets: [{ label: "출발 지연율", data: ca.bins.map((x) => x.rate), ...bar(css("--series-1")), maxBarThickness: 56 }] },
    options: { plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => ` ${fmt(c.raw, 1)}% (${fmt(ca.bins[c.dataIndex].delayed)}/${fmt(ca.bins[c.dataIndex].n)}편)` } } },
      scales: { y: { beginAtZero: true, max: 100, title: { display: true, text: "출발 지연율 %" }, grid: { color: css("--grid") } },
        x: { title: { display: true, text: "앞 도착편이 예정보다 늦은 시간" }, grid: { display: false }, ticks: { autoSkip: false, maxRotation: 0 } } } },
  });
  const cell = (x) => `<b>${fmt(x.rate, 1)}%</b> <span class="n">${fmt(x.n)}편</span>`;
  $("#tChain").innerHTML = `<thead><tr><th>항공사</th><th>제때 온 날</th><th>늦게 온 날</th></tr></thead><tbody>` +
    ch.airlines.map((x) => `<tr><td>${esc(x.name)}</td><td>${cell(x.ok)}</td><td>${cell(x.late)}</td></tr>`).join("") + `</tbody>`;
  $("#chainCap").textContent = `값은 출발 지연율이고, '늦게 온 날'은 앞 도착편이 ${ch.late_arr_min}분 넘게 늦은 경우. 짝 ${ch.min_pairs}편, 늦은 도착 ${ch.min_late}편 이상인 항공사만 표시(늦은 도착이 적으면 비율이 크게 흔들림). ` +
    (sf ? `같은 편명끼리만 비교해도 늦게 온 날 ${fmt(sf.late_rate, 1)}%, 제때 온 날 기준 ${fmt(sf.expected_rate, 1)}%. ` : "") +
    `기체 번호가 공개되지 않아, 같은 항공사가 같은 도시에서 왔다가 ${ch.gap[0]}~${ch.gap[1]}분 뒤 돌아가는 편을 왕복으로 추정해 짝지었습니다(출발 ${fmt(ch.departures)}편 중 ${fmt(ca.pairs)}편). ` +
    `국내 항공사는 추정이 덜 확실합니다. 21시 이후 출발은 ${fmt(ch.night.departures)}편 중 ${fmt(ch.night.pairs)}편만 짝지어져 밤 지연은 설명하지 못합니다.`;
}

// ── 서비스 기획 ─────────────────────────────────────
function drawPlan() {
  const b = D.biz;
  $("#golden").innerHTML = [["Why", b.golden.why], ["How", b.golden.how], ["What", b.golden.what]].map(([k, v]) => `<div class="g"><b>${k}</b><div>${esc(v)}</div></div>`).join("");
  $("#c3").innerHTML = Object.entries(b.c3).map(([k, v]) => `<div class="c"><h3>${k}</h3>${esc(v)}</div>`).join("");
  $("#p7").innerHTML = Object.entries(b.p7).map(([k, v]) => `<dt>${k}</dt><dd>${esc(v)}</dd>`).join("");
  const q = { S: "강점 (내부)", W: "약점 (내부)", O: "기회 (외부)", T: "위협 (외부)" };
  $("#swot").innerHTML = ["S", "W", "O", "T"].map((k) => `<div class="q"><h3>${k} · ${q[k]}</h3><ul>${b.swot[k].map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`).join("");
  $("#cross").innerHTML = ["SO", "ST", "WO", "WT"].map((k) => `<p><b>${k}</b> ${esc(b.swot[k])}</p>`).join("");
  const cls = { "핵심 파트너": "kp", "핵심 활동": "ka", "핵심 자원": "kr", "가치 제안": "vp", "고객 관계": "cr", "채널": "ch", "고객 세그먼트": "cs", "비용 구조": "co", "수익원": "rs" };
  $("#bmc").innerHTML = Object.entries(b.bmc).map(([k, v]) => `<div class="b ${cls[k]}"><h3>${k}</h3>${esc(v)}</div>`).join("");
}

// ── 핵심 결과 (문장은 src/build_web_data.py가 만들고 보고서와 같이 씀) ──
function drawHighlights() {
  const h = D.sum.highlights;
  if (!h) { $("#highlights").hidden = true; return; }
  $("#hlTag").textContent = `${D.sum.days}일, 출발 ${fmt(D.sum.departures)}편 분석`;
  $("#hlItems").innerHTML = h.items.map((x) => `<div><p class="k">${esc(x.k)}</p><p class="v">${esc(x.v)}</p><p class="d">${esc(x.d)}</p></div>`).join("");
  $("#hlTodo").innerHTML = h.todo.map((x) => `<li>${esc(x)}</li>`).join("");
}

// ── 시작 ───────────────────────────────────────────
(async function init() {
  try {
    const get = (n) => fetch(`data/${n}.json`, { cache: "no-store" }).then((r) => { if (!r.ok) throw new Error(n); return r.json(); });
    [D.sum, D.calc, D.dash, D.biz] = await Promise.all(["summary", "calculator", "dashboard", "business"].map(get));
  } catch (e) {
    $("#dataNote").textContent = "데이터를 불러오지 못했습니다. web 폴더에서 로컬 서버로 열어 주세요 (python3 -m http.server).";
    return;
  }
  $("#dataNote").textContent = `최근 ${D.sum.days}일(${D.sum.period[0]} ~ ${D.sum.period[1]}) 김해 출발 ${fmt(D.sum.departures)}편 기준 · 갱신 ${D.sum.generated_at}`;
  drawHighlights();
  initCalc();
  drawPlan();
  initHelper();
  let saved = "calc";
  try { saved = localStorage.getItem("tab") || "calc"; } catch (e) {}
  showTab(saved);
})();
