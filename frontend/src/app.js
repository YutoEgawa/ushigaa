import { careerGroups, isChairSpeech, speechExcerpt, speechTopics } from "./detail-text.js";

const configuredApiBase = window.USHIGA_API_BASE || "";
const isLocalFrontend = ["127.0.0.1", "localhost"].includes(window.location.hostname);
const API_BASE =
  isLocalFrontend && configuredApiBase.includes("api.ushigaa.com")
    ? "http://127.0.0.1:8000/v1"
    : configuredApiBase || "http://127.0.0.1:8000/v1";
const BRAND_NAME = "ウシガー";
const QUESTION_PAGE_SIZE = 50;
const QUESTIONS_PER_COMMITTEE = 3;
const COMMITTEE_LIST_SIZE = 5;
const REQUEST_TIMEOUT_MS = 30000;
const SLOW_NOTICE_MS = 5000;
const MAX_SUGGESTIONS = 100;
// 末尾に付けると「その文字を含むものすべて」を表す（例: 東京*）。URLにもこの形で残る。
const PARTIAL_MARK = "*";

const gaugeColors = ["#38D5FF", "#A7F83B", "#FFBE3D", "#B985FF", "#FF6B45", "#35E0A1", "#6F8CFF"];
let state = readState();
let apiOffline = false;
// 画面を切り替えるたびに更新し、前の画面の読み込みを中断する。
let screenController = new AbortController();
// 政党・選挙区の候補。null は読み込み前、false は取得失敗。
const filterOptions = { party: null, district: null };
const root = document.querySelector("#root");

window.addEventListener("popstate", () => {
  state = readState();
  render();
});

render();

function readState() {
  const params = new URLSearchParams(window.location.search);
  const view = params.get("view") || "top";
  return {
    view,
    q: params.get("q") || "",
    house: params.get("house") || "all",
    party: params.get("party") || "",
    district: params.get("district") || "",
    parties: readListParam(params, "parties", params.get("party")),
    districts: readListParam(params, "districts", params.get("district")),
    ageMin: params.get("age_min") || "",
    ageMax: params.get("age_max") || "",
    electionMin: params.get("election_min") || "",
    electionMax: params.get("election_max") || "",
    questionMin: params.get("question_min") || "",
    questionMax: params.get("question_max") || "",
    governmentRole: params.get("government_role") || "all",
    proportional: params.get("proportional") || "all",
    id: params.get("id") || ""
  };
}

function navigate(next) {
  const params = new URLSearchParams();
  if (next.view && next.view !== "top") params.set("view", next.view);
  if (next.q) params.set("q", next.q);
  if (next.house && next.house !== "all") params.set("house", next.house);
  setListParam(params, "parties", next.parties ?? (next.party ? [next.party] : []));
  setListParam(params, "districts", next.districts ?? (next.district ? [next.district] : []));
  if (next.ageMin) params.set("age_min", next.ageMin);
  if (next.ageMax) params.set("age_max", next.ageMax);
  if (next.electionMin) params.set("election_min", next.electionMin);
  if (next.electionMax) params.set("election_max", next.electionMax);
  if (next.questionMin) params.set("question_min", next.questionMin);
  if (next.questionMax) params.set("question_max", next.questionMax);
  if (next.governmentRole && next.governmentRole !== "all") params.set("government_role", next.governmentRole);
  if (next.proportional && next.proportional !== "all") params.set("proportional", next.proportional);
  if (next.id) params.set("id", next.id);
  const query = params.toString();
  history.pushState(null, "", query ? `?${query}` : location.pathname);
  state = readState();
  render();
  window.scrollTo(0, 0);
}

function readListParam(params, key, fallback = "") {
  const value = params.get(key) || fallback || "";
  return value.split(",").map((item) => item.trim()).filter(Boolean);
}

function setListParam(params, key, values) {
  const uniqueValues = [...new Set((values || []).filter(Boolean))];
  if (uniqueValues.length) params.set(key, uniqueValues.join(","));
}

class RequestError extends Error {
  constructor(kind) {
    super(kind);
    this.kind = kind;
  }
}

async function request(path, { signal, timeoutMs = REQUEST_TIMEOUT_MS } = {}) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) abort();
  signal?.addEventListener("abort", abort);
  let timedOut = false;
  const timer = timeoutMs
    ? setTimeout(() => {
        timedOut = true;
        abort();
      }, timeoutMs)
    : null;
  try {
    const response = await fetch(`${API_BASE}${path}`, { signal: controller.signal });
    if (!response.ok) throw new RequestError(response.status === 404 ? "not-found" : "server");
    return await response.json();
  } catch (error) {
    if (error instanceof RequestError) throw error;
    if (timedOut) throw new RequestError("timeout");
    throw new RequestError(navigator.onLine === false ? "offline" : "server");
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener("abort", abort);
  }
}

// トップページと「国会での活動」用。失敗しても画面を止めず、代わりの値を返す。
async function api(path, fallback) {
  try {
    const data = await request(path, { timeoutMs: 0 });
    apiOffline = false;
    return data;
  } catch {
    apiOffline = true;
    return fallback;
  }
}

function errorMessage(error) {
  return {
    offline: "インターネットにつながっていないようです。接続を確認してから、もう一度お試しください。",
    timeout: "時間がかかりすぎたため、読み込みを中断しました。もう一度お試しください。",
    "not-found": "この議員の情報は見つかりませんでした。"
  }[error?.kind] || "ただいま情報を取得できません。少し待ってから、もう一度お試しください。";
}

// 読み込み中、5秒後の案内、失敗時の再試行をまとめて扱う。
async function loadInto(slot, { signal, loadingHtml, load, show, onError, retry }) {
  slot.innerHTML = loadingHtml;
  slot.setAttribute("aria-busy", "true");
  const slowTimer = setTimeout(() => {
    const notice = slot.querySelector("[data-slow-notice]");
    if (notice) notice.textContent = "初回は時間がかかることがあります。このままお待ちください。";
  }, SLOW_NOTICE_MS);
  try {
    const data = await load();
    if (signal.aborted) return;
    show(data);
  } catch (error) {
    if (signal.aborted) return;
    if (!(error instanceof RequestError)) console.error(error);
    onError?.(error);
    slot.innerHTML = errorState(error);
    slot.querySelector("[data-retry]")?.addEventListener(
      "click",
      retry || (() => loadInto(slot, { signal, loadingHtml, load, show, onError, retry }))
    );
    slot.querySelector("[data-to-search]")?.addEventListener("click", () => navigate({ view: "search" }));
  } finally {
    clearTimeout(slowTimer);
    slot.removeAttribute("aria-busy");
  }
}

function errorState(error) {
  return `
    <div class="error-state" role="alert">
      <p>${escapeHtml(errorMessage(error))}</p>
      ${
        error?.kind === "not-found"
          ? `<button class="secondary-button" type="button" data-to-search>検索へ戻る</button>`
          : `<button class="primary-button" type="button" data-retry>再試行</button>`
      }
    </div>
  `;
}

function inlineLoading(message) {
  return `
    <div class="inline-loading" role="status">
      <div class="scan-bars" aria-hidden="true"><span></span><span></span><span></span><span></span><span></span></div>
      <p>${escapeHtml(message)}</p>
      <p class="slow-notice" data-slow-notice></p>
    </div>
  `;
}

async function listLegislators({
  q = "",
  house = "all",
  party = "",
  district = "",
  questionMin = "",
  questionMax = "",
  governmentRole = "all",
  limit = 24,
  offset = 0
} = {}, signal) {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (q) params.set("q", q);
  if (house !== "all") params.set("house", house);
  if (party) params.set("party", party);
  if (district) params.set("district", district);
  if (questionMin !== "") params.set("question_count_min", questionMin);
  if (questionMax !== "") params.set("question_count_max", questionMax);
  if (governmentRole !== "all") params.set("government_role", governmentRole);
  return request(`/legislators?${params}`, { signal });
}

async function listFilteredLegislators(filters, signal) {
  const { q, house, parties, districts, questionMin, questionMax, governmentRole, proportional } = filters;
  const needsLocalFilter =
    parties.length > 1 ||
    districts.length > 1 ||
    [...parties, ...districts].some(isPartialToken) ||
    filters.ageMin ||
    filters.ageMax ||
    filters.electionMin ||
    filters.electionMax ||
    questionMin !== "" ||
    questionMax !== "" ||
    governmentRole !== "all" ||
    proportional !== "all";
  if (!needsLocalFilter) {
    return listLegislators({ q, house, party: parties[0] || "", district: districts[0] || "", limit: 50 }, signal);
  }
  const query = {
    // 「東京」のような選挙区の部分一致だけなら、先にAPI側で候補を減らして通信回数を抑える。
    q: q || districtKeyword(districts),
    house,
    party: parties.length === 1 && !isPartialToken(parties[0]) ? parties[0] : "",
    district: districts.length === 1 && !isPartialToken(districts[0]) ? districts[0] : "",
    questionMin,
    questionMax,
    governmentRole,
    limit: 100
  };
  let items = [];
  let total = 0;
  do {
    const page = await listLegislators({ ...query, offset: items.length }, signal);
    if (!page.items.length) break;
    items = items.concat(page.items);
    total = page.count ?? items.length;
  } while (items.length < total);
  const filteredItems = items.filter((item) => matchesAdvancedFilters(item, filters));
  return { items: filteredItems, count: filteredItems.length };
}

function districtKeyword(districts) {
  if (districts.length !== 1 || !isPartialToken(districts[0])) return "";
  const text = tokenText(districts[0]).replace(/(\d)区$/, "$1");
  return text.length <= 50 && /^[\p{L}\p{N}ー]+$/u.test(text) ? text : "";
}

async function getLegislator(id, signal) {
  return request(`/legislators/${encodeURIComponent(id)}`, { signal });
}

async function listLegislatorQuestions(id, { limit = QUESTION_PAGE_SIZE, offset = 0, signal } = {}) {
  return request(`/legislators/${encodeURIComponent(id)}/questions?from=2023-01-01&limit=${limit}&offset=${offset}`, { signal });
}

async function listLegislatorQuestionTopicRankings(id, signal) {
  return request(`/legislators/${encodeURIComponent(id)}/question-topic-rankings?from=2023-01-01`, { signal });
}

async function listQuestionTopicTopRankings() {
  return api("/kokkai/question-topic-rankings?from=2023-01-01&limit=10", {
    items: [],
    from_date: "2023-01-01",
    unit: "question_group"
  });
}

// 候補は一度取得したら使い回す。取得できなくても、入力した文字のまま検索できる。
function loadFilterOptions() {
  for (const [kind, path] of [["party", "/parties"], ["district", "/districts"]]) {
    if (filterOptions[kind]) continue;
    filterOptions[kind] = null;
    request(path)
      .then((items) => {
        filterOptions[kind] = items;
      })
      .catch(() => {
        filterOptions[kind] ||= false;
      })
      .finally(() => {
        document.querySelectorAll(`[data-suggest-kind="${kind}"]`).forEach((group) => group.dispatchEvent(new Event("optionschange")));
      });
  }
}

async function getPowerMap() {
  return api("/power-map", null);
}

async function listFeaturedFreshmen(limit = 3) {
  return api(`/featured-freshmen?limit=${limit}`, []);
}

async function render() {
  screenController.abort();
  screenController = new AbortController();
  const { signal } = screenController;
  root.innerHTML = `
    <div class="app-shell">
      ${siteHeader()}
      <main class="page-frame" id="page"></main>
      ${siteFooter()}
    </div>
  `;
  bindHeader(signal);
  if (state.view === "search") await renderSearch(signal);
  else if (state.view === "detail" && state.id) await renderDetail(signal);
  else if (state.view === "activity") await renderActivity(signal);
  else if (state.view === "about") renderAbout();
  else if (state.view === "contact") renderContact();
  else if (state.view === "terms") renderTerms();
  else if (state.view === "privacy") renderPrivacy();
  else await renderTop(signal);
}

function siteHeader() {
  return `
    <header class="site-header">
      <button class="brand-button" data-nav="top">${BRAND_NAME}</button>
      <nav class="site-nav" id="site-nav" aria-label="Primary navigation">
        <button class="nav-link ${state.view === "top" || state.view === "search" || state.view === "detail" ? "is-active" : ""}" data-nav="top">議員検索</button>
        <button class="nav-link ${state.view === "activity" ? "is-active" : ""}" data-nav="activity">国会での活動</button>
        <button class="nav-link ${state.view === "about" ? "is-active" : ""}" data-nav="about">ウシガーについて</button>
        <button class="nav-link ${state.view === "contact" ? "is-active" : ""}" data-nav="contact">問い合わせ</button>
      </nav>
      <button class="menu-button" type="button" aria-label="メニュー" aria-expanded="false" aria-controls="site-nav">☰</button>
    </header>
  `;
}

function siteFooter() {
  return `
    <footer class="site-footer">
      <div>
        <strong>${BRAND_NAME}</strong>
        <span>公開情報を整理する国会議員データベース</span>
      </div>
      <nav aria-label="Footer navigation">
        <button class="footer-link" data-nav="terms">利用規約</button>
        <button class="footer-link" data-nav="privacy">プライバシーポリシー</button>
      </nav>
    </footer>
  `;
}

function bindHeader(signal) {
  const header = document.querySelector(".site-header");
  const menuButton = header.querySelector(".menu-button");
  const setMenuOpen = (isOpen) => {
    header.classList.toggle("is-menu-open", isOpen);
    menuButton.setAttribute("aria-expanded", String(isOpen));
    menuButton.textContent = isOpen ? "×" : "☰";
  };
  menuButton.addEventListener("click", () => setMenuOpen(!header.classList.contains("is-menu-open")));
  document.addEventListener("click", (event) => {
    if (!header.contains(event.target)) setMenuOpen(false);
  }, { signal });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !header.classList.contains("is-menu-open")) return;
    setMenuOpen(false);
    menuButton.focus();
  }, { signal });
  document.querySelectorAll("[data-nav]").forEach((button) => {
    button.addEventListener("click", () => navigate({ view: button.dataset.nav }));
  });
}

async function renderTop(signal) {
  const page = document.querySelector("#page");
  page.className = "page-frame top-page";
  page.innerHTML = `
    ${topPageTabs("search")}
    <div data-top-banner>${fallbackBanner()}</div>
    <section class="top-control-row">
      ${commandSearch()}
      ${quickSearchPanel()}
    </section>
    <section class="power-map-strip" aria-label="勢力図">${powerMapLoadingPanels(true)}</section>
    <section class="hud-panel featured-freshmen-panel">
      <div class="panel-title">注目の大型新人議員</div>
      <p class="panel-note">最新データを読み込み中です。</p>
      <div class="featured-grid">${loadingCards("大型新人議員を読み込み中です。")}</div>
    </section>
    <section class="hud-panel top-intro-panel" aria-label="ウシガーの説明">
      <div>
        <p class="panel-title">WHAT IS USHIGAA?</p>
        <p>ウシガーは、国会議員のプロフィール、所属、選挙区、経歴、政治勢力図を公開情報からまとめて検索できる政治家データベースです。</p>
      </div>
      <button class="secondary-button" id="top-about-link" type="button">ウシガーについて</button>
    </section>
  `;
  bindCommandSearch();
  bindTopPageTabs();
  bindQuickSearch();
  bindTopIntro();
  loadFilterOptions();

  const [powerMap, featuredFreshmen] = await Promise.all([getPowerMap(), listFeaturedFreshmen(3)]);
  if (signal.aborted) return;
  // 入力中の検索条件が消えないよう、読み込んだ部分だけを差し替える。
  page.querySelector("[data-top-banner]").innerHTML = fallbackBanner();
  page.querySelector(".power-map-strip").innerHTML = powerMap
    ? `${gauge(powerMap.shugiin)}${gauge(powerMap.sangiin)}`
    : powerMapLoadingPanels(false);
  page.querySelector(".featured-freshmen-panel .panel-note").textContent = "当選1回目の議員からランダムに表示しています。";
  page.querySelector(".featured-grid").innerHTML = featuredFreshmenCards(featuredFreshmen);
  bindOpenDetails();
}

async function renderActivity(signal) {
  const page = document.querySelector("#page");
  renderActivityContent(page, null, true);
  const rankings = await listQuestionTopicTopRankings();
  if (signal.aborted) return;
  renderActivityContent(page, rankings);
}

function renderActivityContent(page, rankings, isLoading = false) {
  page.className = "page-frame activity-page";
  page.innerHTML = `
    ${topPageTabs("activity")}
    ${fallbackBanner()}
    <section class="activity-hero">
      <p class="panel-title">KOKKAI ACTIVITY</p>
      <h1>国会での活動</h1>
      <p>2023年以降の国会質疑について、委員会ごとに発言量の多い政治家を表示しています。</p>
    </section>
    <section class="activity-ranking-grid">
      ${activityRankingList(rankings, isLoading)}
    </section>
  `;
  bindTopPageTabs();
  bindOpenDetails();
}

function topPageTabs(active) {
  return `
    <nav class="top-page-tabs" aria-label="トップページの表示切替">
      <button class="top-page-tab ${active === "search" ? "is-active" : ""}" type="button" data-nav="top">議員検索</button>
      <button class="top-page-tab ${active === "activity" ? "is-active" : ""}" type="button" data-nav="activity">国会での活動</button>
    </nav>
  `;
}

function bindTopPageTabs() {
  document.querySelectorAll(".top-page-tab[data-nav]").forEach((button) => {
    button.addEventListener("click", () => navigate({ view: button.dataset.nav }));
  });
}

function activityRankingList(rankings, isLoading) {
  if (isLoading) return loadingCards("委員会ごとのランキングを読み込み中です。");
  const items = rankings?.items || [];
  if (!items.length) return `<div class="empty-state">ランキングデータを読み込めませんでした。</div>`;
  return items.map(activityTopicRankingCard).join("");
}

function activityTopicRankingCard(topic) {
  return `
    <article class="hud-panel activity-ranking-card">
      <div class="activity-ranking-head">
        <div>
          <p class="panel-title">${topic.total_legislators}人が質疑</p>
          <h2>${escapeHtml(topic.topic)}</h2>
        </div>
      </div>
      <ol class="activity-ranking-list">
        ${(topic.items || []).map(activityRankingRow).join("")}
      </ol>
    </article>
  `;
}

function activityRankingRow(item) {
  return `
    <li>
      <span>${item.rank}位</span>
      <button class="activity-ranking-name" type="button" data-open="${escapeHtml(item.legislator_id)}">${escapeHtml(item.name_kanji)}</button>
      <span>${escapeHtml(item.party_name || "")}</span>
      <strong>${item.question_count}回</strong>
    </li>
  `;
}

function powerMapLoadingPanels(isLoading) {
  const message = isLoading ? "勢力図を読み込み中です。" : "勢力図を読み込めませんでした。";
  return `
    <section class="hud-panel gauge-panel">
      <div class="panel-title">衆議院 勢力図</div>
      <div class="loading-state">${message}</div>
    </section>
    <section class="hud-panel gauge-panel">
      <div class="panel-title">参議院 勢力図</div>
      <div class="loading-state">${message}</div>
    </section>
  `;
}

function loadingCards(message) {
  return `<div class="empty-state">${escapeHtml(message)}</div>`;
}

async function renderSearch(signal) {
  const filters = state;
  const page = document.querySelector("#page");
  page.className = "page-frame search-page";
  page.innerHTML = `
    <section class="hud-panel filter-panel search-filter-panel">
      <button class="secondary-button filter-toggle" type="button" data-toggle-filters aria-expanded="false" aria-controls="filter-body">条件を変更</button>
      <div class="filter-body" id="filter-body">
        <div class="panel-title">政治家を探す</div>
        ${searchFilterControls("result", filters)}
        <button class="primary-button" type="button" data-apply-filters>この条件で検索</button>
        <button class="secondary-button" type="button" data-clear>条件をクリア</button>
      </div>
    </section>
    <section class="hud-panel search-results">
      <div class="search-results-head">
        <div class="search-row">
          <input value="${escapeHtml(filters.q)}" placeholder="氏名・よみ・政党・選挙区で検索" aria-label="検索キーワード" id="result-search" />
          <button class="primary-button" type="button" data-apply-filters>検索</button>
        </div>
        <h1 class="result-heading" aria-live="polite"></h1>
      </div>
      <div class="results-list"></div>
    </section>
  `;
  const panel = page.querySelector(".search-filter-panel");
  const input = page.querySelector("#result-search");
  const submit = () => navigate({ view: "search", q: input.value.trim(), ...collectSearchFilters(panel) });
  input.addEventListener("keydown", (event) => {
    if (isEnter(event)) submit();
  });
  bindSearchFilterChips(".search-filter-panel", submit);
  page.querySelectorAll("[data-apply-filters]").forEach((button) => button.addEventListener("click", submit));
  page.querySelector("[data-clear]").addEventListener("click", () => navigate({ view: "search", q: filters.q, house: "all" }));
  page.querySelector("[data-toggle-filters]").addEventListener("click", (event) => {
    const isOpen = panel.classList.toggle("is-open");
    event.currentTarget.setAttribute("aria-expanded", String(isOpen));
    event.currentTarget.textContent = isOpen ? "条件を閉じる" : "条件を変更";
  });
  loadFilterOptions();

  const heading = page.querySelector(".result-heading");
  const results = page.querySelector(".results-list");
  const summary = filterSummary(filters);
  await loadInto(results, {
    signal,
    loadingHtml: searchLoadingState(),
    load: () => {
      heading.textContent = `${summary}｜検索中`;
      return listFilteredLegislators(filters, signal);
    },
    show: (data) => {
      heading.textContent = `${summary}｜${resultCountLabel(data)}`;
      results.innerHTML = searchResultList(data);
      bindOpenDetails();
    },
    onError: () => {
      heading.textContent = `${summary}｜表示できませんでした`;
    }
  });
}

function resultCountLabel(data) {
  const total = data.count ?? data.items.length;
  return total > data.items.length ? `${total}件中 ${data.items.length}件を表示` : `${total}件`;
}

function filterSummary(filters) {
  const labels = [
    filters.q ? `「${filters.q}」` : "",
    filters.house !== "all" ? houseLabel(filters.house) : "",
    filters.proportional === "proportional" ? "比例" : filters.proportional === "non_proportional" ? "比例以外" : "",
    filters.parties.map(tokenLabel).join("または"),
    filters.districts.map(tokenLabel).join("または"),
    rangeLabel(filters.ageMin, filters.ageMax, "", "歳"),
    rangeLabel(filters.electionMin, filters.electionMax, "当選", "回"),
    rangeLabel(filters.questionMin, filters.questionMax, "質疑", "回"),
    {
      has: "政府役職あり",
      none: "政府役職なし",
      prime_minister: "総理大臣経験あり",
      minister: "大臣経験あり",
      senior_vice_minister: "副大臣経験あり",
      parliamentary_vice_minister: "政務官経験あり"
    }[filters.governmentRole] || ""
  ].filter(Boolean);
  return labels.join("・") || "すべての議員";
}

function rangeLabel(min, max, prefix, unit) {
  if (min === "" && max === "") return "";
  if (min === max) return `${prefix}${min}${unit}`;
  if (max === "") return `${prefix}${min}${unit}以上`;
  if (min === "") return `${prefix}${max}${unit}以下`;
  return `${prefix}${min}〜${max}${unit}`;
}

function searchResultList(data) {
  return data.items.length
    ? data.items.map(rosterCard).join("")
    : `<div class="empty-state">条件に一致する議員が見つかりませんでした。</div>`;
}

function searchLoadingState() {
  return `
    <section class="search-loading" role="status">
      <div class="scan-core" aria-hidden="true"><span></span><i></i></div>
      <div class="scan-copy">
        <p class="panel-title">SEARCHING DATABASE</p>
        <h2>政治家データをスキャン中</h2>
        <p>条件に一致する議員を照合しています。</p>
        <p class="slow-notice" data-slow-notice></p>
      </div>
      <div class="scan-bars" aria-hidden="true">
        <span></span><span></span><span></span><span></span><span></span>
      </div>
    </section>
  `;
}

async function renderDetail(signal) {
  const { id } = state;
  const page = document.querySelector("#page");
  page.className = "page-frame detail-page";
  page.innerHTML = `
    <button class="back-link" type="button" data-back>← 検索結果へ戻る</button>
    <div data-profile></div>
    <div class="detail-rest is-waiting" data-rest>
      <div class="detail-side">
        <section class="hud-panel career-data">
          <h2>経歴</h2>
          <div data-career>${inlineLoading("経歴を読み込んでいます。")}</div>
        </section>
        <section class="hud-panel topic-ranking-data">
          <div class="question-header">
            <h2>質疑が多い委員会</h2>
            <span>2023年以降</span>
          </div>
          <div data-topics></div>
        </section>
      </div>
      <section class="hud-panel question-data">
        <div class="question-header">
          <h2>直近の国会質疑</h2>
          <span data-question-count></span>
        </div>
        <div class="question-body" data-questions></div>
      </section>
    </div>
  `;
  page.querySelector("[data-back]").addEventListener("click", () => history.back());
  const profile = page.querySelector("[data-profile]");
  const rest = page.querySelector("[data-rest]");
  const topics = page.querySelector("[data-topics]");
  const questions = page.querySelector("[data-questions]");
  await Promise.all([
    loadInto(profile, {
      signal,
      loadingHtml: `<section class="hud-panel detail-hero">${inlineLoading("議員の情報を読み込んでいます。")}</section>`,
      load: () => getLegislator(id, signal),
      show: (item) => {
        profile.innerHTML = profileHero(item);
        page.querySelector("[data-career]").innerHTML = careerContent(item);
        rest.classList.remove("is-waiting");
        profile.querySelectorAll("[data-jump]").forEach((button) => {
          button.addEventListener("click", () => page.querySelector(button.dataset.jump).scrollIntoView());
        });
      },
      // 本人の情報が出せないときは、委員会や質疑だけを残さずページ全体を再試行する。
      onError: () => {
        rest.hidden = true;
      },
      retry: () => render()
    }),
    loadInto(topics, {
      signal,
      loadingHtml: inlineLoading("委員会の情報を読み込んでいます。"),
      load: () => listLegislatorQuestionTopicRankings(id, signal),
      show: (data) => {
        topics.innerHTML = topicRankingList(data);
      }
    }),
    loadInto(questions, {
      signal,
      loadingHtml: inlineLoading("質疑の内容を読み込んでいます。"),
      load: () => listLegislatorQuestions(id, { signal }),
      show: (data) => {
        showQuestions(questions, { legislatorId: id, signal, items: data.items || [], total: data.count });
      }
    })
  ]);
}

function profileHero(item) {
  const age = calculateAge(item);
  return `
    <section class="hud-panel detail-hero">
      <div class="hero-name">
        <p class="hero-kana">${escapeHtml(item.name_kana || "")}</p>
        <h1>${escapeHtml(item.name_kanji)}</h1>
        <p class="hero-house">${houseLabel(item.house)}議員</p>
      </div>
      <dl class="hero-facts">
        ${heroFact("年齢", age)}
        ${heroFact("政党", item.party_name || "未確認")}
        ${heroFact("選出選挙区", districtDisplayName(item), districtKind(item))}
        ${heroFact("当選回数", formatElectionCount(item).replace(/\s|^当選/g, ""))}
      </dl>
    </section>
    <nav class="detail-jump" aria-label="ページ内の移動">
      <button type="button" data-jump=".career-data">経歴</button>
      <button type="button" data-jump=".topic-ranking-data">委員会</button>
      <button type="button" data-jump=".question-data">質疑</button>
    </nav>
  `;
}

function heroFact(label, value, note = "") {
  return `<div><dt>${label}</dt><dd>${escapeHtml(value)}${note ? `<small>${escapeHtml(note)}</small>` : ""}</dd></div>`;
}

function districtDisplayName(item) {
  if (!item.district_name) return "未設定";
  if (item.district_type === "proportional") {
    return item.house === "sangiin" && item.district_name === "比例" ? "比例（全国）" : item.district_name;
  }
  return item.house === "shugiin" && /\d$/.test(item.district_name) ? `${item.district_name}区` : item.district_name;
}

function districtKind(item) {
  if (!item.district_name) return "";
  if (item.district_type === "proportional") return "比例代表";
  return item.house === "shugiin" ? "小選挙区" : "選挙区";
}

function careerContent(item) {
  const groups = careerGroups(item.career_summary);
  if (!groups.length) {
    return `<p class="detail-note">公式プロフィールから経歴を取得でき次第、ここに表示します。</p>${sourceNote(item)}`;
  }
  return groups.map(careerGroup).join("") + sourceNote(item);
}

function careerGroup({ label, items, events }) {
  const dated = events.filter((event) => event.when);
  const undated = events.filter((event) => !event.when);
  const list = (texts) => `<ul class="career-list">${texts.map((text) => `<li>${escapeHtml(text)}</li>`).join("")}</ul>`;
  return `
    <div class="career-group">
      ${label ? `<h3>${escapeHtml(label)}</h3>` : ""}
      ${items.length ? list(items) : ""}
      ${
        dated.length
          ? `<dl class="career-timeline">${dated
              .map(({ when, text }) => `<div><dt>${escapeHtml(when)}</dt><dd>${escapeHtml(text)}</dd></div>`)
              .join("")}</dl>`
          : ""
      }
      ${undated.length ? `<p class="detail-note">就任時期未確認（順不同）</p>${list(undated.map(({ text }) => text))}` : ""}
    </div>
  `;
}

function sourceNote(item) {
  const url = item.career_source_url || item.profile_source_url;
  const label = sourceLabel(item.profile_source_type, item.house);
  return `
    <p class="detail-note career-source">
      出典: ${url ? `<a class="inline-link" href="${escapeHtml(url)}" target="_blank" rel="noreferrer">${label}</a>` : label}（確認日 ${escapeHtml(item.profile_source_checked_at || "未取得")}）
    </p>
  `;
}

function topicRankingList(data) {
  const items = [...(data.items || [])]
    .sort((a, b) => Number(b.current_count) - Number(a.current_count) || Number(a.current_rank) - Number(b.current_rank))
    .slice(0, COMMITTEE_LIST_SIZE);
  if (!items.length) {
    return `<p class="detail-note">2023年以降の質疑はまだありません。</p>`;
  }
  return `<ol class="topic-ranking-list">${items.map(topicRankingItem).join("")}</ol>`;
}

function topicRankingItem(item) {
  return `
    <li>
      <span class="topic-name">${escapeHtml(item.topic)}</span>
      <strong>${item.current_count}回</strong>
      <span class="topic-rank${Number(item.current_rank) <= 10 ? " is-top" : ""}">${item.total_legislators}人中 ${item.current_rank}位</span>
    </li>
  `;
}

function showQuestions(slot, view) {
  const { items, total } = view;
  const count = slot.closest(".question-data").querySelector("[data-question-count]");
  if (!items.length) {
    slot.innerHTML = `<p class="detail-note">保存済みの質疑データはまだありません。</p>`;
    count.textContent = "";
    return;
  }
  const rest = Math.max(0, (total || 0) - items.length);
  count.textContent = rest ? `新しい順に${items.length}件 / 全${total}件` : `${items.length}件`;
  slot.innerHTML = `
    <p class="detail-note">トピックは、発言の中の言葉を自動で抜き出したものです。</p>
    ${questionGroups(items).map((group) => questionGroup(group, rest > 0)).join("")}
    ${rest ? `<button class="secondary-button question-more-button" type="button" data-load-questions>以前の質疑を読み込む（残り${rest}件）</button>` : ""}
  `;
  slot.querySelectorAll("[data-more-in-group]").forEach((button) => {
    button.addEventListener("click", () => {
      const hidden = [...button.parentElement.querySelectorAll(".question-item[hidden]")];
      hidden.forEach((item) => {
        item.hidden = false;
      });
      hidden[0]?.querySelector("summary")?.focus({ preventScroll: true });
      button.remove();
    });
  });
  slot.querySelector("[data-load-questions]")?.addEventListener("click", (event) => loadMoreQuestions(slot, view, event.currentTarget));
}

async function loadMoreQuestions(slot, view, button) {
  button.disabled = true;
  button.textContent = "読み込み中";
  slot.querySelector("[data-more-error]")?.remove();
  try {
    const next = await listLegislatorQuestions(view.legislatorId, { offset: view.items.length, signal: view.signal });
    if (view.signal.aborted) return;
    const items = [...view.items, ...(next.items || [])];
    // 追加分がないときは、残りがない扱いにして同じ読み込みを繰り返さない。
    showQuestions(slot, { ...view, items, total: next.items?.length ? (next.count ?? view.total) : items.length });
  } catch (error) {
    if (view.signal.aborted) return;
    button.insertAdjacentHTML("beforebegin", `<p class="more-error" role="alert" data-more-error>${escapeHtml(errorMessage(error))}</p>`);
    button.disabled = false;
    button.textContent = "再試行";
  }
}

// 質疑は新しい順に届くので、委員会も直近の質疑が新しい順に並ぶ。分科会と公聴会は元の委員会にまとめる。
function questionGroups(items) {
  const groups = new Map();
  for (const item of items) {
    const name = String(item.name_of_meeting || "会議名未取得").replace(/(委員会)(?:第.+分科会|公聴会)$/, "$1");
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(item);
  }
  return [...groups].map(([name, questions]) => ({ name, questions }));
}

function questionGroup({ name, questions }, isPartial) {
  const rest = questions.length - QUESTIONS_PER_COMMITTEE;
  return `
    <section class="question-group">
      <h3>${escapeHtml(name)}<span>${isPartial ? "直近" : ""}${questions.length}件</span></h3>
      ${questions.map((item, index) => questionItem(item, name, index >= QUESTIONS_PER_COMMITTEE)).join("")}
      ${rest > 0 ? `<button class="text-button" type="button" data-more-in-group>この委員会の質疑をあと${rest}件表示</button>` : ""}
    </section>
  `;
}

function questionItem(item, groupName, isHidden) {
  const topics = speechTopics(item.speech);
  const isChair = isChairSpeech(item.speech);
  const meeting = item.name_of_meeting && item.name_of_meeting !== groupName ? item.name_of_meeting.replace(groupName, "") : "";
  // 話題を確実に取り出せないときは、見出しを作らず発言の抜粋をそのまま見せる。
  const headings = topics.length ? topics : isChair ? ["会議の進行役としての発言"] : [];
  return `
    <article class="question-item${headings.length ? "" : " is-excerpt"}"${isHidden ? " hidden" : ""}>
      <h4>
        <time datetime="${escapeHtml(item.date)}">${formatJapaneseDate(item.date)}${meeting ? `<small>${escapeHtml(meeting)}</small>` : ""}</time>
        ${headings.map((text) => `<span class="question-topic${topics.length ? "" : " is-plain"}">${escapeHtml(text)}</span>`).join("")}
      </h4>
      <p>${escapeHtml(speechExcerpt(item.speech))}</p>
      <details>
        <summary>全文を開く</summary>
        <div class="question-fulltext">${speechToHtml(item.speech)}</div>
      </details>
    </article>
  `;
}

function renderAbout() {
  const page = document.querySelector("#page");
  page.className = "page-frame content-page";
  page.innerHTML = `
    <section class="content-hero">
      <p class="panel-title">ウシガーについて</p>
      <h1 class="about-main-heading">もっとオープンで、もっと刺激的な政治を、僕たちの手に。</h1>
    </section>
    <section class="content-stack">
      ${storySection("このサイトの目的", [
        "僕たちはたくさんの人と関わって生きています。家族、友達、学校の先生、会社の同僚、お客さん、数え出したらキリがありません。政治家だって同じです。自分が何者で、これまで何をしてきて、これからどこに行こうとしているのかを、応援してくれる味方や一緒に頑張っている仲間、相容れない考えを持つ相手に知ってもらうことが正しい政治活動を促していきます。",
        "「ウシガー」という本サイトでは、政治家ひとりひとりがどんな人で、どんな活動をしているのか、可能な限り中立にまとめていきたいと考えています。"
      ])}
      ${storySection("利用者に注視してほしいこと", [
        "現時点では各政治家の基礎情報をまとめた簡易的なサイトとなっています。今後は、散逸している幅広い政治活動を可視化するため、SNSでの言論活動や不祥事の有無なども追加していきます。",
        `本サイトに掲載している情報は公式サイトやSNS、他メディアの情報などの公開情報を出典としています。誤りや古い情報がございましたら、大変恐れ入りますが${navInlineLink("お問い合わせ窓口", "contact")}までご連絡をいただきますようお願い申し上げます。`
      ], { allowHtml: true })}
    </section>
  `;
}

function renderContact() {
  const page = document.querySelector("#page");
  page.className = "page-frame content-page";
  page.innerHTML = `
    <section class="content-hero">
      <p class="panel-title">ウシガーに関する問い合わせ</p>
      <h1 class="contact-main-heading">ウシガーは暇な人間が有志で運営しています。本サイトの改善に繋がるご指摘やお問い合わせにつきましては、以下のフォームをご利用の上、contact@ushigaa.comまでご連絡をいただけますと幸いです。</h1>
    </section>
    <section class="contact-section">
      <form class="contact-form">
        <label>
          <span>お名前 <strong>必須</strong></span>
          <input name="name" autocomplete="name" required />
        </label>
        <label>
          <span>ご所属 <em>任意</em></span>
          <input name="organization" autocomplete="organization" />
        </label>
        <label>
          <span>お問い合わせの種類 <strong>必須</strong></span>
          <select name="type" required>
            <option value="">選択してください</option>
            <option value="wrong-info">誤った情報のご指摘</option>
            <option value="improvement">改善のご要望</option>
            <option value="other">その他、運営へのお問い合わせ</option>
          </select>
        </label>
        <label class="contact-detail-field">
          <span>お問い合わせの詳細 <strong>必須</strong></span>
          <textarea name="detail" rows="8" required></textarea>
        </label>
        <button class="primary-button contact-submit" type="submit">メールを作成する</button>
        <p class="form-note">送信ボタンを押すと、入力内容を反映したメール作成画面が開きます。宛先: contact@ushigaa.com</p>
      </form>
    </section>
  `;
  bindContactForm();
}

function renderTerms() {
  const page = document.querySelector("#page");
  page.className = "page-frame content-page";
  page.innerHTML = `
    <section class="content-hero">
      <p class="panel-title">利用規約</p>
      <h1>利用規約</h1>
    </section>
    <section class="content-stack terms-stack">
      ${storySection("1. 本規約の適用", [
        "本規約は、ウシガー運営者が提供するウェブサイト、データベース、検索機能、問い合わせフォーム、その他これらに付随する一切のサービス（以下、「本サービス」という。）の利用に適用されます。",
        "利用者は、本サイトを利用することにより、本規約の内容に同意したものとみなされます。"
      ])}
      ${storySection("2. 本サービスの内容", [
        "本サービスは、個別の政治家、個別の政党及び各議院に関する情報を提供するサービスを含みます。",
        "運営者は、利用者への事前通知なく、本サイトの内容、表示、機能、掲載項目、データ取得方針を変更、追加、停止または終了することがあります。"
      ])}
      ${storySection("3. 掲載情報と免責", [
        "ウシガーは既に公開されている情報をもとに政治家の情報を一元化するサービスです。掲載情報の正確性、完全性、最新性を保証するものではございませんので、重要な判断や引用を行う場合は必ず衆議院、参議院、政党公式HP、本人公式HPなど、一次情報を確認してください。本サイトに掲載されている情報を利用することによって生じた損害について、運営者は責任を負いかねますのでご了承ください。"
      ])}
      ${storySection("4. 禁止事項", [
        "利用者は、本サイトの利用にあたり、法令または公序良俗に反する行為、第三者または運営者の権利を侵害する行為、本サイトの運営を妨害する行為を行ってはなりません。",
        "虚偽情報の送信、なりすまし、不正アクセス、過度なアクセス、スクレイピングその他本サイトに過度な負荷をかける行為を禁止します。",
        "本サイトの情報を、誹謗中傷、差別的表現、違法行為、選挙関連法令に違反する行為、その他不適切な目的で利用することを禁止します。"
      ])}
      ${storySection("5. 知的財産権", [
        "本サービスを通じて提供される情報（映像・音声・文章・写真・ソフトウェアを含む）は、著作権、商標権、特許権、若しくは他の知的財産権及び法律により保護されるものとします。"
      ])}
      ${storySection("6. サービスの中断・終了", [
        "運営者は、保守、障害、外部サービスの停止、セキュリティ上の必要、その他運営上または技術上の理由により、利用者に事前通知することなく本サイトの全部または一部を中断、停止または終了することがあります。",
        "本サイトの中断、停止、終了または内容変更により利用者に損害が生じた場合であっても、運営者は責任を負いかねます。"
      ])}
      ${storySection("7. 利用者の責任", [
        "利用者は、本サービスの利用によって当社若しくは第三者に損害を与えた場合又は第三者との間で紛争が生じた場合には、自己の責任と負担により解決するものとします。"
      ])}
      ${storySection("8. 本規約の変更", [
        "運営者は、利用者の承諾を要することなく、本規約に新たな規定の追加又は変更を行うことができるものとします。なお、新たに追加又は変更される規定についても本規約の一部を構成するものとします。変更後の本規約については、本サービスが別途定める場合を除いて、オンライン上に表示した時点より、効力を生じるものとします。"
      ])}
      ${storySection("9. 準拠法・管轄", [
        "本規約は日本法に準拠します。",
        "本サイトまたは本規約に関して紛争が生じた場合、東京地方裁判所を第一審の専属的合意管轄裁判所とします。"
      ])}
    </section>
  `;
}

function renderPrivacy() {
  const page = document.querySelector("#page");
  page.className = "page-frame content-page";
  page.innerHTML = `
    <section class="content-hero">
      <p class="panel-title">プライバシーポリシー</p>
      <h1>プライバシーポリシー</h1>
    </section>
    <section class="content-stack terms-stack">
      ${storySection("1. 総則", [
        "運営者は、ユーザー等情報の保護実現のため、個人情報保護法及びその他関連する法令等を遵守し、個人情報を含むユーザー等情報の適切な取扱い及び保護に努めます。",
        "運営者が提携するサービス（以下「提携サービス」といいます。）を提供する事業者（以下「提携事業者」といいます。）により提供される提携サービスその他当社以外の者が提供するサービス（以下「外部サービス」といいます。）については、本ポリシーの規定は適用されません。提携サービスにおけるユーザー等情報の取扱いについては、当該提携サービスを提供する事業者が別途定めるプライバシーポリシー等をご参照ください。"
      ])}
      ${storySection("2. 取得する情報", [
        "ウシガーは、問い合わせフォームを通じて、お名前、ご所属、ご連絡先のメールアドレス、お問い合わせの種類、お問い合わせの詳細を取得する場合があります。",
        "本サイトの改善、不正利用防止、障害調査、セキュリティ確保のため、アクセス日時、IPアドレス、ブラウザ情報、端末情報、リファラー、Cookie等の識別子、閲覧ページなどの利用情報を取得する場合があります。"
      ])}
      ${storySection("3. 利用目的", [
        "取得した個人情報は、お問い合わせへの回答、掲載情報の確認・修正、本人確認、対応履歴の管理、本サイトの改善、運営上必要な連絡のために利用します。",
        "利用情報は、本サイトの利用状況の把握、表示や機能の改善、障害対応、不正アクセスその他不正利用の防止、セキュリティ確保のために利用します。",
        "なお、運営者は、ユーザー等本人の同意なく利用目的の範囲を超えてユーザー等情報を利用することはありません。"
      ])}
      ${storySection("4. 個人情報の管理", [
        "運営者は、取得した個人情報について、漏えい、滅失、毀損、不正アクセス等を防止するため、合理的な範囲で必要な安全管理措置を講じます。",
        "お問い合わせ内容の確認が完了した後も、対応履歴の確認、不正利用防止、サービス改善のために、合理的に必要な範囲で情報を保管する場合があります。"
      ])}
      ${storySection("5. 第三者提供", [
        "運営者は、法令に基づく場合、本人の同意がある場合、人の生命、身体又は財産の保護のために必要がある場合、その他個人情報保護法上認められる場合を除き、取得した個人情報を第三者に提供しません。"
      ])}
      ${storySection("6. 取扱いの委託", [
        "運営者は、問い合わせへの対応、メール送信、データ保管、アクセス解析、サイト運営その他本サービスの提供に必要な範囲で、ユーザー等情報の取扱いの全部又は一部を提携事業者その他外部サービスを提供する事業者に委託する場合があります。"
      ])}
      ${storySection("7. 開示・訂正・利用停止等", [
        "本人から、個人情報の開示、訂正、追加、削除、利用停止、第三者提供の停止等の請求があった場合、運営者は法令に従い、合理的な範囲で対応します。",
        "請求内容によっては、本人確認に必要な情報の提示をお願いする場合があります。"
      ])}
      ${storySection("8. プライバシーポリシーの変更", [
        "運営者は、必要に応じて本プライバシーポリシーを変更することがあります。変更後の内容は、本サイト上に表示した時点から効力を生じるものとします。"
      ])}
      ${storySection("9. 問い合わせ", [
        `個人情報の取り扱いに関するお問い合わせは、${navInlineLink("問い合わせフォーム", "contact")}からご連絡ください。`
      ], { allowHtml: true })}
    </section>
  `;
}

function commandSearch() {
  return `
    <section class="hud-panel command-search">
      <div class="panel-title">政治家を探す</div>
      <div class="search-row">
        <input id="command-q" placeholder="氏名・よみ・政党・選挙区で検索" aria-label="氏名・よみ・政党・選挙区で検索" />
        <button class="primary-button" type="button" data-command-submit>検索</button>
      </div>
      ${searchFilterControls("command")}
      <button class="primary-button command-submit-bottom" type="button" data-command-submit>この条件で検索</button>
    </section>
  `;
}

function bindCommandSearch() {
  const panel = document.querySelector(".command-search");
  const input = panel.querySelector("#command-q");
  const submit = () => navigate({ view: "search", q: input.value.trim(), ...collectSearchFilters(panel) });
  input.addEventListener("keydown", (event) => {
    if (isEnter(event)) submit();
  });
  panel.querySelectorAll("[data-command-submit]").forEach((button) => button.addEventListener("click", submit));
  bindSearchFilterChips(".command-search", submit);
}

// 日本語の変換を確定するEnterでは検索しない。
function isEnter(event) {
  return event.key === "Enter" && !event.isComposing && event.keyCode !== 229;
}

function quickSearchPanel() {
  return `
    <section class="hud-panel quick-search-panel">
      <div class="panel-title">クイック検索</div>
      <button class="secondary-button quick-action-button" type="button" data-quick-search="freshman">当選1回目の政治家を調べる</button>
      <button class="secondary-button quick-action-button" type="button" data-quick-search="under35">35歳未満の政治家を調べる</button>
      <button class="secondary-button quick-action-button" type="button" data-quick-search="multi-proportional">当選回数が複数かつ比例代表の政治家を調べる</button>
      <button class="secondary-button quick-action-button" type="button" data-quick-search="zero-questions">国会審議における活動が少ない政治家を調べる</button>
    </section>
  `;
}

function bindQuickSearch() {
  document.querySelectorAll("[data-quick-search]").forEach((button) => {
    button.addEventListener("click", () => {
      if (button.dataset.quickSearch === "freshman") {
        navigate({ view: "search", house: "all", electionMin: "1", electionMax: "1" });
        return;
      }
      if (button.dataset.quickSearch === "multi-proportional") {
        navigate({ view: "search", house: "all", electionMin: "2", proportional: "proportional" });
        return;
      }
      if (button.dataset.quickSearch === "zero-questions") {
        navigate({ view: "search", house: "all", electionMin: "2", questionMin: "0", questionMax: "0", governmentRole: "none" });
        return;
      }
      navigate({ view: "search", house: "all", ageMax: "34" });
    });
  });
}

function searchFilterControls(prefix, filters = {}) {
  return `
    <div class="advanced-search-grid">
      <fieldset class="filter-group filter-group-house">
        <legend>議院</legend>
        ${segmented(filters.house || "all")}
      </fieldset>
      <fieldset class="filter-group filter-group-proportional">
        <legend>比例</legend>
        ${proportionalSegmented(filters.proportional || "all")}
      </fieldset>
      ${suggestionGroup(prefix, "party", "政党", filters.parties, "例：自民、立憲")}
      ${suggestionGroup(prefix, "district", "選挙区", filters.districts, "例：東京、岡山1")}
      ${rangeGroup(`${prefix}-age`, "年齢", filters.ageMin, filters.ageMax, "歳")}
      ${rangeGroup(`${prefix}-election`, "当選回数", filters.electionMin, filters.electionMax, "回")}
      ${rangeGroup(`${prefix}-question`, "国会審議における近年の質疑回数", filters.questionMin, filters.questionMax, "回")}
      <fieldset class="filter-group">
        <legend>2023年以降の政府役職</legend>
        ${governmentRoleSegmented(filters.governmentRole || "all")}
      </fieldset>
    </div>
  `;
}

function suggestionGroup(prefix, kind, label, selectedValues = [], placeholder) {
  const listId = `${prefix}-${kind}-options`;
  return `
    <fieldset class="filter-group" data-suggest-kind="${kind}">
      <legend>${escapeHtml(label)}</legend>
      <div class="suggest-box">
        <input type="text" role="combobox" autocomplete="off" aria-autocomplete="list" aria-expanded="false" aria-controls="${listId}" aria-label="${escapeHtml(label)}を入力" placeholder="${escapeHtml(placeholder)}" />
        <div class="suggest-popup" hidden>
          <div class="suggest-list" id="${listId}" role="listbox" aria-label="${escapeHtml(label)}の候補"></div>
          <p class="suggest-note" role="status"></p>
        </div>
      </div>
      <div class="selected-token-list">${selectedValues.map(tokenButton).join("")}</div>
    </fieldset>
  `;
}

function tokenButton(value) {
  return `<button class="selected-token" type="button" data-token-value="${escapeHtml(value)}" aria-label="${escapeHtml(tokenLabel(value))}を削除">${escapeHtml(tokenLabel(value))} <span aria-hidden="true">×</span></button>`;
}

function isPartialToken(value) {
  return value.endsWith(PARTIAL_MARK);
}

function tokenText(value) {
  return isPartialToken(value) ? value.slice(0, -PARTIAL_MARK.length) : value;
}

function tokenLabel(value) {
  return isPartialToken(value) ? `「${tokenText(value)}」を含む` : value;
}

function normalizeText(value) {
  return String(value || "").normalize("NFKC").replace(/\s+/g, "").toLowerCase();
}

// 登録名は「岡山1」のように「区」が付かないため、「岡山1区」と入力しても一致するようにそろえる。
function normalizeDistrict(value) {
  return normalizeText(value).replace(/\d$/, "$&区");
}

function rangeGroup(name, label, activeMin = "", activeMax = "", unit) {
  const field = (edge, value, placeholder, edgeLabel) => `
    <label class="range-field">
      <input type="text" inputmode="numeric" autocomplete="off" data-range-${edge}="${escapeHtml(name)}" value="${escapeHtml(value)}" placeholder="${placeholder}" aria-label="${escapeHtml(label)}の${edgeLabel}" />
      <span>${unit}${edgeLabel === "下限" ? "以上" : "以下"}</span>
    </label>`;
  return `
    <fieldset class="filter-group">
      <legend>${escapeHtml(label)}</legend>
      <div class="range-row">
        ${field("min", activeMin, "下限なし", "下限")}
        ${field("max", activeMax, "上限なし", "上限")}
      </div>
    </fieldset>
  `;
}

function collectSearchFilters(container) {
  const [ageMin, ageMax] = rangeValues(container, "age");
  const [electionMin, electionMax] = rangeValues(container, "election");
  const [questionMin, questionMax] = rangeValues(container, "question");
  return {
    house: activeHouse(container),
    proportional: container.querySelector("[data-proportional].is-active")?.dataset.proportional || "all",
    parties: selectedTokenValues(container, "party"),
    districts: selectedTokenValues(container, "district"),
    ageMin,
    ageMax,
    electionMin,
    electionMax,
    questionMin,
    questionMax,
    governmentRole: container.querySelector("[data-government-role].is-active")?.dataset.governmentRole || "all"
  };
}

function activeHouse(container) {
  return container.querySelector("[data-house].is-active")?.dataset.house || "all";
}

function selectedTokenValues(container, kind) {
  const group = container.querySelector(`[data-suggest-kind="${kind}"]`);
  const values = [...group.querySelectorAll("[data-token-value]")].map((token) => token.dataset.tokenValue);
  // 候補を選ばずに検索した場合も、入力中の文字を条件に含める。
  const typed = typedToken(kind, group.querySelector("input").value, activeHouse(container));
  return typed ? [...values, typed] : values;
}

function rangeValues(container, suffix) {
  const [min, max] = ["min", "max"].map((edge) => parseRangeValue(container.querySelector(`[data-range-${edge}$="-${suffix}"]`).value));
  return min !== "" && max !== "" && Number(min) > Number(max) ? [max, min] : [min, max];
}

function parseRangeValue(value) {
  const digits = value.normalize("NFKC").match(/\d+/)?.[0];
  return digits ? String(Math.min(Number(digits), 999)) : "";
}

function findSuggestions(kind, text, house) {
  const query = normalizeText(text);
  const found = new Map();
  for (const item of filterOptions[kind] || []) {
    if (!item.name || (kind === "district" && house !== "all" && item.house !== house)) continue;
    const names = kind === "party" ? [item.name, item.name_short, shortPartyName(item.name)].map(normalizeText) : [normalizeDistrict(item.name)];
    if (names.some((name) => name.includes(query))) found.set(item.name, item);
  }
  const items = [...found.values()];
  return kind === "district" ? items.sort((a, b) => a.name.localeCompare(b.name, "ja", { numeric: true })) : items;
}

function typedToken(kind, value, house) {
  const text = value.normalize("NFKC").replace(/[,*]/g, "").trim();
  if (!text) return "";
  const matches = findSuggestions(kind, text, house);
  return matches.length === 1 ? matches[0].name : `${text}${PARTIAL_MARK}`;
}

function bindSearchFilterChips(selector, submit) {
  const container = document.querySelector(selector);
  if (!container) return;
  for (const attribute of ["data-house", "data-proportional", "data-government-role"]) {
    const buttons = container.querySelectorAll(`[${attribute}]`);
    buttons.forEach((button) => {
      button.addEventListener("click", () => {
        buttons.forEach((item) => item.classList.toggle("is-active", item === button));
      });
    });
  }
  container.querySelectorAll("[data-range-min], [data-range-max]").forEach((input) => {
    input.addEventListener("change", () => {
      input.value = parseRangeValue(input.value);
    });
    input.addEventListener("keydown", (event) => {
      if (isEnter(event)) submit();
    });
  });
  container.querySelectorAll("[data-suggest-kind]").forEach((group) => bindSuggestionGroup(container, group, submit));
}

function bindSuggestionGroup(container, group, submit) {
  const kind = group.dataset.suggestKind;
  const input = group.querySelector("input");
  const popup = group.querySelector(".suggest-popup");
  const list = group.querySelector(".suggest-list");
  const note = group.querySelector(".suggest-note");
  const tokens = group.querySelector(".selected-token-list");
  let activeIndex = -1;

  const hasToken = (value) => [...tokens.children].some((token) => token.dataset.tokenValue === value);
  const setActive = (index) => {
    activeIndex = index;
    [...list.children].forEach((option, optionIndex) => {
      option.classList.toggle("is-active", optionIndex === index);
      option.setAttribute("aria-selected", String(optionIndex === index));
    });
    const active = list.children[index];
    if (active) {
      input.setAttribute("aria-activedescendant", active.id);
      active.scrollIntoView({ block: "nearest" });
    } else {
      input.removeAttribute("aria-activedescendant");
    }
  };
  const close = () => {
    popup.hidden = true;
    input.setAttribute("aria-expanded", "false");
    setActive(-1);
  };
  const open = () => {
    const text = input.value.normalize("NFKC").trim();
    const matches = findSuggestions(kind, text, activeHouse(container));
    const shown = matches.filter((item) => !hasToken(item.name)).slice(0, MAX_SUGGESTIONS);
    const choices = shown.map((item) => ({
      value: item.name,
      label: item.name,
      hint: kind === "district" ? houseLabel(item.house) : item.name_short && item.name_short !== item.name ? item.name_short : ""
    }));
    if (text && matches.length > 1) {
      choices.unshift({ value: typedToken(kind, text, activeHouse(container)), label: `「${text}」を含むすべて`, hint: `${matches.length}件` });
    }
    list.innerHTML = choices
      .map(
        (choice, index) =>
          `<div class="suggest-option" role="option" aria-selected="false" id="${list.id}-${index}" data-value="${escapeHtml(choice.value)}"><span>${escapeHtml(choice.label)}</span><small>${escapeHtml(choice.hint)}</small></div>`
      )
      .join("");
    if (filterOptions[kind] === null) note.textContent = "候補を読み込んでいます。入力した文字のまま検索もできます。";
    else if (filterOptions[kind] === false) note.textContent = "候補を表示できません。入力した文字のまま検索できます。";
    else if (!matches.length) note.textContent = "一致する候補がありません。";
    else if (matches.length > MAX_SUGGESTIONS) note.textContent = "続きは、文字を入力すると絞り込めます。";
    else note.textContent = "";
    popup.hidden = false;
    input.setAttribute("aria-expanded", "true");
    setActive(-1);
  };
  const add = (value) => {
    if (value && !hasToken(value)) tokens.insertAdjacentHTML("beforeend", tokenButton(value));
    input.value = "";
    close();
  };

  input.addEventListener("focus", open);
  input.addEventListener("click", open);
  input.addEventListener("input", open);
  input.addEventListener("blur", close);
  group.addEventListener("optionschange", () => {
    if (!popup.hidden) open();
  });
  input.addEventListener("keydown", (event) => {
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      if (popup.hidden) open();
      const count = list.children.length;
      if (!count) return;
      const step = event.key === "ArrowDown" ? 1 : -1;
      setActive(activeIndex < 0 ? (step > 0 ? 0 : count - 1) : (activeIndex + step + count) % count);
    } else if (event.key === "Enter") {
      event.preventDefault();
      const active = list.children[activeIndex];
      if (active) add(active.dataset.value);
      else if (input.value.trim()) add(typedToken(kind, input.value, activeHouse(container)));
      else submit();
    } else if (event.key === "Escape") {
      close();
    } else if (event.key === "Backspace" && !input.value) {
      tokens.lastElementChild?.remove();
      open();
    }
  });
  // 候補を押したときに入力欄からフォーカスが外れ、一覧が先に閉じるのを防ぐ。
  popup.addEventListener("mousedown", (event) => event.preventDefault());
  list.addEventListener("click", (event) => {
    const option = event.target.closest("[data-value]");
    if (option) add(option.dataset.value);
  });
  tokens.addEventListener("click", (event) => event.target.closest("[data-token-value]")?.remove());
}

function segmented(activeHouse) {
  return `
    <div class="segmented-control" aria-label="院を選択">
      <button class="chip ${activeHouse === "all" ? "is-active" : ""}" data-house="all">すべて</button>
      <button class="chip ${activeHouse === "shugiin" ? "is-active" : ""}" data-house="shugiin">衆議院</button>
      <button class="chip ${activeHouse === "sangiin" ? "is-active" : ""}" data-house="sangiin">参議院</button>
    </div>
  `;
}

function proportionalSegmented(activeValue) {
  return `
    <div class="segmented-control" aria-label="比例かどうかを選択">
      <button class="chip ${activeValue === "all" ? "is-active" : ""}" data-proportional="all" type="button">すべて</button>
      <button class="chip ${activeValue === "proportional" ? "is-active" : ""}" data-proportional="proportional" type="button">比例</button>
      <button class="chip ${activeValue === "non_proportional" ? "is-active" : ""}" data-proportional="non_proportional" type="button">比例以外</button>
    </div>
  `;
}

function governmentRoleSegmented(activeValue) {
  return `
    <div class="segmented-control" aria-label="政府役職経験の有無を選択">
      <button class="chip ${activeValue === "all" ? "is-active" : ""}" data-government-role="all" type="button">すべて</button>
      <button class="chip ${activeValue === "has" ? "is-active" : ""}" data-government-role="has" type="button">あり</button>
      <button class="chip ${activeValue === "none" ? "is-active" : ""}" data-government-role="none" type="button">なし</button>
      <button class="chip ${activeValue === "prime_minister" ? "is-active" : ""}" data-government-role="prime_minister" type="button">総理大臣</button>
      <button class="chip ${activeValue === "minister" ? "is-active" : ""}" data-government-role="minister" type="button">大臣</button>
      <button class="chip ${activeValue === "senior_vice_minister" ? "is-active" : ""}" data-government-role="senior_vice_minister" type="button">副大臣</button>
      <button class="chip ${activeValue === "parliamentary_vice_minister" ? "is-active" : ""}" data-government-role="parliamentary_vice_minister" type="button">政務官</button>
    </div>
  `;
}

function gauge({ title, totalSeats, rulingSeats, segments }) {
  const majority = Math.floor(totalSeats / 2) + 1;
  const twoThirds = Math.ceil((totalSeats * 2) / 3);
  const oppositionSeats = segments.filter((segment) => segment.alignment === "opposition").reduce((sum, segment) => sum + segment.seats, 0);
  const otherSeats = segments.filter((segment) => segment.alignment === "other").reduce((sum, segment) => sum + segment.seats, 0);
  const reached = rulingSeats >= majority;
  const reachedTwoThirds = rulingSeats >= twoThirds;
  const twoThirdsLine = title === "衆議院" ? thresholdLine(2 / 3, "supermajority-line", "3分の2ライン") : "";
  let cursor = 180;
  const paths = segments
    .map((segment) => {
      const start = cursor;
      const end = cursor + (segment.seats / totalSeats) * 180;
      cursor = end;
      return `<path d="${arcPath(130, 122, 92, start, end)}" stroke="${segment.color}" class="gauge-segment"><title>${escapeHtml(segment.label)}: ${segment.seats}議席</title></path>`;
    })
    .join("");
  return `
    <section class="hud-panel gauge-panel">
      <div class="gauge-heading">
        <h2>${title} 勢力図（2026年5月時点）</h2>
        <div class="status-chip-group">
          <span class="status-chip ${reached ? "success" : "warning"}">過半数到達: ${reached ? "はい" : "いいえ"}</span>
          ${title === "衆議院" ? `<span class="status-chip ${reachedTwoThirds ? "success" : "warning"}">3分の2到達: ${reachedTwoThirds ? "はい" : "いいえ"}</span>` : ""}
        </div>
      </div>
      <svg class="semicircle-gauge" viewBox="0 0 260 150" role="img" aria-label="${title}の勢力図">
        <path d="${arcPath(130, 122, 92, 180, 360)}" class="gauge-track"></path>
        ${paths}
        <line x1="130" y1="18" x2="130" y2="116" class="majority-line"></line>
        <text x="130" y="14" text-anchor="middle" class="gauge-label">過半数ライン</text>
        ${twoThirdsLine}
      </svg>
      <div class="gauge-summary">
        <strong>与党 ${rulingSeats}議席 / 野党 ${oppositionSeats}議席${otherSeats ? ` / その他 ${otherSeats}議席` : ""}</strong>
      </div>
      <div class="seat-legend">
        ${segments
          .map((segment) => `<span><i style="background:${segment.color}"></i>${escapeHtml(shortPartyName(segment.label))} ${segment.seats}</span>`)
          .join("")}
      </div>
    </section>
  `;
}

function thresholdLine(ratio, className, label) {
  const angle = 180 + 180 * ratio;
  const inner = polar(130, 122, 66, angle);
  const outer = polar(130, 122, 106, angle);
  const text = polar(130, 122, 112, angle);
  return `
    <line x1="${inner.x}" y1="${inner.y}" x2="${outer.x}" y2="${outer.y}" class="${className}"></line>
    <text x="${text.x}" y="${text.y}" text-anchor="start" class="gauge-label supermajority-label">${escapeHtml(label)}</text>
  `;
}

function rosterTable(items) {
  return `
    <div class="roster-table" role="table" aria-label="議員一覧">
      <div class="table-row table-head" role="row"><span>氏名</span><span>院</span><span>${items.some(item => item.caucus_name) ? "所属政党 / 会派" : "政党・会派"}</span><span>選挙区</span><span></span></div>
      ${items
        .map(
          (item) => `
        <div class="table-row" role="row">
          <span class="name-cell">${escapeHtml(item.name_kanji)}</span>
          <span>${houseLabel(item.house)}</span>
          <span>${escapeHtml(item.party_short || item.party_name || "未確認")}${item.caucus_name ? `<small class="caucus-label">会派　${escapeHtml(item.caucus_name)}</small>` : ""}</span>
          <span>${escapeHtml(item.district_name || "未設定")}</span>
          <button class="text-button" data-open="${item.id}">詳細</button>
        </div>
      `
        )
        .join("")}
    </div>
  `;
}

function rosterCard(item) {
  return `
    <article class="roster-card">
      <div>
        <h3>${escapeHtml(item.name_kanji)}</h3>
        <p>${metaLine(item)}</p>
        ${caucusLabel(item)}
      </div>
      <button class="text-button" data-open="${item.id}">詳細</button>
    </article>
  `;
}

function caucusLabel(item) {
  return item.caucus_name ? `<small class="caucus-label">会派　${escapeHtml(item.caucus_name)}</small>` : "";
}

function featuredFreshmenCards(items) {
  if (!items.length) {
    return `<div class="empty-state">当選1回目の議員データを準備中です。</div>`;
  }
  return items
    .map(
      (item) => `
      <article class="freshman-card">
        <h3>${escapeHtml(item.name_kanji)}</h3>
        <p class="kana">${escapeHtml(item.name_kana || "")}</p>
        <p>${metaLine(item)}</p>
        ${caucusLabel(item)}
        <span class="freshman-reason">${escapeHtml(formatElectionCount(item))}</span>
        <button class="text-button" data-open="${item.id}">詳細</button>
      </article>
    `
    )
    .join("");
}

function randomFirstTermLegislators(items, count) {
  const candidates = items.filter((item) => Number(item.election_count) === 1);
  return shuffleItems(candidates).slice(0, count);
}

function shuffleItems(items) {
  const shuffled = [...items];
  const cryptoValues = new Uint32Array(shuffled.length);
  if (window.crypto?.getRandomValues) {
    window.crypto.getRandomValues(cryptoValues);
  }
  for (let index = shuffled.length - 1; index > 0; index -= 1) {
    const randomValue = cryptoValues[index] || Math.floor(Math.random() * 4294967296);
    const swapIndex = randomValue % (index + 1);
    [shuffled[index], shuffled[swapIndex]] = [shuffled[swapIndex], shuffled[index]];
  }
  return shuffled;
}

function bindOpenDetails() {
  document.querySelectorAll("[data-open]").forEach((button) => {
    button.addEventListener("click", () => navigate({ view: "detail", id: button.dataset.open }));
  });
}

function bindContactForm() {
  const form = document.querySelector(".contact-form");
  if (!form) return;
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const note = form.querySelector(".form-note");
    const formData = new FormData(form);
    const payload = {
      name: String(formData.get("name") || "").trim(),
      organization: String(formData.get("organization") || "").trim() || null,
      type: String(formData.get("type") || ""),
      detail: String(formData.get("detail") || "").trim()
    };
    const subject = `ウシガーへの問い合わせ: ${contactTypeLabel(payload.type)}`;
    const body = [
      "ウシガー運営宛",
      "",
      "以下の内容で問い合わせます。",
      "",
      `お名前: ${payload.name}`,
      `ご所属: ${payload.organization || "未入力"}`,
      `お問い合わせの種類: ${contactTypeLabel(payload.type)}`,
      "",
      "お問い合わせの詳細:",
      payload.detail
    ].join("\n");
    window.location.href = `mailto:contact@ushigaa.com?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
    note.textContent = "メール作成画面を開きました。メールアプリ上で内容をご確認のうえ送信してください。";
  });
}

function contactTypeLabel(value) {
  return {
    "wrong-info": "誤った情報のご指摘",
    improvement: "改善のご要望",
    other: "その他、運営へのお問い合わせ"
  }[value] || "未選択";
}

function bindTopIntro() {
  const aboutLink = document.querySelector("#top-about-link");
  if (!aboutLink) return;
  aboutLink.addEventListener("click", () => navigate({ view: "about" }));
}

function contentPanel(title, lines, options = {}) {
  return `
    <section class="hud-panel content-panel">
      <h2>${escapeHtml(title)}</h2>
      <ul>
        ${lines.map((line) => `<li>${options.allowHtml ? line : escapeHtml(line)}</li>`).join("")}
      </ul>
    </section>
  `;
}

function storySection(title, lines, options = {}) {
  return `
    <section class="story-section">
      <h2>${escapeHtml(title)}</h2>
      <div class="story-lines">
        ${lines.map((line) => `<p>${options.allowHtml ? line : escapeHtml(line)}</p>`).join("")}
      </div>
    </section>
  `;
}

function navInlineLink(label, view) {
  const params = new URLSearchParams({ view });
  return `<a class="inline-link" href="?${params}">${escapeHtml(label)}</a>`;
}

function formatJapaneseDate(value) {
  const parsed = new Date(`${value}T00:00:00+09:00`);
  if (Number.isNaN(parsed.getTime())) return value || "";
  return `${parsed.getFullYear()}年${parsed.getMonth() + 1}月${parsed.getDate()}日`;
}

function speechToHtml(value) {
  return String(value || "")
    .split(/\n{2,}/)
    .map((paragraph) => `<p>${escapeHtml(paragraph)}</p>`)
    .join("");
}

function formatElectionCount(item) {
  if (item.election_count == null) return "未取得";
  return item.election_count_note || `${item.election_count}回`;
}

function calculateAge(item) {
  if (!item?.birth_date) return "未取得";
  const birth = new Date(`${item.birth_date}T00:00:00+09:00`);
  if (Number.isNaN(birth.getTime())) return "未取得";
  const today = new Date();
  if (item.birth_date_precision === "year") {
    const maxAge = today.getFullYear() - birth.getFullYear();
    const minAge = maxAge - 1;
    return `${minAge}〜${maxAge}歳`;
  }
  if (item.birth_date_precision === "month") {
    const firstDayAge = ageOnDate(birth, today);
    const lastDay = new Date(birth.getFullYear(), birth.getMonth() + 1, 0);
    const lastDayAge = ageOnDate(lastDay, today);
    return firstDayAge === lastDayAge ? `${firstDayAge}歳` : `${lastDayAge}〜${firstDayAge}歳`;
  }
  const age = ageOnDate(birth, today);
  return `${age}歳`;
}

function ageOnDate(birth, today) {
  let age = today.getFullYear() - birth.getFullYear();
  const monthDelta = today.getMonth() - birth.getMonth();
  if (monthDelta < 0 || (monthDelta === 0 && today.getDate() < birth.getDate())) age -= 1;
  return age;
}

function matchesAdvancedFilters(item, filters) {
  const partyNames = [item.party_name, item.party_short, shortPartyName(item.party_name || "")];
  if (filters.parties.length && !filters.parties.some((token) => matchesToken(token, partyNames))) return false;
  if (filters.districts.length && !filters.districts.some((token) => matchesToken(token, [item.district_name], normalizeDistrict))) return false;
  if (!matchesElectionRange(item, filters.electionMin, filters.electionMax)) return false;
  if (!matchesAgeRange(item, filters.ageMin, filters.ageMax)) return false;
  if (filters.proportional && filters.proportional !== "all" && !matchesProportionalFilter(item, filters.proportional)) return false;
  return true;
}

function matchesToken(token, names, normalize = normalizeText) {
  if (!isPartialToken(token)) return names[0] === token;
  const text = normalizeText(tokenText(token));
  return names.some((name) => normalize(name).includes(text));
}

function matchesProportionalFilter(item, proportional) {
  // 衆議院の比例は選挙区名が「東京」「近畿」などで「比例」の文字を含まないため、区分で判定する。
  const isProportional = item.district_type === "proportional";
  return proportional === "proportional" ? isProportional : !isProportional;
}

function matchesAgeRange(item, minValue, maxValue) {
  if (!minValue && !maxValue) return true;
  const ageRange = getAgeRange(item);
  if (!ageRange) return false;
  const min = minValue ? Number(minValue) : 0;
  const max = maxValue ? Number(maxValue) : 200;
  return ageRange.min <= max && ageRange.max >= min;
}

function matchesElectionRange(item, minValue, maxValue) {
  if (!minValue && !maxValue) return true;
  const count = Number(item.election_count);
  if (!Number.isFinite(count)) return false;
  const min = minValue ? Number(minValue) : 0;
  const max = maxValue ? Number(maxValue) : 999;
  return count >= min && count <= max;
}

function getAgeRange(item) {
  if (!item?.birth_date) return null;
  const birth = new Date(`${item.birth_date}T00:00:00+09:00`);
  if (Number.isNaN(birth.getTime())) return null;
  const today = new Date();
  if (item.birth_date_precision === "year") {
    const max = today.getFullYear() - birth.getFullYear();
    return { min: max - 1, max };
  }
  if (item.birth_date_precision === "month") {
    const firstDayAge = ageOnDate(birth, today);
    const lastDay = new Date(birth.getFullYear(), birth.getMonth() + 1, 0);
    const lastDayAge = ageOnDate(lastDay, today);
    return { min: Math.min(firstDayAge, lastDayAge), max: Math.max(firstDayAge, lastDayAge) };
  }
  const age = ageOnDate(birth, today);
  return { min: age, max: age };
}

function sourceLabel(sourceType, house) {
  if (sourceType === "diet_official") return `${houseLabel(house)}公式サイト`;
  if (sourceType === "party_official") return "政党公式サイト";
  if (sourceType === "personal_official") return "本人公式サイト";
  return "出典未取得";
}

function options(values, activeValue) {
  const uniqueValues = [...new Set(values.filter(Boolean))].sort((a, b) => a.localeCompare(b, "ja"));
  return [
    `<option value="">すべて</option>`,
    ...uniqueValues.map((value) => `<option value="${escapeHtml(value)}" ${value === activeValue ? "selected" : ""}>${escapeHtml(value)}</option>`)
  ].join("");
}

function houseLabel(house) {
  return house === "shugiin" ? "衆議院" : "参議院";
}

function shortPartyName(name) {
  return String(name)
    .replace("自由民主党", "自民")
    .replace("日本維新の会", "維新")
    .replace("立憲民主党", "立憲")
    .replace("国民民主党・無所属クラブ", "国民")
    .replace("国民民主党・新緑風会", "国民")
    .replace("国民民主党", "国民")
    .replace("日本共産党", "共産");
}

function metaLine(item) {
  const questionCount = Number.isInteger(item.kokkai_question_count) ? `2023年以降の国会質疑 ${item.kokkai_question_count}件` : "";
  const governmentRole = governmentRoleLabel(item);
  return [houseLabel(item.house), item.party_name, item.district_name, questionCount, governmentRole].filter(Boolean).map(escapeHtml).join(" / ");
}

function governmentRoleLabel(item) {
  if (item.has_prime_minister_experience) return "2023年以降の総理大臣経験あり";
  if (item.has_minister_experience) return "2023年以降の大臣経験あり";
  if (item.has_senior_vice_minister_experience) return "2023年以降の副大臣経験あり";
  if (item.has_parliamentary_vice_minister_experience) return "2023年以降の政務官経験あり";
  return "";
}

function arcPath(cx, cy, r, startAngle, endAngle) {
  const start = polar(cx, cy, r, startAngle);
  const end = polar(cx, cy, r, endAngle);
  const largeArcFlag = endAngle - startAngle <= 180 ? "0" : "1";
  return `M ${start.x} ${start.y} A ${r} ${r} 0 ${largeArcFlag} 1 ${end.x} ${end.y}`;
}

function polar(cx, cy, r, angle) {
  const radians = (angle * Math.PI) / 180;
  return {
    x: cx + r * Math.cos(radians),
    y: cy + r * Math.sin(radians)
  };
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function fallbackBanner() {
  if (!apiOffline) return "";
  return `<div class="fallback-banner">オフラインデータ表示中</div>`;
}
