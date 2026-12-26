const $ = (id) => document.getElementById(id);
const SIGNALS = {
  bm25: '단어 일치 (BM25F)', semantic: '의미 유사도', first_stage: '1차 랭킹',
  clicks: '이 검색어에서의 클릭 반응', source_clicks: '출처의 클릭 반응', title_exact: '제목 일치', proximity: '단어 근접도',
  pagerank: '링크 권위 (PageRank)', source: '출처의 주제 집중도', freshness: '최신성',
};
const COLLECTIONS = { web: '웹문서', news: '뉴스', blog: '블로그', knowledge: '지식백과' };
let state = { q: '', tab: '', offset: 0, exact: false }, request = 0, tabs = {};

// 수집한 페이지의 내용은 믿을 수 없으므로 HTML이 아니라 항상 텍스트로 넣는다.
function el(tag, text, attrs = {}) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

async function get(path, params) {
  const response = await fetch(`${path}?${new URLSearchParams(params)}`, { headers: { 'X-Search-UI': '1' } });
  const data = await response.json();
  if (!response.ok) throw new Error(data?.error ?? '요청에 실패했습니다');
  return data;
}

function readable(url) {
  try { return decodeURI(url); } catch { return url; }
}

function reportClick(searchId, url) {
  // keepalive: 페이지를 떠나도 전송이 끊기지 않는다.
  fetch('/api/click', {
    method: 'POST', keepalive: true, headers: { 'X-Search-UI': '1', 'Content-Type': 'application/json' },
    body: JSON.stringify({ search_id: searchId, url }),
  }).catch(() => {});
}

function card(r, searchId) {
  const li = el('li'), h2 = el('h3'), p = el('p');
  const link = el('a', r.title, { href: r.url });
  if (searchId) {
    link.addEventListener('click', () => reportClick(searchId, r.url));
    link.addEventListener('auxclick', (e) => { if (e.button === 1) reportClick(searchId, r.url); });
  }
  h2.append(link);
  for (const [text, hit] of r.snippet) p.append(hit ? el('mark', text) : text);
  const details = el('details'), table = el('table');
  details.append(el('summary', `점수 ${r.score.toFixed(2)}`));
  for (const [key, value] of Object.entries(r.signals)) {
    const row = el('tr');
    row.append(el('th', SIGNALS[key] ?? key, { scope: 'row' }), el('td', value.toFixed(2)));
    table.append(row);
  }
  details.append(table);
  li.append(h2, el('div', readable(r.url), { class: 'url' }), p, details);
  return li;
}

function renderSpelling(data) {
  const box = $('spelling');
  const link = (label, q, exact) => {
    const button = el('button', label, { type: 'button' });
    button.onclick = () => { tabs = {}; run({ q, tab: '', offset: 0, exact }); };
    return button;
  };
  box.hidden = !(data.corrected || data.suggestion);
  if (data.corrected) {
    const shown = data.corrected.replace(/^in:\S+ /, '');
    box.replaceChildren(el('strong', shown), ' 검색 결과입니다. ', link(`${state.q} 그대로 검색`, state.q, true));
  } else if (data.suggestion) {
    const shown = data.suggestion.replace(/^in:\S+ /, '');
    box.replaceChildren('혹시 이것을 찾으셨나요? ', link(shown, shown, false));
  }
}

function renderBlocks(data) {
  let start = 0;
  for (const block of data.blocks) {
    const name = COLLECTIONS[block.collection] ?? block.collection;
    const li = el('li', null, { class: 'block' }), list = el('ol');
    list.append(...data.results.slice(start, start + block.shown).map((r) => card(r, data.search_id)));
    start += block.shown;
    li.append(el('h2', name), list);
    if (block.total > block.shown) {
      const more = el('button', `${name} ${block.total}건 모두 보기`, { type: 'button' });
      more.onclick = () => { scrollTo(0, 0); run({ ...state, tab: block.collection, offset: 0 }); };
      li.append(more);
    }
    $('results').append(li);
  }
}

function renderTabs() {
  const all = Object.values(tabs).reduce((a, b) => a + b, 0);
  const entries = [['', '전체', all], ...Object.entries(tabs).map(([k, n]) => [k, COLLECTIONS[k] ?? k, n])];
  $('tabs').replaceChildren(...entries.map(([key, label, n]) => {
    const button = el('button', `${label} ${n}`, { type: 'button', 'aria-pressed': key === state.tab });
    button.onclick = () => run({ ...state, tab: key, offset: 0 });
    return button;
  }));
}

async function run(next, push = true) {
  state = next;
  const id = ++request;
  $('q').value = state.q;
  document.title = state.q ? `${state.q} - 검색엔진` : '검색엔진';
  if (state.offset === 0) {
    $('results').replaceChildren();
    $('more').hidden = true;
    $('spelling').hidden = true;
  }
  if (push && state.offset === 0) {
    history.pushState(null, '', `?${new URLSearchParams({ q: state.q, ...(state.tab && { in: state.tab }), ...(state.exact && { exact: 1 }) })}`);
  }
  if (!state.q) { $('status').textContent = ''; $('tabs').replaceChildren(); return; }
  try {
    const q = state.tab ? `in:${state.tab} ${state.q}` : state.q;
    const data = await get('/api/search', {
      q, offset: state.offset, ...(state.exact && { exact: 1 }), ...(!state.tab && { blocks: 1 }),
    });
    if (id !== request) return;  // 더 늦게 보낸 검색이 있으면 이 응답은 버린다.
    if (!state.tab) tabs = data.collections;
    else if (!Object.keys(tabs).length) tabs = data.collections;
    renderTabs();
    renderSpelling(data);
    const missing = data.missing.length ? ` · 색인에 없는 단어: ${data.missing.join(', ')}` : '';
    $('status').textContent = (data.total ? `${data.total}건` : '검색 결과가 없습니다. 다른 단어로 검색해 보세요.') + missing;
    if (data.blocks.length) renderBlocks(data);
    else $('results').append(...data.results.map((r) => card(r, data.search_id)));
    $('more').hidden = data.blocks.length > 0 || state.offset + data.results.length >= data.total;
  } catch (error) {
    if (id === request) $('status').textContent = `검색하지 못했습니다: ${error.message}`;
  }
}

function fromUrl() {
  const params = new URLSearchParams(location.search);
  tabs = {};
  run({ q: params.get('q') ?? '', tab: params.get('in') ?? '', offset: 0, exact: params.get('exact') === '1' }, false);
}

let timer;
$('q').addEventListener('input', () => {
  clearTimeout(timer);
  timer = setTimeout(async () => {
    const q = $('q').value;
    const titles = await get('/api/suggest', { q }).catch(() => []);
    if (q === $('q').value) $('suggestions').replaceChildren(...titles.map((t) => el('option', null, { value: t })));
  }, 120);
});
$('form').addEventListener('submit', (event) => {
  event.preventDefault();
  tabs = {};
  run({ q: $('q').value.trim(), tab: '', offset: 0, exact: false });
});
$('more').onclick = () => run({ ...state, offset: state.offset + 10 });
addEventListener('popstate', fromUrl);
fromUrl();
