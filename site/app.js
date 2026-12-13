// 정적 화면: site/data/*.json 만 읽는다 (서버 코드 없음)

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// 디스코드용 마크다운 중 쓰는 것만: **굵게**, [제목](<링크>), "-# 작은 글씨", \ 이스케이프
function mdLine(line) {
  let small = false;
  if (line.startsWith("-# ")) { small = true; line = line.slice(3); }
  const links = [];
  line = line.replace(/\[((?:\\.|[^\]])+)\]\(<?(https:\/\/[^)>\s]+)>?\)/g, (_, t, u) => {
    links.push([t.replace(/\\(.)/g, "$1"), u]);
    return `\u0000${links.length - 1}\u0000`;
  });
  let html = esc(line.replace(/\\(.)/g, "$1"))
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\u0000(\d+)\u0000/g, (_, i) =>
      `<a href="${esc(links[i][1])}" target="_blank" rel="noopener noreferrer">${esc(links[i][0])}</a>`);
  return small ? `<p class="small">${html}</p>` : `<p>${html}</p>`;
}

function renderCard(data) {
  document.getElementById("card-date").textContent = `(${data.date} 기준으로 만든 카드)`;
  document.getElementById("card").innerHTML = data.markdown.split("\n")
    .map(l => (l.trim() === "" ? '<div class="gap"></div>' : mdLine(l))).join("");
}

function signed(v) {
  return v == null ? "확인 못 함" : `${v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}%`;
}
function cls(v) { return v == null ? "" : v > 0 ? "pos" : v < 0 ? "neg" : ""; }

function renderBacktest(bt) {
  const runs = bt.runs;
  const c = bt.config;
  document.getElementById("bt-meta").textContent =
    `비교 대상 ${bt.universe_size}개 종목 · ${c.benchmark_name} 비교 · 매달 마지막 거래일에 다시 고름 · ` +
    `한쪽 비용 ${c.cost_per_side_pct}% · 계산 시각 ${bt.created.replace(/^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})$/, "$1-$2-$3 $4:$5")}`;

  const keys = Object.keys(runs[0].stats_text);
  const head = `<thead><tr><th>항목</th>${runs.map(r => `<th>RS ${r.threshold}점 이상</th>`).join("")}</tr></thead>`;
  const signedKeys = new Set(["총수익률", "연평균 수익률", "최대 낙폭", "코스피 총수익률", "코스피 연평균",
    "코스피 최대 낙폭", "투자한 달 평균 수익률"]);
  const body = keys.map(k => `<tr><td>${esc(k)}</td>${runs.map(r => {
    const raw = r.stats[k];
    const cl = signedKeys.has(k) && typeof raw === "number" ? cls(raw) : "";
    return `<td class="${cl}">${esc(r.stats_text[k])}</td>`;
  }).join("")}</tr>`).join("");
  const extra = [
    ["가장 자주 산 종목", r => r.top_holdings],
    ["마지막에 고른 종목", r => `${r.last_rebalance}: ${r.last_picks.join(", ") || "없음(현금)"}`],
  ].map(([label, f]) => `<tr><td>${label}</td>${runs.map(r => `<td style="white-space:normal;text-align:left">${esc(f(r))}</td>`).join("")}</tr>`).join("");
  document.getElementById("bt-table").innerHTML = head + `<tbody>${body}${extra}</tbody>`;

  document.getElementById("bt-extra").innerHTML = runs.map(r => `
    <details><summary>RS ${r.threshold}점 이상 · 달별 기록 (${r.periods.length}달)</summary>
      <div class="table-wrap"><table>
        <thead><tr><th>리밸런싱 날</th><th>그달 수익률</th><th>${esc(c.benchmark_name)}</th><th style="text-align:left">고른 종목</th></tr></thead>
        <tbody>${r.periods.slice().reverse().map(p => `<tr><td>${p.date}</td>
          <td class="${cls(p.ret)}">${signed(p.ret)}</td><td class="${cls(p.bench_ret)}">${signed(p.bench_ret)}</td>
          <td style="text-align:left;white-space:normal">${esc(p.picks.join(", ") || "현금")}</td></tr>`).join("")}</tbody>
      </table></div>
    </details>`).join("");

  const dropped = bt.dropped && bt.dropped.length ? ` 가격을 받지 못해 뺀 종목: ${bt.dropped.join(", ")}.` : "";
  document.getElementById("bt-notes").textContent =
    "주의: 비교 대상이 '지금' 대형주인 종목들이라, 과거에 크게 오른 종목이 미리 들어가 있어요(생존 편향). " +
    "실제로 그때 이 전략을 썼다면 성적이 이보다 낮았을 가능성이 커요." + dropped;
}

function renderBookCompare(bc) {
  document.getElementById("bc-meta").textContent =
    `기간 ${bc.period} · 같은 ${bc.universe_size}개 종목 · 수수료와 세금 왕복 ${bc.round_trip_cost_pct}% · ` +
    `그날 종가까지 보고 다음 거래일 시가에 매매 · 금액 없이 %로만`;
  const pct = (v, signed = true) => v == null ? "—" : `${signed && v >= 0 ? "+" : ""}${(v * 100).toFixed(1)}%`;
  const head = "<thead><tr><th>전략</th><th>총수익률</th><th>연평균</th><th>최대 낙폭</th>" +
    "<th>승률</th><th>손익비</th><th>거래 횟수</th></tr></thead>";
  const body = bc.rows.map(r => {
    const bench = r.key === "bench";
    const name = bench ? `<strong>${esc(r.name)}</strong>` : esc(r.name);
    return `<tr${bench ? ' class="bench"' : ""}><td style="white-space:normal">${name}</td>
      <td class="${cls(r["총수익률"])}">${pct(r["총수익률"])}</td>
      <td class="${cls(r["연평균 수익률"])}">${pct(r["연평균 수익률"])}</td>
      <td class="${cls(r["최대 낙폭"])}">${pct(r["최대 낙폭"])}</td>
      <td>${pct(r["승률"], false)}</td>
      <td>${r["손익비"] == null ? "—" : r["손익비"].toFixed(2)}</td>
      <td>${r["거래 횟수"].toLocaleString("ko-KR")}회</td></tr>`;
  }).join("");
  document.getElementById("bc-table").innerHTML = head + `<tbody>${body}</tbody>`;
  const list = (id, items) => { document.getElementById(id).innerHTML = items.map(x => `<li>${esc(x)}</li>`).join(""); };
  list("bc-interp", bc.interpretations);
  list("bc-common", bc.common_rules);
  list("bc-caveats", [
    `비교 대상 ${bc.universe_size}개는 '지금' 대형주예요. 10년 전에는 작았다가 크게 오른 종목이 미리 들어가 있어서(생존 편향), 모든 전략의 성적이 실제보다 좋게 나올 수 있어요.`,
    ...bc.concentration,
  ]);
}

async function load(path) {
  const res = await fetch(path, { cache: "no-store" });
  if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`);
  return res.json();
}

load("data/card.json").then(renderCard).catch(e => {
  document.getElementById("card").textContent = "종목 카드를 불러오지 못했어요. " + e.message;
});
load("data/book_compare.json").then(renderBookCompare).catch(e => {
  document.getElementById("bc-meta").textContent = "비교표를 불러오지 못했어요. " + e.message;
});
load("data/backtest.json").then(renderBacktest).catch(e => {
  document.getElementById("bt-meta").textContent = "성적표를 불러오지 못했어요. " + e.message;
});
