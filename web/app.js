const $ = (selector) => document.querySelector(selector);
const rupees = (paise = 0) => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 }).format(paise / 100);
const safe = (value) => String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const localDate = (offset = 0) => { const d = new Date(); d.setDate(d.getDate() + offset); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; };
let data = null;
let activePage = 'home';
let soundOn = localStorage.getItem('chotu-sound') !== 'off';
let recognition = null;
let listening = false;
let notified = new Set();
let providerConfig = { openai: false, stt: false, tts: false };
let busy = false, speaking = false, recorder = null, recordingStarting = false;
let speechVersion = 0, speechRequest = null;
const replyPlayer = new AudioReplyPlayer();
const preferredLanguage = localStorage.getItem('chotu-language') || 'auto';
const sessionId = localStorage.getItem('chotu-session') || crypto.randomUUID();
localStorage.setItem('chotu-session', sessionId);
const controls = document.createElement('div');
controls.className = 'voice-controls';
controls.innerHTML = `<label>Speak in <select id="voiceLanguage" aria-label="Voice language"><option value="auto">Auto · English / हिन्दी</option><option value="en-IN">English</option><option value="hi-IN">हिन्दी</option></select></label><label class="handsfree"><input type="checkbox" id="handsFree"> Hands-free follow-ups</label><button type="button" id="newConversation" class="text-link">New conversation</button>`;
$('#commandForm').before(controls);
$('#voiceLanguage').value = preferredLanguage;
$('#voiceLanguage').addEventListener('change', () => { stopSpeaking(); localStorage.setItem('chotu-language', $('#voiceLanguage').value); if (!busy) voiceState('Ready. Tell me what you need.'); });
const thread = document.createElement('div');
thread.id = 'conversation'; thread.className = 'conversation'; thread.setAttribute('role', 'log'); thread.setAttribute('aria-live', 'polite');
controls.before(thread);
const providerLabel = document.createElement('p'); providerLabel.id = 'providerLabel'; providerLabel.className = 'provider-label';
$('.voice-card').append(providerLabel);

function appendMessage(role, content, invoiceId = null, error = false, language = null, spoken = null) {
  const message = document.createElement('div'); message.className = `chat-message ${role} ${error ? 'chat-error' : ''}`;
  message.innerHTML = `<span class="chat-avatar">${role === 'user' ? 'You' : 'c.'}</span><div><small>${role === 'user' ? 'YOU' : 'CHOTU'}</small><p>${safe(content)}</p>${invoiceId ? `<button class="invoice-chat-button" data-invoice="${Number(invoiceId)}">View invoice #${Number(invoiceId)}</button>` : ''}</div>`;
  thread.append(message); thread.scrollTop = thread.scrollHeight;
  if (role === 'assistant') {
    const replay = document.createElement('button'); replay.type = 'button'; replay.className = 'replay-reply';
    replay.textContent = '↻ Listen again'; replay.setAttribute('aria-label', 'Listen to this reply again');
    replay.addEventListener('click', () => { replyPlayer.unlock().catch(() => {}); speak(content, false, language, spoken, true); });
    message.lastElementChild.append(replay);
  }
}
function stopSpeaking() {
  speechVersion++; speaking = false;
  replyPlayer.stop();
  speechRequest?.abort(); speechRequest = null;
  if ('speechSynthesis' in window) speechSynthesis.cancel();
}
function voiceState(message) {
  $('#voiceHint').textContent = message;
  $('#micBtn').classList.toggle('listening', listening);
  $('#micBtn').setAttribute('aria-label', listening ? 'Stop recording and send' : 'Start voice command');
  $('#micButtonText').textContent = listening ? 'Finish speaking' : 'Speak to Chotu';
  $('#commandForm button').disabled = busy;
  $('#micBtn').disabled = busy || recordingStarting;
}
async function speak(message, followUp = false, language = null, spoken = null, force = false) {
  stopSpeaking(); const version = speechVersion;
  const after = () => {
    if (version !== speechVersion) return;
    speaking = false;
    voiceState(followUp ? 'Your turn. Tap the mic or type your reply.' : 'Ready. Tell me what you need.');
    if (followUp && $('#handsFree').checked && activePage === 'home' && !busy) toggleMic();
  };
  if (!soundOn && !force) { after(); return; }
  language ||= $('#voiceLanguage').value === 'hi-IN' || /[\u0900-\u097f]/.test(message) ? 'hi-IN' : 'en-IN';
  speaking = true; voiceState('Preparing Chotu’s reply…');
  if (providerConfig.tts) {
    try {
      speechRequest = new AbortController();
      const response = await fetch('/api/speak', { method: 'POST', signal: speechRequest.signal, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text: spoken || message, language }) });
      if (!response.ok) throw new Error((await response.json()).error);
      const bytes = await response.arrayBuffer(); if (version !== speechVersion) return;
      await replyPlayer.play(bytes, () => { if (version === speechVersion) voiceState('Chotu is speaking…'); });
      after(); return;
    } catch (error) {
      if (version !== speechVersion) return;
      providerLabel.textContent = `Gnani voice unavailable: ${error.message || 'playback failed'}. Using the browser voice.`;
    }
  }
  if (version !== speechVersion) return;
  if ('speechSynthesis' in window) {
    await new Promise(resolve => {
      if (speechSynthesis.getVoices().length) resolve();
      else { speechSynthesis.addEventListener('voiceschanged', resolve, { once: true }); setTimeout(resolve, 300); }
    });
    if (version !== speechVersion) return;
    const utterance = new SpeechSynthesisUtterance(spoken || message); utterance.lang = language;
    utterance.voice = speechSynthesis.getVoices().find(voice => voice.lang.toLowerCase() === language.toLowerCase()) || speechSynthesis.getVoices().find(voice => voice.lang.startsWith(language.slice(0, 2))) || null;
    utterance.rate = 0.97;
    voiceState('Chotu is speaking…');
    utterance.onend = after; utterance.onerror = after; speechSynthesis.speak(utterance);
  } else after();
}

async function api(path, options = {}) {
  const response = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...options });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || 'Something went wrong.');
  return body;
}
async function refresh() {
  data = await api('/api/state');
  render();
}
function showResponse(message, isError = false) {
  const box = $('#response');
  box.hidden = false;
  box.className = `response ${isError ? 'error' : 'success'}`;
  box.textContent = message;
  appendMessage('assistant', message, null, isError);
  speak(message);
}
async function runCommand(text) {
  const command = text.trim();
  if (!command || busy) return;
  $('#response').hidden = true;
  stopSpeaking(); busy = true;
  replyPlayer.unlock().catch(() => {});
  appendMessage('user', command);
  $('#commandInput').value = '';
  voiceState('Thinking…');
  let reply = null;
  try {
    const result = await api('/api/chat', { method: 'POST', body: JSON.stringify({ text: command, language: $('#voiceLanguage').value, session_id: sessionId, request_id: crypto.randomUUID() }) });
    appendMessage('assistant', result.message, result.invoice_id, !!result.provider_error, result.language, result.speech_text);
    reply = result;
    await refresh();
    if (result.page) openPage(result.page);
    if (result.matches) { $('#sellerSearch').value = result.search || ''; renderPartners(); }
    if (result.summary) { $('#reportMonth').value = result.summary.month; renderReport(result.summary); }
  } catch (error) {
    appendMessage('assistant', error.message, null, true);
    reply = { message: error.message, awaiting_reply: false };
  } finally {
    busy = false; voiceState('Ready for your next message.');
    if (reply) speak(reply.message, reply.awaiting_reply, reply.language, reply.speech_text);
  }
}
function openPage(page) {
  activePage = page;
  document.querySelectorAll('.page').forEach(el => el.classList.toggle('active', el.id === `${page}Page`));
  document.querySelectorAll('.nav-link').forEach(el => el.classList.toggle('active', el.dataset.page === page));
  $('#pageTitle').textContent = ({ home: 'Overview', inventory: 'Inventory', credit: 'Credit book', nearby: 'Nearby sellers', reminders: 'Reminders', reports: 'Reports' })[page];
  $('.sidebar').classList.remove('show');
  window.scrollTo({ top: 0, behavior: 'smooth' });
  if (page === 'reports') loadReport();
}
function empty(title, detail) { return `<div class="empty"><span>✦</span><strong>${safe(title)}</strong><p>${safe(detail)}</p></div>`; }
function render() {
  if (!data) return;
  const today = localDate();
  const todayInvoices = data.invoices.filter(i => i.created_at.startsWith(today));
  const todayTotal = todayInvoices.reduce((sum, i) => sum + i.total_paise, 0);
  const creditTotal = data.balances.reduce((sum, b) => sum + b.balance_paise, 0);
  const low = data.items.filter(i => i.stock <= i.low_at).length;
  const due = data.reminders.filter(r => r.due_at <= today).length;
  $('#todaySales').textContent = rupees(data.today_sales_paise ?? todayTotal);
  const orderCount = data.today_invoice_count ?? todayInvoices.length;
  $('#todayOrders').textContent = `${orderCount} invoice${orderCount === 1 ? '' : 's'}`;
  $('#totalCredit').textContent = rupees(creditTotal);
  $('#creditCustomers').textContent = `${data.balances.length} customer${data.balances.length === 1 ? '' : 's'}`;
  $('#itemCount').textContent = data.items.length;
  $('#lowCount').textContent = `${low} running low`;
  $('#dueCount').textContent = due;
  $('#creditHero').textContent = rupees(creditTotal);
  $('#creditHeroCount').textContent = `${data.balances.length} customer${data.balances.length === 1 ? '' : 's'}`;
  $('#activityList').innerHTML = data.activity.length ? data.activity.slice(0, 5).map(a => `<div class="activity"><span class="activity-icon">${a.kind === 'sale' ? '▤' : a.kind === 'price' ? '₹' : a.kind === 'reminder' ? '◷' : '＋'}</span><div><strong>${safe(a.detail)}</strong><small>${new Date(a.created_at).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}</small></div></div>`).join('') : empty('Nothing yet today', 'Try your first voice command to get started.');
  renderInventory(); renderCredit(); renderPartners(); renderReminders(); renderInvoices();
  checkAlerts();
}
function renderInventory() {
  const query = $('#itemSearch').value.toLowerCase().trim();
  const items = data.items.filter(i => i.name.toLowerCase().includes(query));
  $('#inventoryCount').textContent = `${items.length} items`;
  $('#inventoryRows').innerHTML = items.map(i => `<tr><td><div class="item-name"><span class="item-glyph">${safe(i.name[0])}</span><strong>${safe(i.name)}</strong></div></td><td>${rupees(i.price_paise)} <span class="muted">/ ${safe(i.unit)}</span></td><td>${Number(i.stock).toLocaleString('en-IN')} ${safe(i.unit)}</td><td><span class="status ${i.stock <= i.low_at ? 'low' : 'good'}">${i.stock <= i.low_at ? 'Running low' : 'In stock'}</span></td><td><button class="row-action" data-form="restock" data-item="${safe(i.name)}">Restock</button><button class="row-action" data-form="price" data-item="${safe(i.name)}">Price</button></td></tr>`).join('') || `<tr><td colspan="5">${empty('No items found', 'Try another search or add a new item.')}</td></tr>`;
}
function renderCredit() {
  $('#balanceList').innerHTML = data.balances.length ? data.balances.map(b => `<div class="balance-row"><span class="customer-avatar">${safe(b.customer[0].toUpperCase())}</span><div><strong>${safe(b.customer)}</strong><small>Outstanding credit</small></div><b>${rupees(b.balance_paise)}</b><button class="row-action" data-form="payment" data-customer="${safe(b.customer)}">Record payment</button></div>`).join('') : empty('All clear', 'Credit sales will appear here after you record them.');
}
function renderPartners() {
  const query = $('#sellerSearch').value.toLowerCase().trim();
  const partners = data.partners.filter(p => `${p.item} ${p.seller}`.toLowerCase().includes(query));
  $('#sellerCount').textContent = `${partners.length} quotes`;
  $('#partnerList').innerHTML = partners.length ? partners.map(p => `<div class="partner-row"><div class="partner-mark">⌁</div><div class="partner-main"><strong>${safe(p.item)}</strong><small>${safe(p.seller)} · ${Number(p.stock).toLocaleString('en-IN')} available</small></div><b>${rupees(p.price_paise)}</b>${p.phone ? `<a class="call-button" href="tel:${safe(p.phone)}">Call seller</a>` : '<span class="muted no-phone">Add phone to call</span>'}</div>`).join('') : empty('No seller quotes', 'Add a quote from a nearby seller to compare prices.');
}
function renderReminders() {
  const today = localDate();
  $('#reminderList').innerHTML = data.reminders.length ? data.reminders.map(r => `<div class="reminder-row"><span class="reminder-check">◷</span><div><strong>${safe(r.text)}</strong><small>${safe(r.customer ? `${r.customer} · ` : '')}${new Date(`${r.due_at}T12:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })}</small></div><span class="status ${r.due_at <= today ? 'low' : 'good'}">${r.due_at < today ? 'Overdue' : r.due_at === today ? 'Today' : 'Upcoming'}</span><button class="row-action" data-done="${r.id}">Done</button></div>`).join('') : empty('No open reminders', 'Say “Remind me tomorrow to call Ramesh”.');
}
function renderInvoices() {
  $('#invoiceList').innerHTML = data.invoices.length ? data.invoices.slice(0, 12).map(i => `<button class="invoice-row" data-invoice="${i.id}"><span>#${i.id}</span><strong>${safe(i.customer)}</strong><small>${new Date(i.created_at).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })}</small><b>${rupees(i.total_paise)}</b><span class="status ${i.payment === 'credit' ? 'low' : 'good'}">${i.payment === 'credit' ? 'Credit' : 'Paid'}</span></button>`).join('') : empty('No invoices yet', 'A sale creates an invoice automatically.');
}
async function loadReport() {
  if (!$('#reportMonth').value) $('#reportMonth').value = localDate().slice(0, 7);
  try { renderReport(await api(`/api/summary?month=${encodeURIComponent($('#reportMonth').value)}`)); }
  catch (error) { showResponse(error.message, true); }
}
function renderReport(report) {
  const previousInvoices = data.invoices;
  data.invoices = report.invoices || [];
  renderInvoices();
  data.invoices = previousInvoices;
  $('#reportSales').textContent = rupees(report.sales_paise);
  $('#reportInvoices').textContent = report.invoice_count;
  $('#reportCredit').textContent = rupees(report.credit_sales_paise);
  $('#reportCollected').textContent = rupees(report.collected_paise);
  $('#topItems').innerHTML = report.top_items.length ? report.top_items.map((item, index) => `<div class="top-item"><span>${index + 1}</span><strong>${safe(item.item_name)}</strong><small>${Number(item.quantity).toLocaleString('en-IN')} sold</small><b>${rupees(item.revenue_paise)}</b></div>`).join('') : empty('No sales in this month', 'Choose another month or record a sale.');
}
function field(label, name, type = 'text', value = '', extra = '') { return `<label class="field"><span>${label}</span><input name="${name}" type="${type}" value="${safe(value)}" ${extra} ${label.includes('(optional)') ? '' : 'required'}></label>`; }
const itemOptions = () => data.items.map(i => `<option value="${safe(i.name)}">${safe(i.name)} · ${rupees(i.price_paise)}/${safe(i.unit)}</option>`).join('');
function saleLine() { return `<div class="sale-line"><label class="field"><span>Item</span><select name="saleItem" required>${itemOptions()}</select></label>${field('Quantity', 'saleQuantity', 'number', 1, 'min="0.01" step="0.01"')}<button type="button" class="remove-line" title="Remove item">×</button></div>`; }
const forms = {
  sale: { title: 'New sale', button: 'Create invoice', html: () => `${field('Customer name', 'customer', 'text', 'Walk-in')}<div id="saleLines">${saleLine()}</div><button type="button" id="addSaleLine" class="add-line">+ Add another item</button><label class="field"><span>Payment</span><select name="payment"><option value="paid">Paid now</option><option value="credit">On credit / udhaar</option></select></label>${field('Credit due date (optional)', 'due_date', 'date', localDate(7), '')}` },
  item: { title: 'Add inventory item', button: 'Add item', html: () => `${field('Item name', 'name')}${field('Unit (kg, packet, piece…)', 'unit', 'text', 'piece')}<div class="form-pair">${field('Selling price (₹)', 'price', 'number', '', 'min="0" step="0.01"')}${field('Opening stock', 'stock', 'number', '0', 'min="0" step="0.01"')}</div>` },
  restock: { title: 'Restock item', button: 'Add stock', html: (name = '') => `${field('Item name', 'name', 'text', name)}${field('Quantity to add', 'quantity', 'number', '', 'min="0.01" step="0.01"')}` },
  price: { title: 'Change selling price', button: 'Update price', html: (name = '') => `${field('Item name', 'name', 'text', name)}${field('New price (₹)', 'price', 'number', '', 'min="0" step="0.01"')}` },
  payment: { title: 'Record credit payment', button: 'Record payment', html: (customer = '') => `${field('Customer name', 'customer', 'text', customer)}${field('Amount received (₹)', 'amount', 'number', '', 'min="0.01" step="0.01"')}` },
  reminder: { title: 'New reminder', button: 'Set reminder', html: () => `${field('What should I remind you?', 'text')}${field('Date', 'due_at', 'date', localDate(1))}${field('Customer (optional)', 'customer', 'text', '', '')}` },
  partner: { title: 'Add seller quote', button: 'Save quote', html: () => `${field('Seller name', 'seller')}${field('Item', 'item')}<div class="form-pair">${field('Their price (₹)', 'price', 'number', '', 'min="0" step="0.01"')}${field('Available stock', 'stock', 'number', '', 'min="0" step="0.01"')}</div>${field('Phone (optional)', 'phone', 'tel', '', '')}` },
};
let currentForm = '';
function openForm(kind, preset = '') {
  currentForm = kind;
  $('#dialogTitle').textContent = forms[kind].title;
  $('#submitAction').textContent = forms[kind].button;
  $('#formFields').innerHTML = forms[kind].html(preset);
  $('#formDialog').showModal();
  $('#formFields input').focus();
}
async function submitForm(event) {
  event.preventDefault();
  const form = $('#actionForm');
  if (!form.reportValidity()) return;
  const values = Object.fromEntries(new FormData(form).entries());
  if (currentForm === 'sale') {
    values.items = [...form.querySelectorAll('.sale-line')].map(line => ({ name: line.querySelector('[name="saleItem"]').value, quantity: line.querySelector('[name="saleQuantity"]').value }));
    if (values.payment !== 'credit') delete values.due_date;
  }
  values.kind = currentForm;
  try {
    const result = await api('/api/action', { method: 'POST', body: JSON.stringify(values) });
    $('#formDialog').close();
    showResponse(result.message);
    await refresh();
    if (result.invoice_id) openInvoice(result.invoice_id);
  } catch (error) { alert(error.message); }
}
async function openInvoice(id) {
  try {
    const { invoice, lines } = await api(`/api/invoice/${id}`);
    $('#invoiceNumber').textContent = `#${invoice.id}`;
    $('#invoiceContent').innerHTML = `<div class="invoice-meta"><span>${new Date(invoice.created_at).toLocaleString('en-IN')}</span><strong>Bill to: ${safe(invoice.customer)}</strong></div><div class="invoice-table"><div class="invoice-table-head"><span>Item</span><span>Qty</span><span>Rate</span><span>Amount</span></div>${lines.map(l => `<div><strong>${safe(l.item_name)}</strong><span>${Number(l.quantity).toLocaleString('en-IN')} ${safe(l.unit)}</span><span>${rupees(l.price_paise)}</span><b>${rupees(l.total_paise)}</b></div>`).join('')}</div><div class="invoice-total"><span>Total</span><strong>${rupees(invoice.total_paise)}</strong></div><p class="invoice-status">${invoice.payment === 'credit' ? `On credit${invoice.due_date ? ` · Due ${safe(invoice.due_date)}` : ''}` : 'Paid in full'}</p><p class="invoice-thanks">Thank you for shopping with us.</p>`;
    $('#invoiceDialog').showModal();
  } catch (error) { showResponse(error.message, true); }
}
function setupVoice() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) { if (!providerConfig.stt && !providerConfig.openai) $('#micBtn').title = 'Set a speech key to use the microphone in this browser.'; return; }
  recognition = new SpeechRecognition();
  recognition.lang = 'en-IN'; recognition.interimResults = true; recognition.continuous = false;
  recognition.onstart = () => { listening = true; voiceState('Listening… tap the microphone to stop.'); };
  recognition.onresult = (event) => {
    const transcript = [...event.results].map(result => result[0].transcript).join(' ');
    $('#commandInput').value = transcript;
    if (event.results[event.results.length - 1].isFinal) runCommand(transcript);
  };
  recognition.onerror = (event) => { voiceState(event.error === 'not-allowed' ? 'Microphone access is blocked. Allow it in your browser, or type a message.' : 'Could not hear that. Try again or type a message.'); };
  recognition.onend = () => { listening = false; $('#micBtn').classList.remove('listening'); $('#micButtonText').textContent = 'Speak to Chotu'; };
}
async function toggleMic() {
  if (busy || recordingStarting) return;
  stopSpeaking();
  replyPlayer.unlock().catch(() => {});
  if (!(providerConfig.stt || providerConfig.openai)) {
    if (!recognition) { showResponse('No speech key is set and this browser has no dictation. You can type here.', true); return; }
    recognition.lang = $('#voiceLanguage').value === 'auto' ? 'en-IN' : $('#voiceLanguage').value;
    try { if (listening) recognition.stop(); else recognition.start(); } catch { voiceState('Tap the mic to try again.'); }
    return;
  }
  if (listening && recorder) {
    listening = false; busy = true; const captured = recorder; recorder = null;
    voiceState('Transcribing your message…');
    try {
      const wav = await captured.stop();
      const response = await fetch(`/api/transcribe?language=${encodeURIComponent($('#voiceLanguage').value)}`, { method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: wav });
      const result = await response.json(); if (!response.ok) throw new Error(result.error);
      busy = false; await runCommand(result.text);
    } catch (error) { busy = false; showResponse(error.message, true); }
    finally { busy = false; if (!speaking) voiceState('Ready. Tap the mic to speak.'); }
    return;
  }
  recordingStarting = true; voiceState('Opening microphone…');
  const candidate = new WavRecorder();
  try {
    await candidate.start(() => { if (listening && recorder === candidate) toggleMic(); });
    recorder = candidate; listening = true;
    voiceState('Listening… pause when finished, or tap the microphone to send.');
  } catch (error) {
    showResponse(error.name === 'NotAllowedError' ? 'Microphone access was blocked. Allow it in your browser and try again.' : 'The microphone could not start. Use Chrome or Edge on localhost or HTTPS, or type your message.', true);
  } finally { recordingStarting = false; $('#micBtn').disabled = busy; }
}
async function initializeAssistant() {
  providerConfig = await api('/api/config');
  providerLabel.textContent = `${providerConfig.stt ? 'Gnani speech input' : providerConfig.openai ? 'OpenAI speech input' : 'Browser dictation'} · ${providerConfig.openai ? 'OpenAI conversation' : 'Built-in conversation'} · ${providerConfig.tts ? 'Gnani spoken replies' : 'Browser spoken replies'}`;
  const saved = await api(`/api/conversation?session_id=${encodeURIComponent(sessionId)}`);
  if (saved.history.length) saved.history.forEach(item => appendMessage(item.role === 'user' ? 'user' : 'assistant', item.content, item.invoice_id, false, item.language));
  else {
    const shop = data || await api('/api/state');
    appendMessage('assistant', shop.items.length
      ? "Hi, I'm Chotu. Tell me what happened in your shop. You can say, ‘I sold sugar for 200 rupees.’"
      : "Hi, I'm Chotu. Let's add your first item. Say, ‘Add 10 kg sugar at 50 rupees per kg.’");
  }
  setupVoice();
}
function checkAlerts() {
  if (!('Notification' in window) || Notification.permission !== 'granted') return;
  data.reminders.filter(r => r.due_at <= localDate() && !notified.has(r.id)).forEach(r => { new Notification('Chotu reminder', { body: r.text }); notified.add(r.id); });
}
document.addEventListener('click', async (event) => {
  const nav = event.target.closest('[data-page]'); if (nav) return openPage(nav.dataset.page);
  const form = event.target.closest('[data-form]'); if (form) return openForm(form.dataset.form, form.dataset.item || form.dataset.customer || '');
  const command = event.target.closest('[data-command]'); if (command) return runCommand(command.dataset.command);
  const invoice = event.target.closest('[data-invoice]'); if (invoice) return openInvoice(invoice.dataset.invoice);
  const done = event.target.closest('[data-done]'); if (done) { try { await api('/api/action', { method: 'POST', body: JSON.stringify({ kind: 'reminder_done', id: Number(done.dataset.done) }) }); await refresh(); } catch (error) { alert(error.message); } }
  if (event.target.id === 'addSaleLine') $('#saleLines').insertAdjacentHTML('beforeend', saleLine());
  if (event.target.classList.contains('remove-line')) { if (document.querySelectorAll('.sale-line').length > 1) event.target.closest('.sale-line').remove(); }
});
$('#commandForm').addEventListener('submit', event => { event.preventDefault(); runCommand($('#commandInput').value); });
$('#actionForm').addEventListener('submit', submitForm);
$('#itemSearch').addEventListener('input', renderInventory);
$('#sellerSearch').addEventListener('input', renderPartners);
$('#reportMonth').addEventListener('change', loadReport);
$('#micBtn').addEventListener('click', toggleMic);
$('#topMicBtn').addEventListener('click', () => { openPage('home'); $('#micBtn').click(); });
$('#soundBtn').addEventListener('click', () => { soundOn = !soundOn; localStorage.setItem('chotu-sound', soundOn ? 'on' : 'off'); $('#soundBtn').classList.toggle('muted-sound', !soundOn); $('#soundBtn').setAttribute('aria-pressed', String(soundOn)); if (!soundOn) stopSpeaking(); });
$('#newConversation').addEventListener('click', () => { stopSpeaking(); localStorage.removeItem('chotu-session'); location.reload(); });
$('#closeDialog').addEventListener('click', () => $('#formDialog').close());
$('#cancelDialog').addEventListener('click', () => $('#formDialog').close());
$('#closeInvoice').addEventListener('click', () => $('#invoiceDialog').close());
$('#printInvoice').addEventListener('click', () => window.print());
$('#menuBtn').addEventListener('click', () => $('.sidebar').classList.toggle('show'));
$('#notifyBtn').addEventListener('click', async () => { if (!('Notification' in window)) return alert('Browser notifications are unavailable here.'); const permission = await Notification.requestPermission(); if (permission === 'granted') { checkAlerts(); alert('Browser alerts are enabled while this page is open.'); } });
const today = new Date();
$('#todayLabel').textContent = today.toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' });
$('#dateCardDay').textContent = today.getDate();
$('#dateCardMonth').textContent = today.toLocaleDateString('en-IN', { month: 'long', year: 'numeric' });
$('#soundBtn').classList.toggle('muted-sound', !soundOn);
initializeAssistant().catch(error => showResponse(`Assistant could not connect: ${error.message}`, true));
refresh().catch(error => showResponse(`Could not load your shop: ${error.message}`, true));
setInterval(() => refresh().catch(() => {}), 60_000);
window.addEventListener('resize', () => { thread.scrollTop = thread.scrollHeight; });
