// 질문 도우미 — 정해진 질문에 web/data/*.json 값으로만 답한다. AI 아님, 외부 호출 없음.
// app.js의 D, $, fmt, esc, pad, computeArrival, showTab을 같이 쓴다. 데이터를 다 읽은 뒤 app.js가 initHelper()를 부른다.
function initHelper() {
  const fab = $("#qaFab"), box = $("#qaBox"), log = $("#qaLog"), menu = $("#qaMenu");
  const LINES = ["국내", "국제"];
  const hourName = (h) => `${pad(h)}시대`;
  // 받침 있으면 "은", 없으면 "는"
  const topic = (w) => ((w.charCodeAt(w.length - 1) - 0xac00) % 28 ? "은" : "는");
  const outlierNote = () => ((D.sum.outlier_days || []).length ? ` 저시정으로 지연이 급증한 이상일(${D.sum.outlier_days.join(", ")})도 포함한 값이에요.` : "");
  const periodNote = () => `${D.sum.period[0]} ~ ${D.sum.period[1]}, ${D.sum.days}일 기준.`;

  // ── 말풍선 ──
  function add(cls, html) {
    const el = document.createElement("div");
    el.className = `qa-msg ${cls}`;
    el.innerHTML = html;
    log.appendChild(el);
    return el;
  }
  // 질문이 맨 위에 오게 스크롤해 긴 답도 처음부터 읽히게 한다
  const reveal = (el) => { log.scrollTop = el.offsetTop - log.offsetTop - 8; };
  const answer = (html, src) => add("bot", html + (src ? `<p class="qa-src">${src}</p>` : ""));
  function chips(parent, items) {
    const row = document.createElement("div");
    row.className = "qa-chips";
    items.forEach(([label, fn]) => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "qa-chip"; b.textContent = label;
      b.addEventListener("click", () => { const q = add("me", esc(label)); fn(); reveal(q); });
      row.appendChild(b);
    });
    parent.appendChild(row);
  }

  // ── 답변 ──
  function askArrival() {
    const el = answer("출발 날짜와 시각, 노선을 알려 주세요.");
    const f = document.createElement("form");
    f.className = "qa-form";
    f.innerHTML = `
      <label>날짜 <input type="date" name="date" required></label>
      <label>출발 시각 <input type="time" name="time" required></label>
      <label>노선 <select name="line">${LINES.map((l) => `<option value="${l}">${l}선</option>`).join("")}</select></label>
      <button type="submit" class="qa-go">도착 시각 보기</button>`;
    f.date.value = $("#cDate").value; f.time.value = $("#cTime").value;
    f.line.value = document.querySelector('input[name="cLine"]:checked').value;
    f.addEventListener("submit", (e) => {
      e.preventDefault();
      const date = f.date.value, time = f.time.value, line = f.line.value;
      const r = computeArrival(date, time, line);
      const q = add("me", `${esc(date)} ${esc(time)} ${line}선`);
      const why = line === "국내"
        ? `공항 안에서 걸리는 시간 ${r.proc}분(${r.procScope}의 ${D.calc.constants.domestic.percentile}% 분위수)에 탑승구 마감 ${D.calc.constants.domestic.boarding_close_min}분과 여유 ${D.calc.constants.domestic.buffer_min}분을 더했어요.`
        : `국제선 기본 ${D.calc.constants.international.base_min}분에 혼잡 가산 ${r.add}분(${r.level})을 더했어요.`;
      const a = answer(`<b class="qa-big">${r.prevDay ? "전날 " : ""}${r.time}</b>까지 공항에 도착하세요. 출발 ${r.total}분 전이에요.<br>${why}`,
        "탑승 마감은 항공사 안내, 국제선 2시간 전은 한국공항공사 권고 기준이고, 여유 시간과 혼잡 가산은 직접 정한 값이에요. 이용하는 항공사 안내가 우선이에요.");
      chips(a, [["계산기에서 자세히 보기", () => {
        $("#cDate").value = date; $("#cTime").value = time;
        document.querySelector(`input[name="cLine"][value="${line}"]`).checked = true;
        calc(); close(); showTab("calc"); $("#calcResult").scrollIntoView({ behavior: "smooth", block: "center" });
      }]]);
      reveal(q);
    });
    el.appendChild(f);
  }

  function airlineOne(a) {
    const diff = a.rate - D.sum.delay_rate;
    const cmp = Math.abs(diff) < 1 ? "전체 평균과 비슷해요" : `전체 평균보다 ${fmt(Math.abs(diff), 1)}%p ${diff > 0 ? "높아요" : "낮아요"}`;
    answer(`<b>${esc(a.name)}</b>${topic(a.name)} 출발 ${fmt(a.n)}편 중 ${fmt(a.delayed)}편, <b>${fmt(a.rate, 1)}%</b>가 30분 넘게 늦게 출발했어요. ${cmp}(전체 ${fmt(D.sum.delay_rate, 1)}%).`,
      periodNote() + outlierNote() + " 지난 기록이라 다음 편이 늦는다는 뜻은 아니에요.");
  }
  function askAirline() {
    const list = D.dash.airline; // 80편 이상만, 지연율 높은 순
    const el = answer(`지연율이 높은 곳은 ${list.slice(0, 3).map((a) => `<b>${esc(a.name)}</b> ${fmt(a.rate, 1)}%`).join(", ")}이고, 가장 낮은 곳은 <b>${esc(list[list.length - 1].name)}</b> ${fmt(list[list.length - 1].rate, 1)}%예요. 항공사를 고르면 자세히 알려 드려요.`,
      periodNote() + " 출발 80편 이상인 항공사만 비교했어요." + outlierNote());
    chips(el, [...list.map((a) => [a.name, () => airlineOne(a)]),
      ["목록에 없어요", () => {
        const a = answer("출발편이 80편보다 적은 항공사는 몇 편만 늦어도 지연율이 크게 흔들려서 여기서는 비교하지 않아요. 항공사별 지연 탭에 참고용으로 정리해 두었어요.");
        chips(a, [["항공사별 표 보기", () => { close(); showTab("airline"); $("#airlineCard").scrollIntoView({ behavior: "smooth", block: "start" }); }]]);
      }]]);
  }

  function askDelayTime() {
    const part = (line) => {
      const hs = Object.entries(D.calc.delay).filter(([k, v]) => k.startsWith(line) && v.n >= 50)
        .map(([k, v]) => ({ h: Number(k.split("-")[1]), ...v })).sort((a, b) => b.rate - a.rate);
      const t = (x) => `<b>${hourName(x.h)}</b> ${fmt(x.rate, 1)}%`;
      return `<li>${line}선: 높은 때 ${hs.slice(0, 2).map(t).join(", ")} / 낮은 때 ${hs.slice(-2).reverse().map(t).join(", ")}</li>`;
    };
    answer(`출발 시각대별로 30분 넘게 늦은 비율이에요.<ul>${LINES.map(part).join("")}</ul>`,
      periodNote() + " 출발 50편 이상인 시각대만 비교했어요." + outlierNote());
  }

  function askQuiet() {
    const el = answer("어느 노선이 궁금하세요?");
    chips(el, [
      ["국내선", () => {
        const hs = D.dash.staffing.hours.slice().sort((a, b) => a.p80 - b.p80);
        const t = (x) => `<b>${hourName(x.hour)}</b> ${fmt(x.p80, 1)}분`;
        answer(`공항 안에서 걸리는 시간이 짧은 때는 ${hs.slice(0, 3).map(t).join(", ")}이에요. 긴 때는 ${hs.slice(-3).reverse().map(t).join(", ")}이에요.`,
          `체크인부터 탑승까지 실측한 80% 분위수예요(측정 10건 중 8건은 이 시간 안). 표본 ${D.dash.staffing.min_n}건 이상인 시각대만 비교했어요.`);
      }],
      ["국제선", () => {
        // 실제로 국제선이 뜨는 시각대만
        const hs = D.dash.intl_priority.hours.filter((x) => (D.calc.delay[`국제-${x.hour}`] || {}).n >= 50).sort((a, b) => a.intl - b.intl);
        const t = (x) => `<b>${hourName(x.hour)}</b> ${fmt(x.intl)}명`;
        answer(`예상 탑승객이 적은 때는 ${hs.slice(0, 3).map(t).join(", ")}이에요. 많은 때는 ${hs.slice(-3).reverse().map(t).join(", ")}이에요.`,
          `국제선은 소요시간 실측이 없어서 공사의 예상 탑승객 수(${fmt(D.dash.intl_priority.days)}일 평균)로 비교했어요. 실제 대기시간은 아니에요.`);
      }],
    ]);
  }

  function askRain() {
    const get = (s) => D.dash.weather_types.rows.find((x) => x.state === s);
    const wet = get("비"), dry = get("비 없음"), fog = D.dash.weather_types.rows.filter((x) => x.state.startsWith("안개"));
    if (!wet || !dry) { answer("비 온 날과 안 온 날을 비교할 자료가 부족해요."); return; }
    const diff = wet.rate - dry.rate;
    const head = Math.abs(diff) < 2 ? "이번 기간에는 거의 차이가 없었어요." : `비가 온 때가 ${fmt(Math.abs(diff), 1)}%p ${diff > 0 ? "높았어요" : "낮았어요"}.`;
    answer(`${head} 출발 전 3시간 안에 비가 온 편은 <b>${fmt(wet.rate, 1)}%</b>, 안 온 편은 <b>${fmt(dry.rate, 1)}%</b>가 늦었어요.` +
      (fog.length ? ` 안개는 달라요. ${fog.map((x) => `${esc(x.state)} ${fmt(x.n)}편 중 <b>${fmt(x.rate, 1)}%</b>`).join(", ")}가 늦었어요.` : ""),
      periodNote() + " 안개는 시정 1km 이하로 추정했고 며칠치뿐이라 조심해서 봐야 해요.");
  }

  function askChain() {
    const ch = D.dash.chain, a = ch.all;
    const el = answer(`앞 비행기가 ${ch.late_arr_min}분 넘게 늦게 도착하면 다음 출발편의 <b>${fmt(a.late.rate, 1)}%</b>가 지연됐어요. 그렇지 않으면 <b>${fmt(a.ok.rate, 1)}%</b>였어요.`,
      `왕복으로 추정한 ${fmt(a.pairs)}편 기준이에요. 기체 번호가 공개되지 않아 같은 비행기인지는 추정이에요.`);
    chips(el, [["연쇄 지연 자세히 보기", () => { close(); showTab("airline"); $("#chainCard").scrollIntoView({ behavior: "smooth", block: "start" }); }]]);
  }

  function askStaff() {
    const sf = D.dash.staffing;
    const over = sf.hours.filter((x) => x.increase_pct > 0).sort((a, b) => b.p80 - a.p80);
    const el = answer(over.length
      ? `국내선은 ${over.map((x) => `<b>${hourName(x.hour)}</b>(${fmt(x.p80, 1)}분)`).join(", ")} 순이에요. 소요시간 80% 분위수가 목표 ${fmt(sf.target_p80, 1)}분을 넘는 시각대예요.`
      : `목표 ${fmt(sf.target_p80, 1)}분을 뚜렷하게 넘는 시각대가 없어요.`,
      "국제선은 소요시간 실측이 없어 필요한 인원을 계산할 수 없어요.");
    chips(el, [["대시보드에서 보기", () => { close(); showTab("dash"); window.scrollTo({ top: 0, behavior: "smooth" }); }]]);
  }

  function askSource() {
    answer(`한국공항공사 공공 API로 모은 김해공항 출발 ${fmt(D.sum.departures)}편과 국내선 소요시간 실측 ${fmt(D.calc.proc_overall.n)}건이에요. 예정보다 <b>30분</b> 넘게 늦게 이륙하면 지연으로 봤어요. 전체 지연율은 <b>${fmt(D.sum.delay_rate, 1)}%</b>예요.`,
      `${periodNote()} 갱신 ${D.sum.generated_at}. 이륙 시각 기준이라 국토부 공식 지연율과 바로 비교할 수 없어요. 이 도우미는 AI가 아니라 정해진 질문에 분석 결과를 찾아 답해요.`);
  }

  // ── 열고 닫기 ──
  function open() { box.hidden = false; fab.setAttribute("aria-expanded", "true"); fab.classList.add("on"); $("#qaClose").focus(); }
  function close() { box.hidden = true; fab.setAttribute("aria-expanded", "false"); fab.classList.remove("on"); }
  fab.addEventListener("click", () => (box.hidden ? open() : close()));
  $("#qaClose").addEventListener("click", () => { close(); fab.focus(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !box.hidden) { close(); fab.focus(); } });

  answer("안녕하세요! 김해공항 출발편에 대해 궁금한 것을 아래에서 골라 주세요.");
  chips(menu, [
    ["몇 시까지 공항에 가요?", askArrival],
    ["어느 항공사가 자주 늦어요?", askAirline],
    ["언제 지연이 많아요?", askDelayTime],
    ["덜 붐비는 시간은요?", askQuiet],
    ["비 오면 더 늦어요?", askRain],
    ["앞 비행기가 늦으면요?", askChain],
    ["창구는 언제 늘려야 해요?", askStaff],
    ["어떤 데이터예요?", askSource],
  ]);
  fab.hidden = false;
}
