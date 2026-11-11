'use strict';

const key = document.getElementById('app-key');
const connectionFields = document.getElementById('connection-fields');
const searchFields = document.getElementById('search-fields');
const corpus = document.getElementById('corpus');
const query = document.getElementById('query');
const topK = document.getElementById('top-k');
const cancel = document.getElementById('cancel');
const status = document.getElementById('status');
const summary = document.getElementById('summary');
const results = document.getElementById('results');
let connected = false;
let queryLimit = 0;
let controller = null;

/** Build nodes as text so corpus content can never become executable markup. */
function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

/** Keep controls and accessible busy state aligned with the single pending request. */
function setBusy(operation) {
  connectionFields.disabled = Boolean(operation);
  searchFields.disabled = Boolean(operation) || !connected;
  cancel.hidden = operation !== 'search';
  document.querySelector('.results-area').setAttribute('aria-busy', String(Boolean(operation)));
  document.getElementById('search').textContent = operation === 'search' ? 'Searching…' : 'Search';
}

/** Clear authenticated discoveries/results whenever the supplied credential changes. */
function resetConnection() {
  connected = false;
  corpus.replaceChildren();
  results.replaceChildren(element('p', 'empty-state', 'Your search results will appear here, with source details for each passage.'));
  summary.textContent = '';
  summary.hidden = true;
  status.textContent = 'Enter your application key to load available corpora.';
  status.dataset.error = 'false';
  document.getElementById('query-help').textContent = 'Load your corpora to begin.';
  setBusy(null);
}

/** Authenticate only against this origin; never save keys, cookies, or request bodies. */
async function request(path, body) {
  let response;
  try {
    response = await fetch(path, {
      method: body ? 'POST' : 'GET',
      headers: {Authorization: `Bearer ${key.value}`, ...(body ? {'Content-Type': 'application/json'} : {})},
      body: body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
      credentials: 'omit', cache: 'no-store', redirect: 'error',
    });
  } catch (error) {
    if (error.name === 'AbortError') throw error;
    throw new Error('Could not reach the server. Check your connection and try again.');
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const message = data?.error?.message || `Request failed (HTTP ${response.status}).`;
    throw new Error(message + (data?.request_id ? ` Request: ${data.request_id}` : ''));
  }
  if (data === null) throw new Error('The server did not return JSON. Check its address and try again.');
  return data;
}

/** Make only absolute HTTP(S) source locators clickable; other provenance stays plain text. */
function sourceNode(locator) {
  let url;
  try { url = new URL(locator); } catch { return element('span', '', locator); }
  if (!['https:', 'http:'].includes(url.protocol)) return element('span', '', locator);
  const link = element('a', '', locator);
  link.href = url.href;
  link.target = '_blank';
  link.rel = 'noopener noreferrer';
  return link;
}

/** Render exact passage text and provenance without interpreting any response field as HTML. */
function renderResults(data) {
  const fragment = document.createDocumentFragment();
  for (const row of data.results) {
    const card = element('article', 'result-card', '');
    card.append(element('h3', '', `${row.rank}. ${row.title || row.document_id}`));
    if (row.section_path.length) card.append(element('p', 'section-path', row.section_path.join(' › ')));
    card.append(element('p', 'passage', row.text));
    const details = document.createElement('dl');
    for (const [label, value] of [['Document', row.document_id], ['Passage', row.passage_id]]) {
      details.append(element('dt', '', label), element('dd', '', value));
    }
    const source = element('dd', '', '');
    source.append(sourceNode(row.source_locator));
    details.append(element('dt', '', 'Source'), source);
    card.append(details);
    fragment.append(card);
  }
  if (!data.results.length) fragment.append(element('p', 'empty-state', 'No passages returned for this search.'));
  results.replaceChildren(fragment);
  const count = data.results.length;
  status.textContent = `${count} passage${count === 1 ? '' : 's'} returned.`;
  summary.textContent = `Corpus: ${data.corpus_id} · Revision: ${data.corpus_revision} · Request: ${data.request_id}`;
  summary.hidden = false;
}

/** Discover configured corpora only after the operator has supplied an application credential. */
async function connect(event) {
  event.preventDefault();
  resetConnection();
  controller = new AbortController();
  setBusy('connect');
  status.textContent = 'Loading corpora…';
  try {
    const data = await request('/v1/corpora');
    for (const name of data.corpus_ids) {
      const option = element('option', '', name);
      option.value = name;
      corpus.append(option);
    }
    queryLimit = data.max_query_chars;
    document.getElementById('query-help').textContent = `Up to ${queryLimit} characters.`;
    connected = true;
    status.textContent = 'Ready. Choose a corpus and enter your query.';
  } catch (error) {
    status.textContent = error.name === 'AbortError' ? 'Connection cancelled.' : error.message;
    status.dataset.error = 'true';
  } finally {
    controller = null;
    setBusy(null);
  }
}

/** Submit one bounded search and use cancellation to release server-side work on disconnect. */
async function search(event) {
  event.preventDefault();
  query.setCustomValidity('');
  if (!query.value.trim()) query.setCustomValidity('Enter a nonblank query.');
  else if (Array.from(query.value).length > queryLimit) query.setCustomValidity(`Use at most ${queryLimit} characters.`);
  if (!query.reportValidity()) return;
  controller = new AbortController();
  setBusy('search');
  results.replaceChildren();
  summary.hidden = true;
  status.textContent = 'Searching the selected corpus…';
  status.dataset.error = 'false';
  try {
    renderResults(await request('/v1/search', {corpus_id: corpus.value, query: query.value, top_k: topK.valueAsNumber}));
  } catch (error) {
    status.textContent = error.name === 'AbortError' ? 'Search cancelled.' : error.message;
    status.dataset.error = String(error.name !== 'AbortError');
  } finally {
    controller = null;
    setBusy(null);
  }
}

/** Drop credentials and private visible results when explicitly cleared or leaving the page. */
function forgetKey() {
  controller?.abort();
  key.value = '';
  query.value = '';
  resetConnection();
}

document.getElementById('connect-form').addEventListener('submit', connect);
document.getElementById('search-form').addEventListener('submit', search);
document.getElementById('forget').addEventListener('click', forgetKey);
cancel.addEventListener('click', () => controller?.abort());
key.addEventListener('input', resetConnection);
query.addEventListener('input', () => query.setCustomValidity(''));
window.addEventListener('pagehide', forgetKey);
