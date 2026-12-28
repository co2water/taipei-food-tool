"use strict";
/* 台灣餐廳地圖前端：vanilla JS，無建置步驟。
   Google Places 為 BYOK：key 只存 localStorage，詳情頁即時抓取，不保存回傳資料。
   Dcard 僅外連搜尋，不蒐集內容。 */

const REPO = "https://github.com/co2water/taipei-food-tool";
const SITE_TITLE = document.title;
const PAGE = 60;
const LATEST_PAGE = 12;
const CENTER = [23.8, 120.9];  // 沒有店可以顯示時的地圖中心：台北到高雄的中間
const SITE_NAME = "台灣餐廳地圖";

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (n) => Number(n || 0).toLocaleString("zh-TW");
/* 店家網址來自任何人都能編輯的 OSM，只放行 http(s) */
const safeUrl = (u) => (/^https?:\/\//i.test(u || "") ? u : "");
const fold = (s) => String(s || "").normalize("NFKC").toLowerCase().replace(/臺/g, "台").replace(/\s+/g, "");

const store = {
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, value); } catch { /* 無法寫入時只是不記住 */ } },
  remove(key) { try { localStorage.removeItem(key); } catch { /* 同上 */ } },
};
function readFavorites() {
  try { return new Set(JSON.parse(store.get("favorites") || "[]")); } catch { return new Set(); }
}

const state = {
  meta: {}, shops: [], byId: new Map(), latest: [], posts: [], unpriced: 0, favorites: readFavorites(),
  view: "list", list: [], shown: PAGE, latestShown: LATEST_PAGE, map: null, layer: null, mapped: [], picked: [], pickedFor: "",
  here: null, hereMark: null,  // 使用者位置只留在記憶體，不儲存
  locating: false, sort: "score", sortBefore: "score",  // sort 是目前套用的排序；sortBefore 是開啟「附近」前的
  cityOf: new Map(),  // 行政區 -> 市名，來自 meta.cities
  picks: {}, postByUrl: new Map(),  // 各區推薦：市 -> 行政區 -> 依序的店；食記網址 -> 食記
  city: "", districts: [],  // 目前切換到的市（空字串是全部）；districts 是 [行政區, 店數]，依店數排序
};
/* 地區選單的值可以是縣市名（台北市、新竹縣市）或行政區 */
const placeOk = (place, district, city) => !place || place === district || place === city;

const title = (r) => `${r.name}${r.branch && !r.name.includes(r.branch) ? `（${r.branch}）` : ""}`;
const postsOf = (r) => [...(r.articles || []), ...(r.ptt_posts || [])];
const isRanked = (r) => Boolean(r.score && r.score.ranked && typeof r.score.overall === "number");
const scoreText = (r) => `${(r.score.overall * 5).toFixed(1)} / 5`;
const PRICE_TIERS = { low: "500 元以下", mid: "501–3,000 元", high: "超過 3,000 元" };
/* 食記寫明或自己填的顯示金額；其他只有級距，並標明是推估 */
function priceText(price) {
  if (!price) return "";
  return price.amount ? `每人約 ${num(price.amount)} 元` : `每人 ${PRICE_TIERS[price.tier]}（推估）`;
}
const PRICE_BASIS = {
  stated: "取自食記寫的單人花費，實際依點餐與時段而定",
  menu: "由食記列出的餐點價格推估",
  type: "由店型或連鎖品牌推估",
  curated: "站長填寫",
};
const RESERVE = { web: "可線上訂位，連結請見店家官網或社群", phone: "電話或私訊訂位", walkin: "不接受訂位，現場候位" };
/* 獎項由高到低；tag 是地圖上的短標籤 */
const MICHELIN = {
  star3: { label: "米其林三星", tag: "★★★", rank: 5 },
  star2: { label: "米其林二星", tag: "★★", rank: 4 },
  star1: { label: "米其林一星", tag: "★", rank: 3 },
  bib: { label: "必比登推介", tag: "必比登", rank: 2 },
  selected: { label: "米其林入選", tag: "入選", rank: 1 },
};
const awardOf = (r) => (r.michelin && MICHELIN[r.michelin.award]) || null;
const awardKind = (r) => (r.michelin.award.startsWith("star") ? "star" : r.michelin.award);
const awardOk = (r, want) => !want || Boolean(awardOf(r) && (want === "any" || awardKind(r) === want));
const awardBadge = (r) => {
  const award = awardOf(r);
  if (!award) return "";
  const stars = awardKind(r) === "star" ? `<span aria-hidden="true">${award.tag}</span> ` : "";
  return `<span class="award ${awardKind(r)}">${stars}${award.label}</span>`;
};
/* 直線距離 */
function metersTo(r, at) {
  if (typeof r.lat !== "number" || typeof r.lng !== "number") return Infinity;
  const rad = Math.PI / 180;
  const a = Math.sin((r.lat - at.lat) * rad / 2) ** 2
    + Math.cos(at.lat * rad) * Math.cos(r.lat * rad) * Math.sin((r.lng - at.lng) * rad / 2) ** 2;
  return 12742000 * Math.asin(Math.sqrt(a));
}
function distanceText(m) {
  if (m < 995) return `${Math.max(10, Math.round(m / 10) * 10)} 公尺`;
  return `${m < 9950 ? (m / 1000).toFixed(1) : num(Math.round(m / 1000))} 公里`;
}
const kindText = (r) => (r.cuisine || []).join("、");
const shortAddress = (r) => r.address.replace(/^\d{3,6}\s*/, "").replace(/^[\u4e00-\u9fff]{2}[市縣]/, "").replace(officialName(r.district).slice(3), "");
/* 台中大安區 -> 台中市大安區、竹北市 -> 新竹縣竹北市 */
const officialName = (d) => (d && ((state.meta.official_names || {})[d] || cityText(d) + d)) || "";
const cityText = (district) => state.cityOf.get(district) || "";

function prepare(r) {
  const posts = postsOf(r);
  r._posts = posts.length;
  r._latest = posts.reduce((max, p) => ((p.date || "") > max ? p.date : max), "");
  r._text = fold([r.name, r.branch, r._city, shortCity(r._city), r.district, officialName(r.district), r.address, ...(r.cuisine || []), ...(r.tags || []),
    ...(r.michelin ? [awardOf(r) && awardOf(r).label, "米其林", ...(r.michelin.names || [])] : [])].join(" "));
  // 沒有食記的店：資料越完整越前面，連鎖店往後放
  r._info = [(r.cuisine || []).length, r.opening_hours, r.address, r.phone, r.website]
    .filter(Boolean).length - (r.chain ? 3 : 0);
}

const newer = (a, b) => (a._latest < b._latest ? 1 : a._latest > b._latest ? -1 : 0);
const SORTS = {
  score: (a, b) => (isRanked(b) ? b.score.overall : -1) - (isRanked(a) ? a.score.overall : -1)
    || b._posts - a._posts || newer(a, b) || b._info - a._info || a._order - b._order,
  michelin: (a, b) => (awardOf(b) ? awardOf(b).rank : 0) - (awardOf(a) ? awardOf(a).rank : 0) || SORTS.score(a, b),
  recent: (a, b) => newer(a, b) || b._info - a._info || a._order - b._order,
  name: (a, b) => a._order - b._order,
  near: (a, b) => (a._away === b._away ? a._order - b._order : a._away - b._away),
};

/* ---------- 篩選條件與網址 ---------- */
/* 條件寫進網址，複製網址就能分享。收藏與「附近」只對自己有意義，不寫進去。 */
const PARAMS = { q: "search", district: "district", cuisine: "cuisine", price: "price", michelin: "michelin", sort: "sort", posts: "posts-only" };
const VIEWS = ["list", "map", "both", "picks"];
function filterParams() {
  const params = new URLSearchParams();
  Object.entries(PARAMS).forEach(([key, id]) => {
    const value = id === "posts-only" ? ($(id).checked ? "1" : "") : $(id).value.trim();
    if (value && !(key === "sort" && (value === "score" || value === "near"))) params.set(key, value);
  });
  return params;
}
function writeUrl() {
  const params = filterParams();
  if (state.view !== "list") params.set("view", state.view);
  const query = String(params);
  history.replaceState(null, "", location.pathname + (query ? `?${query}` : "") + location.hash);
}
/* 網址是別人給的，只接受選單裡有的值 */
function readUrl() {
  const params = new URLSearchParams(location.search);
  Object.entries(PARAMS).forEach(([key, id]) => {
    const value = params.get(key);
    if (!value) return;
    if (id === "search") $(id).value = value.slice(0, 80);
    else if (id === "posts-only") $(id).checked = value === "1";
    else if (value !== "near" && [...$(id).options].some((o) => o.value === value)) $(id).value = value;
  });
  const view = params.get("view");
  if (view === "picks" && hasPicks() && !$("district").value) pickCity();
  if (VIEWS.includes(view) && (view !== "picks" || hasPicks())) setView(view);
}
const notice = (text) => { $("notice").textContent = text; };
/* 分享時的標題，例如「大安區・米其林星級」 */
function filterLabel() {
  const chosen = (id) => ($(id).value ? $(id).selectedOptions[0].textContent.replace(/ [\d,]+$/, "") : "");
  return [state.view === "picks" ? "推薦餐廳" : "", $("search").value.trim(), chosen("district"), chosen("cuisine"), chosen("price"), chosen("michelin"),
    $("posts-only").checked ? "有食記" : ""].filter(Boolean).join("・");
}
async function share() {
  const url = location.origin + location.pathname + location.search;
  const extra = [$("fav-only").checked ? "收藏只存在你的瀏覽器，連結不含這個條件。" : "",
    $("sort").value === "near" ? "連結不含你的位置，對方看到的順序會不同。" : ""].join("");
  if (navigator.share && matchMedia("(pointer: coarse)").matches) {
    try { await navigator.share({ title: `${filterLabel()}｜${SITE_NAME}`, url }); notice(extra); return; } catch (err) {
      if (err.name === "AbortError") return;  // 使用者自己取消
    }
  }
  try {
    await navigator.clipboard.writeText(url);
    notice(`已複製連結，貼給朋友就能看到同樣的結果。${extra}`);
  } catch {
    notice(`無法自動複製，請複製網址列的網址。${extra}`);
  }
}

/* ---------- 離我最近 ---------- */
function setHere(here) {
  state.here = here;
  state.shops.forEach((r) => { r._away = here ? metersTo(r, here) : Infinity; });
  $("near").setAttribute("aria-pressed", String(Boolean(here)));
  if (!here && $("sort").value === "near") $("sort").value = state.sortBefore;
}
function sortByNear() {
  if ($("sort").value !== "near") state.sortBefore = $("sort").value;
  $("sort").value = "near";
}
function setLocating(on) {
  state.locating = on;
  $("near").setAttribute("aria-disabled", String(on));
}
const LOCATING = "定位中…";
const LOCATE_ERRORS = {
  1: "沒有定位權限。請在瀏覽器或手機設定允許這個網站使用位置，再按一次「附近」。",
  2: "目前無法取得位置，請確認定位功能已開啟後再試。",
  3: "定位逾時，請到收訊較好的地方再試一次。",
};
function locate() {
  if (state.locating) return;
  const fail = (text) => { setLocating(false); setHere(null); applyFilters(); notice(text); };
  if (!navigator.geolocation) { fail("這個瀏覽器不支援定位。"); return; }
  const sortThen = $("sort").value;
  setLocating(true);
  notice(LOCATING);
  navigator.geolocation.getCurrentPosition(({ coords }) => {
    setLocating(false);
    setHere({ lat: coords.latitude, lng: coords.longitude });
    if ($("sort").value === sortThen) sortByNear();  // 等待時自己改了排序，就照自己選的
    applyFilters();
    const nearest = state.shops.reduce((min, r) => Math.min(min, r._away), Infinity);
    notice(nearest > 5000 ? "你附近沒有收錄的店，仍依距離由近到遠排列。"
      : `距離是直線距離${coords.accuracy > 500 ? `，這次定位的誤差約 ${distanceText(coords.accuracy)}` : ""}。本站不會收到或儲存你的位置；開啟地圖時，會向 OpenStreetMap 下載附近的圖磚。`);
  }, (err) => { fail(LOCATE_ERRORS[err.code] || LOCATE_ERRORS[2]); },
  { enableHighAccuracy: true, timeout: 12000, maximumAge: 60000 });
}

/* ---------- 各區推薦 ---------- */
/* 名次由 pipeline/recommend.py 每天算好；這裡只負責顯示。沿用地區選單，網址與分享就不必另外處理 */
const hasPicks = () => Object.keys(state.picks).length > 0;
const shortCity = (city) => city === "連江縣" ? "馬祖" : city.replace(/縣市$|[縣市]$/, "");  // 新竹縣市 → 新竹
/* 目前選的地區在哪個有推薦的市；沒選地區或選了其他縣市時是空字串 */
function picksCity() {
  const place = $("district").value;
  const city = place in state.picks ? place : state.cityOf.get(place);
  return city in state.picks ? city : "";
}
/* 推薦只分行政區；用了其他條件就是要找店，回到列表 */
function picksFit() {
  return picksCity() && !$("search").value.trim() && !$("fav-only").checked
    && !$("posts-only").checked && !["cuisine", "price", "michelin"].some((id) => $(id).value);
}
/* 還沒選到有推薦的市就用第一個；離開推薦時會留在這個市 */
function pickCity() {
  $("district").value = "";
  state.city = Object.keys(state.picks)[0];
  fillDistricts();
  $("district").value = state.city;
  renderSide();
}
function openPicks() {
  ["search", "cuisine", "price", "michelin"].forEach((id) => { $(id).value = ""; });
  ["fav-only", "posts-only"].forEach((id) => { $(id).checked = false; });
  if (!picksCity()) pickCity();
  setView("picks");
  applyFilters();
}
function pickCard(item, i) {
  const shop = state.byId.get(item.id);
  const posts = (item.posts || []).map((url) => state.postByUrl.get(url)).filter(Boolean);
  const place = $("district").value;
  const address = item.address || (shop && shop.address);
  const maps = mapsUrl({ name: item.name, address, district: place });
  const price = (shop && shop.price) || item.price;
  return `<li class="pick">
    <h3><span class="rank">${i + 1}</span>${shop ? `<button type="button" data-id="${esc(shop.id)}">${esc(item.name)}</button>` : esc(item.name)}</h3>
    ${shop ? awardBadge(shop) : ""}
    ${item.kind || (shop && kindText(shop)) ? `<p class="shop-meta">${esc(item.kind || kindText(shop))}</p>` : ""}
    <p class="shop-meta">${address ? esc(shortAddress({ address, district: place })) : "地址未取得"}</p>
    ${item.note ? `<p class="shop-meta">${esc(item.note)}</p>` : ""}
    ${posts.length ? `<p class="shop-meta">近一年 ${item.authors} 位作者寫過</p><ul class="posts">${posts.map((p) => `<li>${postLink(p)}<p class="note">${esc(postMeta(p))}</p></li>`).join("")}</ul>`
    : '<p class="note pick-none">近一年沒有採計到食記，依米其林獎項列入。</p>'}
    <p class="shop-foot"><span class="nowrap">${esc(priceText(price)) || "價位未取得"}</span><a href="${esc(maps)}" target="_blank" rel="noopener">Google 地圖</a></p>
  </li>`;
}
function pickGroup([district, items]) {
  return `<li class="pick"><h3><button type="button" data-place="${esc(district)}">${esc(district)}</button></h3>
    <ol class="top">${items.slice(0, 5).map((item) => `<li><span>${esc(item.name)}</span><span class="note">${
      esc(item.kind || kindText(state.byId.get(item.id) || {}))}</span></li>`).join("")}</ol>
    <p class="shop-foot"><button type="button" class="text-button" data-place="${esc(district)}" aria-label="看${esc(district)}推薦的 ${items.length} 家">看 ${items.length} 家</button></p></li>`;
}
function renderPicks() {
  const city = picksCity();
  const areas = state.picks[city];
  const place = $("district").value in areas ? $("district").value : "";
  const listed = Object.keys(areas).filter((d) => areas[d].length);
  const none = Object.keys(areas).filter((d) => !areas[d].length);
  const items = place ? areas[place] : listed.map((d) => [d, areas[d]]);
  const inGuide = state.shops.some((r) => r._city === city && r.michelin);
  const total = listed.reduce((n, d) => n + areas[d].length, 0);
  $("picks-title").textContent = place ? (items.length ? `${place}推薦 ${items.length} 家` : `${place}目前沒有推薦`) : `${city} ${items.length} 個${city.endsWith("縣") ? "鄉鎮市" : "行政區"}推薦`;
  $("picks-none").hidden = place ? items.length >= 10 : !none.length;
  $("picks-none").textContent = place ? `${!items.length ? "目前沒有能確認店家的單店食記，也沒有列入推薦的米其林餐廳。" : "有依據、也能確認店家的店不足 10 家時就少列，不湊數。"}`
    : `共 ${num(total)} 家。${none.join("、")}目前沒有能確認店家的單店食記，也沒有列入推薦的米其林餐廳，所以沒有列出。`;
  const basis = inGuide ? `依米其林獎項${state.meta.michelin ? `（${state.meta.michelin.year} 指南）` : ""}與近一年寫過的作者人數排序，不是評分，本站也沒有試吃。星級餐廳每區最多 3 家；近一年沒人寫過的米其林餐廳，第 3 家起排在有兩位作者寫過的店之後。`
    : `米其林指南沒有涵蓋${city}，這裡只依近一年寫過的作者人數排序，不是評分，本站也沒有試吃。`;
  $("picks-note").textContent = `${place ? "" : "這裡先列每區前 5 家。"}${basis}地圖標示為連鎖品牌的店、咖啡店、甜點店與疑似業配的食記不列入。每天重新計算，出發前請向店家確認。`;
  const shown = place && !listed.includes(place) ? place : "";  // 沒有推薦的區平常不列，選到時才補上
  if ($("picks-places").dataset.for !== city + shown) {
    $("picks-places").dataset.for = city + shown;
    const buttons = (pairs) => pairs.map(([d, text]) => `<button type="button" data-place="${esc(d)}">${esc(text)}</button>`).join("");
    if (!$("picks-cities").children.length) $("picks-cities").innerHTML = buttons(Object.keys(state.picks).map((c) => [c, shortCity(c)]));
    $("picks-places").innerHTML = buttons([[city, "各區總覽"], ...[...listed, ...(shown ? [shown] : [])].map((d) => [d, d])]);
  }
  const press = (id, value) => $(id).querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.place === value)));
  press("picks-cities", city);
  press("picks-places", place || city);
  $("picks-list").innerHTML = items.length && `<ol class="picks">${items.map(place ? pickCard : pickGroup).join("")}</ol>` || "";
  // 地圖要用的店；沒有座標或還沒收錄的也算在內，才知道少了幾家
  if (state.pickedFor !== `${city}|${place}`) {  // 同一區重畫（例如按收藏）時沿用，地圖才不會跳回原來的範圍
    state.pickedFor = `${city}|${place}`;
    state.picked = (place ? items : items.flatMap(([, list]) => list)).map((item, i) => (
      { ...(state.byId.get(item.id) || {}), name: item.name, _rank: i + 1 }));
  }
  $("map-wrap").hidden = !state.picked.some(isPlaced);
  if (!$("map-wrap").hidden) renderMap();
  $("status").textContent = "";
  $("picks-back").textContent = `看${place || city}全部店家`;
  $("to-map").hidden = $("reset").hidden = true;
  $("share").hidden = false;
}

function applyFilters() {
  if (state.view === "picks" && !picksFit()) setView("list");
  const words = $("search").value.trim().split(/\s+/).map(fold).filter(Boolean);
  syncCity();
  const district = $("district").value;
  const cuisine = $("cuisine").value;
  const price = $("price").value;
  const michelin = $("michelin").value;
  const priceOk = (x) => !price || (x.price && x.price.tier === price);
  const favOnly = $("fav-only").checked;
  const postsOnly = $("posts-only").checked;
  const matched = state.shops.filter((r) =>
    placeOk(district, r.district, r._city)
    && (!cuisine || (r.cuisine || []).includes(cuisine))
    && awardOk(r, michelin)
    && (!favOnly || state.favorites.has(r.id))
    && (!postsOnly || r._posts)
    && words.every((w) => r._text.includes(w)));
  state.list = matched.filter(priceOk).sort(SORTS[$("sort").value]);
  // 沒有價位的店占多數，篩選時要說明少列了多少
  state.unpriced = price ? matched.filter((r) => !r.price).length : 0;
  state.shown = PAGE;
  // 食記清單跟著搜尋與行政區走：很多店 OSM 沒收錄，只找得到食記
  state.posts = state.latest.filter((p) => placeOk(district, p.district, p.city || cityText(p.district)) && priceOk(p)
    && (!michelin || (state.byId.has(p.restaurant_id) && awardOk(state.byId.get(p.restaurant_id), michelin)))
    && words.every((w) => p._text.includes(w)));
  state.latestShown = LATEST_PAGE;
  state.sort = $("sort").value;
  notice(state.locating ? LOCATING : "");
  writeUrl();
  renderList();
  renderLatest();
  if (state.view === "picks") renderPicks();
  else if (state.view !== "list") renderMap();
}

function shopRow(r) {
  const kind = [r.district, kindText(r)].filter(Boolean).join(" · ");
  const side = [
    state.here && r._away < Infinity ? `<b class="nowrap">${distanceText(r._away)}</b>` : "",
    isRanked(r) ? `<b>${esc(scoreText(r))}</b>` : "",
    r._posts ? `<b class="nowrap">${r._posts} 篇食記</b>` : "",
    state.favorites.has(r.id) ? '<span class="nowrap">已收藏</span>' : "",
  ].join("");
  return `<li><button type="button" class="shop" data-id="${esc(r.id)}">
    <span class="shop-name">${esc(title(r))}${r.sample ? ' <span class="sample">範例</span>' : ""}</span>
    ${awardBadge(r)}
    ${r.info && r.info.status ? `<span class="shop-status">${esc(r.info.status)}</span>` : ""}
    <span class="shop-meta">${esc(kind) || "尚無分類"}</span>
    ${r.address ? `<span class="shop-meta">${esc(shortAddress(r))}</span>` : ""}
    ${r.price || side ? `<span class="shop-foot"><span class="nowrap">${esc(priceText(r.price))}</span><span class="shop-side">${side}</span></span>` : ""}
  </button></li>`;
}

function renderList() {
  const total = state.list.length;
  $("status").textContent = `${num(total)} 家${state.unpriced
    ? `，另有 ${num(state.unpriced)} 家價位未取得，沒有列出` : ""}`;
  $("to-map").hidden = !(total && $("michelin").value && state.view === "list");
  $("share").hidden = !String(filterParams());
  $("reset").hidden = $("share").hidden && !$("fav-only").checked;
  $("shops").innerHTML = total ? state.list.slice(0, state.shown).map(shopRow).join("")
    : state.posts.length ? `<li class="empty">地圖上沒有符合的店，但有 ${num(state.posts.length)} 篇<a href="#latest-title">符合條件的食記</a>。</li>`
    : '<li class="empty">找不到符合的店。換個關鍵字，或清掉行政區、菜系、每人費用、米其林的條件再試一次。</li>';
  const rest = total - state.shown;
  $("more").hidden = rest <= 0;
  $("more").textContent = `再顯示 ${Math.min(PAGE, rest)} 家（還有 ${num(rest)} 家）`;
}

/* ---------- 地圖 ---------- */
const isPlaced = (r) => typeof r.lat === "number" && typeof r.lng === "number";
function ensureMap() {
  if (state.map) return true;
  if (typeof L === "undefined" || !L.markerClusterGroup) {
    $("map-note").textContent = "地圖元件載入失敗，請檢查網路後重新整理。列表仍可正常使用。";
    return false;
  }
  state.map = L.map("map", { preferCanvas: true }).setView(CENTER, 9);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
  }).addTo(state.map);
  state.layer = L.markerClusterGroup({
    chunkedLoading: true, showCoverageOnHover: false,
    // 店少時少聚合一點；放到最大仍疊在一起的（同一棟樓），點一下會散開
    maxClusterRadius: (zoom) => (state.view === "picks" && state.mapped.length <= 10 ? 14 : zoom >= 18 ? 18 : state.mapped.length <= 200 ? 34 : 60),
    iconCreateFunction(cluster) {
      const count = cluster.getChildCount();
      const ranks = cluster.getAllChildMarkers().map((m) => m.options.rank).filter(Boolean).sort((a, b) => a - b);
      if (ranks.length) {  // 合在一起的推薦直接列名次，寫合計會被當成第幾名
        const width = 18 + 15 * ranks.length;
        return L.divIcon({ html: ranks.join("、"), className: "pin rank", iconSize: [width, 30] });
      }
      const size = count < 10 ? 32 : count < 100 ? 38 : count < 1000 ? 46 : 54;
      return L.divIcon({ html: String(count), className: "cluster", iconSize: [size, size] });
    },
  }).addTo(state.map);
  return true;
}

/* rank 是各區推薦的名次；總覽一次列好幾區，不標名次 */
function marker(r, rank) {
  const award = awardOf(r);
  const at = [r.lat, r.lng];
  if (rank) {
    return L.marker(at, {
      icon: L.divIcon({ html: String(rank), className: "pin rank", iconSize: [30, 30] }), rank, alt: `第 ${rank} 家，${title(r)}`, riseOnHover: true,
    });
  }
  if (!award) {
    return L.circleMarker(at, {
      radius: r._posts ? 10 : 7, weight: 2, color: "#fff", fillOpacity: 1, fillColor: r._posts ? "#0066cc" : "#6e6e73",
    });
  }
  const width = 16 + award.tag.length * 12;
  return L.marker(at, {
    icon: L.divIcon({ html: award.tag, className: `pin ${awardKind(r)}`, iconSize: [width, 26] }),
    alt: `${title(r)}，${award.label}`, riseOnHover: true,
  });
}

function renderMap() {
  if (!ensureMap()) return;
  state.map.invalidateSize();
  const picks = state.view === "picks";
  const list = picks ? state.picked : state.list;
  // 推薦頁很長，滾輪留給捲動頁面
  if (picks) state.map.scrollWheelZoom.disable(); else state.map.scrollWheelZoom.enable();
  if (state.mapped === list) return;
  state.mapped = list;
  const ranked = picks && $("district").value !== picksCity();
  const placed = list.filter(isPlaced);
  state.layer.clearLayers();
  if (state.hereMark) { state.hereMark.remove(); state.hereMark = null; }
  if (state.here) {
    state.hereMark = L.marker(state.here, {
      icon: L.divIcon({ className: "here", iconSize: [22, 22] }), alt: "你的位置", keyboard: false, interactive: false, zIndexOffset: 1000,
    }).addTo(state.map);
  }
  // 依距離排序時只框住自己和最近的幾家
  const near = !picks && state.here && $("sort").value === "near";
  const framed = (near ? [...placed.slice(0, 12), state.here] : placed).map((r) => [r.lat, r.lng]);
  // 先定位再放標記，避免先在舊範圍計算一次
  if (framed.length) {
    state.map.fitBounds(L.latLngBounds(framed), { padding: [24, 24], maxZoom: near ? 18 : 16, animate: false });
  } else state.map.setView(CENTER, 9);
  state.layer.addLayers(placed.map((r) => marker(r, ranked && r._rank)
    .bindTooltip(esc([title(r), awardOf(r) && awardOf(r).label].filter(Boolean).join(" · ")))
    .on("click", () => openDetail(r.id))
    .on("keypress", (e) => { if (e.originalEvent.key === "Enter") openDetail(r.id); })
    .on("add", (e) => {  // divIcon 不吃 alt，螢幕閱讀器要靠 aria-label
      const pin = e.target.options.icon && e.target.getElement();
      if (pin) pin.setAttribute("aria-label", e.target.options.alt);
    })));
  const missing = list.length - placed.length;
  const legend = ranked ? "數字是推薦的順序，靠得很近的店合在一起，點一下會展開。" : $("michelin").value ? "紅色標籤是米其林獎項，黑色圓圈是附近幾家的合計，點一下會展開。"
    : "藍點有食記，灰點還沒有，紅色標籤是米其林餐廳。";
  $("map-note").textContent = `${legend}${state.here ? "外圈有光暈的藍點是你的位置。" : ""}${missing ? `另有 ${num(missing)} 家${picks ? `還查不到位置，${ranked ? "只列在下面" : "點進各區可以看到"}` : "沒有座標，只在列表中"}。` : ""}`;
}

function setView(view) {
  const leaving = state.view === "picks" && view !== "picks";
  state.view = view;
  document.querySelector(".layout").dataset.view = view;
  document.querySelectorAll(".views button").forEach((b) =>
    b.setAttribute("aria-pressed", String(b.dataset.view === view)));
  const picks = view === "picks";
  $("to-picks").setAttribute("aria-pressed", String(picks));
  $("picks").hidden = $("picks-back").hidden = !picks;
  if (leaving) renderList();
  $("map-wrap").hidden = view === "list";
  if (picks) $("picks-map").append($("map-wrap"));  // 同一張地圖，看推薦時搬到店家清單上面
  else if (leaving) document.querySelector(".layout > aside").before($("map-wrap"));
  $("to-map").hidden = !(state.list.length && $("michelin").value && view === "list");
  if (view !== "list" && !picks) renderMap();
  writeUrl();
}

/* ---------- 側欄 ---------- */
function postMeta(p) {
  let push = "";
  if (p.push !== undefined || p.boo !== undefined) push = `推 ${p.push || 0}、噓 ${p.boo || 0}`;
  else if (p.push_count >= 100) push = "推爆";
  else if (p.push_count > 0) push = `推文 ${p.push_count}`;
  else if (p.push_count < 0) push = "噓多於推";
  return [p.source === "ptt" ? "PTT" : p.source, p.author, p.date, push,
    p.sponsored || p.sponsored_suspected ? "疑似業配" : ""].filter(Boolean).join(" · ");
}
const postTitle = (p) => String(p.title || "").replace(/^\s*\[[^\]]*\]\s*/, "") || p.title;
const postLink = (p) => `<a href="${esc(safeUrl(p.url))}" target="_blank" rel="noopener">${esc(postTitle(p))}</a>`;

/* 金額不拆行 */
const postNote = (p, place) => [esc(postMeta(p)), esc(place || ""),
  p.price ? `<span class="nowrap">${esc(priceText(p.price))}</span>` : ""].filter(Boolean).join(" · ");

function renderSide() {
  const shops = state.shops.filter((r) => !state.city || r._city === state.city);  // 排行榜跟著城市切換
  const ranked = shops.filter(isRanked).sort(SORTS.score).slice(0, 10);
  const samples = (r) => (r.score ? r.score.samples : 0);
  const top = ranked.length ? ranked : shops.filter((r) => samples(r) > 1)
    .sort((a, b) => samples(b) - samples(a) || SORTS.score(a, b)).slice(0, 10);
  const min = state.meta.min_articles || 3;
  $("ranking-list").innerHTML = top.map((r) =>
    `<li><button type="button" data-id="${esc(r.id)}"><span>${esc(title(r))}</span><span class="note">${ranked.length ? esc(scoreText(r)) : `${samples(r)} 位作者`}</span></button></li>`).join("");
  $("ranking-title").textContent = ranked.length ? "排行榜" : "最多作者寫過";
  $("ranking-note").textContent = ranked.length
    ? `近一年有 ${min} 位以上不同作者寫過才計分，依 PTT 推文與站長評分計算。部落格多為好評，只計人數、不計分。`
    : `依近一年寫過的作者人數排序。滿 ${min} 位才計分，目前還沒有店家達到。`;
  const blogs = (state.meta.blogs || []).filter((b) => b.posts);
  $("blog-sources").innerHTML = blogs.map((b) =>
    `、<a href="${esc(safeUrl(b.url))}" target="_blank" rel="noopener">${esc(b.name)}</a>`).join("");
}

function renderLatest() {
  const narrowed = state.posts.length !== state.latest.length;
  $("latest-title").textContent = narrowed ? `符合條件的食記（${num(state.posts.length)} 篇）` : "最新食記";
  $("latest").innerHTML = state.posts.slice(0, state.latestShown).map((p) => {
    const shop = state.byId.get(p.restaurant_id);
    return `<li>${postLink(p)}<p class="note">${postNote(p, p.district)}</p>${shop
      ? `<button type="button" class="text-button" data-id="${esc(shop.id)}">看店家：${esc(title(shop))}</button>` : ""}</li>`;
  }).join("") || '<li class="note">沒有符合的食記。</li>';
  $("latest-more").hidden = state.latestShown >= state.posts.length;
}

/* ---------- 店家詳情 ---------- */
const DAYS = { Mo: "週一", Tu: "週二", We: "週三", Th: "週四", Fr: "週五", Sa: "週六", Su: "週日", PH: "國定假日" };
function hoursText(raw) {
  if (raw === "24/7") return "24 小時";
  return raw.replace(/\b(Mo|Tu|We|Th|Fr|Sa|Su|PH)\b/g, (d) => DAYS[d])
    .replace(/\b(off|closed)\b/g, "休息").replace(/\s*;\s*/g, "；")
    .replace(/(週.)-(週.)/g, "$1至$2").replace(/,\s*/g, "、");
}
const mapsUrl = (r) => `https://www.google.com/maps/search/?api=1&query=${
  encodeURIComponent([r.name, r.branch, r.address || officialName(r.district)].filter(Boolean).join(" "))}`;

async function fetchGoogle(r) {
  /* BYOK：用使用者自己的 key 即時抓取，不保存回傳內容。 */
  const key = store.get("google_places_key");
  const box = $("google-box");
  if (!key || !r.place_id) { box.hidden = true; return; }
  box.innerHTML = '<h3>Google 評分</h3><p class="note">向 Google 查詢中…</p>';
  let html;
  try {
    const resp = await fetch(`https://places.googleapis.com/v1/places/${encodeURIComponent(r.place_id)}?languageCode=zh-TW`, {
      headers: { "X-Goog-Api-Key": key, "X-Goog-FieldMask": "rating,userRatingCount,reviews,googleMapsUri" },
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const data = await resp.json();
    const reviews = (data.reviews || []).slice(0, 5).map((v) =>
      `<li>${esc(v.text && v.text.text)}<p class="note">${esc((v.authorAttribution && v.authorAttribution.displayName) || "Google 使用者")} · ${esc(v.rating)} 星</p></li>`).join("");
    html = `<p>${esc(data.rating ?? "尚無評分")}（${num(data.userRatingCount)} 則評論）</p><ul class="posts">${reviews}</ul><p class="note">即時取自 Google，本站不保存。</p>`;
  } catch (err) {
    html = `<p class="note">查詢失敗（${esc(err.message)}）。請確認金鑰、網址限制與用量額度。</p>`;
  }
  if (box.isConnected) box.innerHTML = `<h3>Google 評分</h3>${html}`;
}

/* 查證過的資料附上日期與來源 */
function checkedNote(r, key) {
  const url = safeUrl(r.info && r.info.sources && r.info.sources[key]);
  return url ? `<br><span class="note">${esc(r.info.checked)} 查證，<a href="${esc(url)}" target="_blank" rel="noopener nofollow">來源</a></span>` : "";
}

function hoursCaveat(r) {
  if (!(r.info && r.info.sources && r.info.sources.opening_hours)) return "";
  if (!/\d/.test(r.opening_hours)) return "（只查到公休日，時段請洽店家）";
  return /[A-Z][a-z]/.test(r.opening_hours) ? "" : "（來源沒有寫公休日）";
}

function detailHtml(r) {
  const info = r.info || {};
  const booking = safeUrl(info.booking_url);
  const phone = r.phone && r.phone.split(/[;,]/)[0].trim();
  const site = safeUrl(r.website);
  const siteLabel = site.replace(/^https?:\/\/(www\.)?/i, "").replace(/\/$/, "").slice(0, 60);
  const facts = [
    info.status && ["目前狀況", `<b>${esc(info.status)}</b>${checkedNote(r, "status")}`],
    ["地址", esc(r.address || (r.district ? `${officialName(r.district)}（詳細地址未登錄）` : "未登錄"))
      + (!isPlaced(r) ? '<br><span class="note">還沒有可靠的座標，所以不在地圖上。</span>'
        : r.at === "near" ? '<br><span class="note">地圖位置由附近的門牌推估，可能差上百公尺。</span>' : "")],
    ["每人費用", r.price ? `${esc(priceText(r.price).replace(/^每人 ?/, ""))}<br><span class="note">${r.price.note
      ? `${esc(r.price.note)}${r.price.amount >= 500 ? "，未含服務費" : ""}` : PRICE_BASIS[r.price.basis]}</span>${r.price.note ? checkedNote(r, "price") : ""}` : "價位未取得"],
    awardOf(r) && ["米其林", `${awardBadge(r)}<br><span class="note">依《臺灣米其林指南 ${esc(r.michelin.year)}》名單${
      r.michelin.names ? `，指南上的店名是${esc(r.michelin.names.join(" "))}` : ""}${
      r.michelin.notice ? `。${esc(r.michelin.notice)}` : ""}</span>`],
    r.opening_hours && ["營業時間", esc(hoursText(r.opening_hours)) + hoursCaveat(r) + checkedNote(r, "opening_hours")],
    RESERVE[info.reserve] && ["訂位", RESERVE[info.reserve]],
    phone && ["電話", `<a href="tel:${esc(phone.replace(/[^\d+]/g, ""))}">${esc(phone)}</a>`],
    site && ["網站", `<a href="${esc(site)}" target="_blank" rel="noopener nofollow">${esc(siteLabel)}</a>`],
    isRanked(r) && ["評分", `${esc(scoreText(r))}（${esc(r.score.samples)} 位作者）`],
  ].filter(Boolean);
  const s = r.summary || {};
  const posts = postsOf(r);
  const faved = state.favorites.has(r.id);
  const issue = `${REPO}/issues/new?template=restaurant-correction.yml&title=${encodeURIComponent(`[校正] ${title(r)}`)}`;
  const kind = kindText(r) + (r.cuisine_guessed ? "（由店名推定）" : "");
  return `
    <h2 id="detail-title">${esc(title(r))}</h2>
    <p class="note">${esc([r.district, kind].filter(Boolean).join(" · "))}</p>
    <div class="row">
      <button id="fav-btn" type="button" aria-pressed="${faved}">${faved ? "已收藏" : "收藏"}</button>
      <a class="link-button" href="${esc(mapsUrl(r))}" target="_blank" rel="noopener">在 Google 地圖開啟</a>
      ${booking ? `<a class="link-button" href="${esc(booking)}" target="_blank" rel="noopener nofollow">線上訂位</a>` : ""}
    </div>
    <dl>${facts.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl>
    ${s.text ? `<h3>摘要</h3><p>${esc(s.text)}</p>` : ""}
    ${(s.signature_items || []).length ? `<p>招牌：${s.signature_items.map(esc).join("、")}</p>` : ""}
    ${(s.price_mentions || []).length ? `<p>食記提到的價格：${s.price_mentions.map((p) => `NT$${esc(p)}`).join("、")}</p>` : ""}
    <h3>食記</h3>
    ${posts.length ? `<ul class="posts">${posts.map((p) => `<li>${postLink(p)}<p class="note">${postNote(p)}</p></li>`).join("")}</ul>
      ${isRanked(r) ? "" : `<p class="note">不同作者滿 ${state.meta.min_articles || 3} 位才計分，資料累積中。</p>`}`
    : "<p>近一年收錄的 PTT 與部落格裡，沒有找到這家店的食記。</p>"}
    <div class="row">
      <a class="link-button" href="https://www.ptt.cc/bbs/Food/search?q=${encodeURIComponent(r.name)}" target="_blank" rel="noopener">搜尋 PTT</a>
      <a class="link-button" href="https://www.dcard.tw/search?query=${encodeURIComponent(r.name)}" target="_blank" rel="noopener">搜尋 Dcard</a>
    </div>
    <div id="google-box"></div>
    <h3>資料有誤？</h3>
    <p class="note">${r.osm_ref ? `店家資料來自 <a href="https://www.openstreetmap.org/${esc(r.osm_ref)}" target="_blank" rel="noopener">OpenStreetMap</a>，可直接到那裡修正，本站約一週內同步。`
      : r.michelin ? "OpenStreetMap 還沒收錄這家店，店名與地址由站長依公開報導整理。"
      : r.at ? `OpenStreetMap 還沒收錄這家店，店名與地址依食記整理，位置${r.at === "near" ? "由附近的門牌推估" : "由門牌資料查得"}。` : ""}食記掛錯店請<a href="${esc(issue)}" target="_blank" rel="noopener">回報</a>。</p>`;
}

function openDetail(id) {
  const r = state.byId.get(id);
  if (!r) return;
  $("detail-content").innerHTML = detailHtml(r);
  $("fav-btn").addEventListener("click", () => {
    if (!state.favorites.delete(r.id)) state.favorites.add(r.id);
    store.set("favorites", JSON.stringify([...state.favorites]));
    const faved = state.favorites.has(r.id);
    $("fav-btn").setAttribute("aria-pressed", String(faved));
    $("fav-btn").textContent = faved ? "已收藏" : "收藏";
    renderList();
    if (state.view === "picks") renderPicks();
  });
  if (!$("detail").open) $("detail").showModal();
  $("detail").scrollTop = 0;
  document.title = `${title(r)}｜${SITE_NAME}`;
  history.replaceState(null, "", `#${encodeURIComponent(r.id)}`);
  fetchGoogle(r);
}

/* ---------- 啟動 ---------- */
const options = (rows) => rows.map(([v, n]) => `<option value="${esc(v)}">${esc(v)} ${num(n)}</option>`).join("");
/* 地區選單：每個市一組，第一項是整個市。切換到某個市時只列那個市的區 */
function fillDistricts() {
  const value = $("district").value;
  const all = Object.keys(state.meta.cities || {});
  const groups = (state.city ? [state.city] : all).map((city) => {
    const total = state.shops.filter((r) => r._city === city).length;
    const own = state.districts.filter(([d]) => state.cityOf.get(d) === city);
    return `<optgroup label="${esc(city)}">${options([[city, total], ...own])}</optgroup>`;
  });
  $("district").innerHTML = `<option value="">全部地區</option>${all.length ? groups.join("") : options(state.districts)}`;
  $("district").value = value;
}
/* 城市按鈕跟著地區選單走：選單的值是唯一依據，網址、分享與清除條件都不必另外處理 */
function syncCity() {
  const value = $("district").value;
  const city = value in (state.meta.cities || {}) ? value : cityText(value);
  $("cities").querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.city === city)));
  if (hasPicks()) $("to-picks").textContent = `${city in state.picks ? shortCity(city) : city ? "其他縣市" : ""}各區推薦餐廳`;
  if (city === state.city) return;
  state.city = city;
  // 正在用鍵盤逐項選地區時不縮短選單，否則按到台北市就到不了其他縣市
  if (!city || document.activeElement !== $("district")) fillDistricts();
  renderSide();
}
function fillFilters() {
  const count = (key) => {
    const tally = new Map();
    state.shops.forEach((r) => [].concat(r[key] || []).forEach((v) => tally.set(v, (tally.get(v) || 0) + 1)));
    return [...tally].sort((a, b) => b[1] - a[1]);
  };
  state.districts = count("district");
  fillDistricts();
  $("cities").hidden = !state.meta.cities;  // 範例資料沒有分市
  $("cities").querySelectorAll("button").forEach((b) => { b.disabled = false; });
  $("cuisine").insertAdjacentHTML("beforeend", options(count("cuisine")));
  const total = (want) => state.shops.filter((r) => awardOk(r, want)).length;
  $("michelin").hidden = !total("any");  // 範例資料沒有米其林名單
  [...$("michelin").options].forEach((o) => { if (o.value) o.textContent += ` ${num(total(o.value))}`; });
  if (state.meta.michelin) {
    $("michelin-source").hidden = false;
    $("michelin-source").textContent = `米其林標註依《臺灣米其林指南 ${state.meta.michelin.year}》名單，由公開報導整理，本站與米其林沒有合作關係。`;
  }
}
function keyStatus() {
  $("key-status").textContent = store.get("google_places_key")
    ? "已儲存金鑰。只有已對應 Google 地點的店家會顯示評分。" : "尚未設定金鑰。";
}
function openFromHash() {
  let id = location.hash.slice(1);
  try { id = decodeURIComponent(id); } catch { return; }
  if (id) openDetail(id);
}

async function init() {
  let data;
  try {
    const resp = await fetch("data/restaurants.json");
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    data = await resp.json();
    state.meta = data.meta || {};
    state.shops = data.restaurants || [];
    state.latest = data.latest_posts || [];
  } catch (err) {
    $("status").textContent = `資料載入失敗（${err.message}），請重新整理。自架時請先執行 python -m pipeline.build --live。`;
    return;
  }
  Object.entries(state.meta.cities || {}).forEach(([city, districts]) => districts.forEach((d) => state.cityOf.set(d, city)));
  state.shops.forEach((r) => { r._city = cityText(r.district); });
  state.picks = Object.fromEntries(Object.entries(data.recommendations || {}).filter(([, areas]) => Object.values(areas).some((items) => items.length)));
  state.latest.forEach((p) => { state.postByUrl.set(p.url, p); p._text = fold([p.title, p.city, shortCity(p.city || ""), p.address, p.source, p.author].join(" ")); });
  const collator = new Intl.Collator("zh-Hant-TW");
  [...state.shops].sort((a, b) => collator.compare(a.name, b.name)).forEach((r, i) => { r._order = i; });
  state.shops.forEach((r) => { prepare(r); state.byId.set(r.id, r); });
  const m = state.meta;
  $("facts").innerHTML = [
    `${num(state.shops.length)} 家店`,
    state.latest.length ? `近一年 ${num(state.latest.length)} 篇食記` : "",
    m.ptt_updated_at || m.osm_updated_at ? `${m.ptt_updated_at || m.osm_updated_at} 更新` : "",
  ].filter(Boolean).map((part) => `<span>${esc(part)}</span>`).join(" · ");
  if ($("sort").value === "near") $("sort").value = "score";  // 有些瀏覽器重新整理時會還原選單
  $("to-picks").hidden = !hasPicks();
  fillFilters(); readUrl(); applyFilters(); renderSide(); keyStatus();

  let timer;
  $("search").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(applyFilters, 150); });
  ["district", "cuisine", "price", "michelin", "fav-only", "posts-only"].forEach((id) => $(id).addEventListener("change", applyFilters));
  $("cities").addEventListener("click", (e) => {
    const button = e.target.closest("button");
    if (!button) return;
    state.city = button.dataset.city;  // 已選某一區時再按同一個市，會回到整個市
    fillDistricts();
    $("district").value = state.city;
    renderSide();
    applyFilters();
  });
  $("to-picks").addEventListener("click", () => (state.view === "picks" ? setView("list") : openPicks()));
  $("picks-back").addEventListener("click", () => { setView("list"); $("to-picks").focus({ preventScroll: true }); });
  $("picks").addEventListener("click", (e) => {
    const button = e.target.closest("button[data-place]");
    if (!button) return;
    const place = button.dataset.place;
    const city = place in state.picks ? place : state.cityOf.get(place);
    if (city !== state.city) {  // 選單只列目前這個市的行政區，換市要先重填
      state.city = city;
      fillDistricts();
      renderSide();
    }
    $("district").value = place;
    applyFilters();
    if (button.isConnected) return;
    $("picks-places").querySelector('[aria-pressed="true"]').focus({ preventScroll: true });
    $("picks").scrollIntoView({ block: "start" });
  });
  $("sort").addEventListener("change", () => {
    if (state.view === "picks") setView("list");
    if ($("sort").value !== "near") { applyFilters(); return; }
    $("sort").value = state.sort;  // 定位成功後才換成依距離
    if (!state.here) { locate(); return; }
    sortByNear();
    applyFilters();
  });
  $("near").addEventListener("click", () => {
    const picks = state.view === "picks";
    if (picks) setView("list");
    if (!state.here) { locate(); return; }
    if ($("sort").value === "near" && !picks) setHere(null);
    else sortByNear();
    applyFilters();
  });
  $("share").addEventListener("click", share);
  $("reset").addEventListener("click", () => {
    ["search", "district", "cuisine", "price", "michelin"].forEach((id) => { $(id).value = ""; });
    ["fav-only", "posts-only"].forEach((id) => { $(id).checked = false; });
    state.sortBefore = "score";
    $("sort").value = state.here ? "near" : "score";
    applyFilters();
    $("search").focus({ preventScroll: true });
  });
  $("controls").addEventListener("submit", (e) => { e.preventDefault(); applyFilters(); });
  $("more").addEventListener("click", () => {
    const from = state.shown;
    state.shown += PAGE;
    renderList();
    $("shops").children[from].firstElementChild.focus();
  });
  $("to-map").addEventListener("click", () => { setView("map"); document.querySelector('[data-view="map"][aria-pressed]').focus(); });
  $("latest-more").addEventListener("click", () => { state.latestShown += LATEST_PAGE * 2; renderLatest(); });
  document.querySelectorAll(".views button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));
  document.querySelector(".layout").addEventListener("click", (e) => {
    if (e.target.closest('a[href="#latest-title"]')) {  // 網址的 # 保留給店家，這裡只捲動
      e.preventDefault();
      $("latest-title").scrollIntoView({ block: "start" });
      return;
    }
    const target = e.target.closest("[data-id]");
    if (target) openDetail(target.dataset.id);
  });
  $("detail-close").addEventListener("click", () => $("detail").close());
  $("detail").addEventListener("click", (e) => { if (e.target === $("detail")) $("detail").close(); });
  $("detail").addEventListener("close", () => {
    document.title = SITE_TITLE;
    history.replaceState(null, "", location.pathname + location.search);
  });
  $("save-key").addEventListener("click", () => {
    const value = $("google-key").value.trim();
    if (value) { store.set("google_places_key", value); $("google-key").value = ""; }
    keyStatus();
  });
  $("clear-key").addEventListener("click", () => { store.remove("google_places_key"); keyStatus(); });
  window.addEventListener("hashchange", openFromHash);
  openFromHash();
}
init();
