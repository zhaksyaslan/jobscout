'use strict';
const $ = id => document.getElementById(id);
const state = {id: null, collection: null, offset: 0, next: null, total: 0, chats: new Map(), request: 0, applicationFilter: 'all', order: localStorage.getItem('date-order') === 'asc' ? 'asc' : 'desc'};
const labels = {pending: 'Готов к продолжению', completed: 'Сбор завершён', partial_error: 'Есть ошибки источников', error: 'Ошибка'};
async function api(path, method = 'GET', body) {
  const options = {method, headers: {}};
  if (method !== 'GET') { options.headers['Content-Type'] = 'application/json'; options.body = JSON.stringify(body ?? {}); }
  return requestJSON(`/api${path}`, options);
}
function alertError(error) { $('alert').textContent = errorText(error); $('alert').hidden = false; }
function clearError() { $('alert').hidden = true; }
function node(tag, cls, text) { const element = document.createElement(tag); if (cls) element.className = cls; if (text !== undefined) element.textContent = text; return element; }
function dateText(value) { return localizedDate(value); }
function chatName(id) { return state.chats.get(String(id)) || t('source_name',{id}); }
function title(text) { return (text.split('\n').find(line => line.trim()) || t("Сообщение без текста")).trim().slice(0, 115); }
function tags(words) { const box = node('div', 'tags'); words.forEach(word => box.append(node('span','tag',word))); return box; }
function localDate(date) { const pad = n => String(n).padStart(2,'0'); return `${date.getFullYear()}-${pad(date.getMonth()+1)}-${pad(date.getDate())}`; }
function rangeDate(value, next = false) { const [y,m,d] = value.split('-').map(Number); return new Date(y,m-1,d+(next ? 1 : 0)).toISOString(); }
function updateControls() {
  const c = state.collection;
  $('summary').hidden = !c;
  $('resume').hidden = !c || c.running || c.status === 'completed';
  $('stop').hidden = !c?.running;
  $('previous').disabled = state.offset === 0 || !!c?.running;
  $('next').disabled = state.next === null || !!c?.running;
  if (!c) return;
  $('status').textContent = c.running ? t("Собираем сообщения…") : t(labels[c.status]);
  const scanned = c.sources.reduce((sum,s) => sum+s.scanned_count,0);
  const done = c.sources.filter(s => s.status === 'completed').length;
  $('progress').textContent = t('progress',{scanned,done,total:c.sources.length,matches:state.total});
  $('filters').textContent = t('filters',{from:dateText(c.date_from),to:dateText(c.date_to),keywords:c.keywords.join(' / ') || t("Все сообщения")});
  const sourceErrors=c.sources.filter(source=>source.error);
  if(sourceErrors.length) alertError(new Error(errorText(sourceErrors[0].error)));
  if (c.run_error) alertError(new Error(errorText(c.run_error)));
}
async function loadSearches(preferred = state.id) {
  const collections = await api('/collections');
  $('saved-search').replaceChildren(node('option','', t("Выберите или создайте поиск")));
  $('saved-search').firstChild.value = '';
  collections.forEach(c => {
    const option = node('option','', t('search_option',{keywords:c.keywords.join(', ') || t("Все сообщения"),date:dateText(c.created_at),count:c.vacancy_count ?? c.matched_count}));
    option.value = c.id; $('saved-search').append(option);
  });
  const selected = collections.find(c => c.id === preferred) || collections[0];
  if (selected) { $('saved-search').value = selected.id; await selectCollection(selected.id); }
}
async function selectCollection(id) {
  state.id = id || null; state.offset = 0; state.collection = null; state.request++;
  if (!id) { $('cards').replaceChildren(); $('count').textContent = '0'; $('empty').hidden = false; $('pagination').hidden = true; updateControls(); return; }
  await refresh();
}
async function refresh() {
  if (!state.id) return;
  const id = state.id, request = ++state.request;
  {
    const [c, page] = await Promise.all([api(`/collections/${id}`), api(`/collections/${id}/messages?limit=24&offset=${state.offset}&order=${state.order}&application_filter=${state.applicationFilter}`)]);
    if (id !== state.id || request !== state.request) return;
    state.collection = c; state.next = page.next_offset; state.total = page.total;
    renderCards(page.messages); updateControls();
  }
}
function renderCards(messages) {
  $('count').textContent = String(state.total);
  $('empty').hidden = messages.length > 0;
  if (state.collection) {
    $('empty').querySelector('h3').textContent = state.collection.running ? t("Ищем подходящие сообщения") : t("Пока нет совпадений");
    $('empty').querySelector('p').textContent = state.collection.status === 'completed' ? t("Создайте поиск с другими словами или расширьте период.") : t("Запустите или продолжите сбор. Прогресс доступен выше.");
  }
  $('cards').replaceChildren(...messages.map(message => {
    const card = node('button',message.application_status === 'sent' ? 'card card-applied' : 'card'); card.type = 'button';
    const meta = node('div','card-meta'); meta.append(node('span',state.chats.has(String(message.chat_id)) ? 'user-content' : '', chatName(message.chat_id)), node('span','', dateText(message.date)));
    const footer = node('div','card-footer'); footer.append(node('span','',t('message_id',{id:message.id})),node('span','',t("Читать полностью →")));
    card.append(meta,node('h3','',title(message.text)),node('div','card-preview',message.text),tags(message.matched_keywords));
    if (message.application_status) card.append(node('p','application-state',t(deliveryLabels[message.application_status])));
    card.append(footer);
    card.addEventListener('click', () => openMessage(message).catch(alertError));
    return card;
  }));
  $('pagination').hidden = state.total <= 24;
  $('page-label').textContent = t('page_range',{from:Math.min(state.offset+1,state.total),to:Math.min(state.offset+24,state.total),total:state.total});
}
async function openMessage(message) {
  const id = state.id;
  const full = await api(`/collections/${id}/messages/${message.chat_id}/${message.id}`);
  if (id !== state.id) return;
  $('message-heading').textContent = title(full.text);
  $('message-meta').textContent = t('message_meta',{name:chatName(full.chat_id),date:dateText(full.date),id:full.id});
  $('telegram-message').hidden = !full.telegram_url;
  if(full.telegram_url) $('telegram-message').href = full.telegram_url;
  else $('telegram-message').removeAttribute('href');
  $('message-text').textContent = full.text || t("Сообщение без текста");
  $('message-tags').replaceChildren(tags(full.matched_keywords));
  if (!$('message-dialog').open) $('message-dialog').showModal();
  await loadCompose(full, id);
}
$('load-chats').addEventListener('click', async () => {
  clearError(); $('load-chats').disabled = true; $('chat-hint').textContent = t("Подключаемся к Telegram…");
  try {
    const chats = await api(`/chats?folder_id=${encodeURIComponent($('folder-select').value)}`);
    const checked = new Set([...document.querySelectorAll('#chat-list input:checked')].map(el => el.value));
    state.chats = new Map(chats.map(c => [String(c.id),c.name]));
    $('chat-list').replaceChildren(...chats.map(chat => {
      const label = node('label'); const input = document.createElement('input'); input.type = 'checkbox'; input.value = String(chat.id); input.checked = checked.has(input.value);
      label.append(input,node('span','user-content',chat.name)); return label;
    }));
    $('chat-list').hidden = false; $('chat-hint').textContent = t('chat_count',{count:chats.length});
    await refresh();
  } catch(error) { alertError(error); $('chat-hint').textContent = t("Не удалось загрузить чаты. Можно указать ID вручную."); }
  finally { $('load-chats').disabled = false; }
});
$('search-form').addEventListener('submit', async event => {
  event.preventDefault(); clearError(); $('create-search').disabled = true;
  try {
    const rawIds = [...document.querySelectorAll('#chat-list input:checked')].map(el => el.value).concat($('chat-ids').value.split(/[\s,;]+/).filter(Boolean));
    if (!rawIds.length || rawIds.some(id => !/^-?\d+$/.test(id) || !Number.isSafeInteger(Number(id)) || Number(id) === 0)) throw new Error(t("Выберите чаты или укажите корректные числовые ID источников."));
    if ($('date-from').value > $('date-to').value) throw new Error(t("Дата начала должна быть не позже даты окончания."));
    const created = await api('/collections','POST', {chat_ids: [...new Set(rawIds.map(Number))], date_from: rangeDate($('date-from').value), date_to: rangeDate($('date-to').value,true), keywords: $('keywords').value.split(',').map(w => w.trim()).filter(Boolean)});
    await loadSearches(created.id);
    await api(`/collections/${created.id}/start`,'POST'); await refresh();
  } catch(error) { alertError(error); }
  finally { $('create-search').disabled = false; }
});
$('saved-search').addEventListener('change', () => selectCollection($('saved-search').value).catch(alertError));
$('refresh').addEventListener('click', () => { clearError(); loadSearches().catch(alertError); });
$('resume').addEventListener('click', async () => { clearError(); $('resume').disabled = true; try { await api(`/collections/${state.id}/start`,'POST'); await refresh(); } catch(e) { alertError(e); } finally { $('resume').disabled = false; } });
$('stop').addEventListener('click', async () => { $('stop').disabled = true; try { await api(`/collections/${state.id}/stop`,'POST'); await refresh(); } catch(e) { alertError(e); } finally { $('stop').disabled = false; } });
$('previous').addEventListener('click', () => { state.offset = Math.max(0,state.offset-24); refresh().catch(alertError); });
$('next').addEventListener('click', () => { if (state.next !== null) { state.offset = state.next; refresh().catch(alertError); } });
$('close-dialog').addEventListener('click', () => $('message-dialog').close());
const today = new Date(), startDate = new Date(); startDate.setDate(startDate.getDate()-7);
$('date-from').value = localDate(startDate); $('date-to').value = localDate(today);
$('timezone').textContent = t('zone',{zone:Intl.DateTimeFormat().resolvedOptions().timeZone});
loadSearches().catch(alertError);
setInterval(() => { if (state.collection?.running && !document.hidden) refresh().catch(alertError); },1500);

// Outreach: editing and preview never send messages. Only send-application does.
const outreach = {settings: null, recipients: [], message: null, collectionId: null, draft: null, version: 0};
const deliveryLabels = {draft:'Черновик готов',sending:'Отправка выполняется…',sent:'Отклик отправлен',failed:'Отправка не началась',unknown:'Результат неизвестен — проверьте Telegram вручную. Повтор заблокирован.'};
function notice(id, text, success = false) { const box = $(id); box.textContent = errorText(text); box.hidden = !text; box.classList.toggle('success', success); }
function recipientLabel(r) { return t('recipient_label',{name:new String(r.name),username:r.username ? ` · @${r.username}` : '',id:r.id,bot:r.is_bot ? t('bot_suffix') : ''}); }
function selectOptions(element, items, placeholder, selected) {
  FormValidation.clear(element);
  element.replaceChildren();
  const blank = node('option','',placeholder); blank.value = ''; element.append(blank);
  items.forEach(item => { const option = node('option',item.userContent ? 'user-content' : '',item.label); option.value = String(item.id); element.append(option); });
  if (selected && items.some(item => String(item.id) === String(selected))) element.value = String(selected);
}
async function loadResources() {
  const [settings, recipients] = await Promise.all([api('/resumes'),api('/recipients')]);
  outreach.settings = settings; outreach.recipients = recipients;
}
function fillComposeChoices(recipientId, resumeId) {
  selectOptions($('recipient-select'),outreach.recipients.map(r => ({id:r.id,label:recipientLabel(r)})),t("Выберите получателя"),recipientId);
  selectOptions($('resume-select'),outreach.settings.resumes.map(r => ({id:r.id,label:t('pdf_option',{name:r.filename,size:Math.ceil(r.size/1024)})})),t("Выберите PDF резюме"),resumeId);
  updateRecipientNote(); updateResumePreview();
}
function updateRecipientNote() {
  const recipient = outreach.recipients.find(r => String(r.id) === $('recipient-select').value);
  $('recipient-note').textContent = recipient ? t('recipient_note',{recipient:recipientLabel(recipient),previous:recipient.sent_count ? t('previous_sent',{count:recipient.sent_count}) : ''}) : t("Выберите проверенного получателя. Отправка в канал или группу недоступна.");
}
function updateResumePreview() {
  const id = $('resume-select').value;
  $('resume-preview').hidden = !id;
  if (id) $('resume-preview').href = `/api/resumes/${encodeURIComponent(id)}/file`;
  else $('resume-preview').removeAttribute('href');
}
async function loadCompose(full, collectionId) {
  const version = ++outreach.version;
  FormValidation.clearForm($('application-form'));
  outreach.message = full; outreach.collectionId = collectionId; outreach.draft = null;
  $('application-form').hidden = true; $('application-review').hidden = true;
  notice('compose-alert',t("Загружаем резюме и получателей…"));
  await loadResources();
  if (version !== outreach.version) return;
  notice('compose-alert','');
  const application = full.outreach.application;
  const linked = full.outreach.linked_recipient_ids;
  fillComposeChoices(application?.recipient_id || (linked.length === 1 ? linked[0] : null),application?.resume_id || outreach.settings.default_resume);
  $('application-text').value = application?.text || outreach.settings.template;
  $('contact-input').value = '';
  $('contact-candidates').replaceChildren(...full.contact_candidates.map(contact => {
    const button = node('button','tag',contact); button.type = 'button';
    button.addEventListener('click',() => { $('contact-input').value = contact; $('contact-input').focus(); });
    return button;
  }));
  if (!full.contact_candidates.length) $('contact-candidates').append(node('span','hint',t("Контакт не найден. Укажите его вручную.")));
  $('application-form').hidden = false;
  if (application) showReview(application);
}
function invalidateDraft() {
  if (outreach.draft && ['sent','sending','unknown'].includes(outreach.draft.status)) return;
  outreach.draft = null; $('application-review').hidden = true; notice('compose-alert','');
}
function showReview(application) {
  outreach.draft = application;
  $('application-review').hidden = false;
  $('review-recipient').textContent = t('review_to',{recipient:recipientLabel(application.recipient)});
  $('review-resume').textContent = t('review_pdf',{name:application.resume.filename,size:Math.ceil(application.resume.size/1024),version:application.resume.id.slice(0,8)});
  $('review-text').textContent = application.text;
  $('review-warning').textContent = application.previous_sent_count ? t('repeat_warning',{count:application.previous_sent_count}) : t("Проверьте получателя, текст и вложение. Кнопка ниже отправит PDF с этой подписью.");
  $('delivery-status').textContent = t('delivery_status',{status:t(deliveryLabels[application.status]),receipt:application.telegram_message_id ? t('telegram_receipt',{id:application.telegram_message_id}) : '',error:application.error ? t('error_suffix',{error:errorText(application.error)}) : ''});
  $('send-application').hidden = application.status !== 'draft';
  $('send-application').disabled = application.status !== 'draft';
  $('application-form').hidden = ['sent','sending','unknown'].includes(application.status);
  $('manual-review').hidden = application.status !== 'unknown';
  $('verified-chat').checked = false; $('mark-delivered').disabled = true; $('allow-retry').disabled = true;
}
$('recipient-select').addEventListener('change',() => { updateRecipientNote(); invalidateDraft(); });
$('resume-select').addEventListener('change',() => { updateResumePreview(); invalidateDraft(); });
$('application-text').addEventListener('input',invalidateDraft);
$('resolve-contact').addEventListener('click',async () => {
  const message = outreach.message, collectionId = outreach.collectionId;
  notice('compose-alert',t("Проверяем контакт…")); $('resolve-contact').disabled = true;
  try {
    const recipient = await api('/recipients','POST',{contact:$('contact-input').value});
    await api(`/recipients/${recipient.id}/vacancies`,'POST',{collection_id:collectionId,chat_id:message.chat_id,message_id:message.id});
    await loadResources();
    if (message !== outreach.message) return;
    fillComposeChoices(recipient.id,$('resume-select').value);
    invalidateDraft(); notice('compose-alert',t('contact_added',{recipient:recipientLabel(recipient)}),true);
  } catch(e) { notice('compose-alert',e.message); }
  finally { $('resolve-contact').disabled = false; }
});
$('application-form').addEventListener('submit',async event => {
  event.preventDefault(); $('prepare-application').disabled = true; notice('compose-alert','');
  const message = outreach.message, collectionId = outreach.collectionId;
  try {
    const application = await api('/applications','POST',{
      collection_id:collectionId,chat_id:message.chat_id,message_id:message.id,
      recipient_id:Number($('recipient-select').value),resume_id:$('resume-select').value,text:$('application-text').value,
    });
    if (message === outreach.message) showReview(application);
  } catch(e) { notice('compose-alert',e.message); }
  finally { $('prepare-application').disabled = false; }
});
$('send-application').addEventListener('click',async () => {
  const draft = outreach.draft;
  if (!draft || draft.status !== 'draft') return;
  showReview({...draft,status:'sending'}); notice('compose-alert','');
  try {
    const result = await api(`/applications/${draft.id}/send`,'POST',{confirmation_token:draft.confirmation_token});
    if (outreach.draft?.id === draft.id) showReview(result);
    await refresh();
  } catch(e) {
    notice('compose-alert',t('send_error',{error:errorText(e)}));
    try { const result = await api(`/applications/${draft.id}`); if (outreach.draft?.id === draft.id) showReview(result); }
    catch { /* Keep local sending state and require reopening the card. */ }
  }
});
async function showResumes() {
  notice('resumes-alert',''); await loadResources(); renderResumes();
  if (!$('resumes-dialog').open) $('resumes-dialog').showModal();
}
function renderResumes() {
  $('resume-list').replaceChildren(...outreach.settings.resumes.map(resume => {
    const row = node('div','resource-row',t('resume_row',{name:resume.filename,size:Math.ceil(resume.size/1024),date:dateText(resume.created_at)}));
    const link = node('a','',t("Открыть PDF")); link.href = `/api/resumes/${resume.id}/file`; link.target = '_blank'; link.rel = 'noopener'; row.append(link); return row;
  }));
  if (!outreach.settings.resumes.length) $('resume-list').append(node('p','muted',t("Резюме ещё не загружены.")));
  selectOptions($('default-resume'),outreach.settings.resumes.map(r => ({id:r.id,label:r.filename})),t("Выберите резюме"),outreach.settings.default_resume);
  $('default-template').value = outreach.settings.template;
  FormValidation.clearForm($('settings-form'));
}
$('manage-resumes').addEventListener('click',() => showResumes().catch(alertError));
$('manage-resumes-inline').addEventListener('click',() => showResumes().catch(e => notice('compose-alert',e.message)));
$('close-resumes').addEventListener('click',() => $('resumes-dialog').close());
$('resumes-dialog').addEventListener('close',() => {
  if (outreach.message && outreach.settings) {
    fillComposeChoices($('recipient-select').value,$('resume-select').value || outreach.settings.default_resume);
  }
});
$('resume-upload-form').addEventListener('submit',async event => {
  event.preventDefault(); notice('resumes-alert',''); $('upload-resume').disabled = true;
  try {
    const file = $('resume-file').files[0];
    if (!file || file.size > 10*1024*1024 || !file.name.toLowerCase().endsWith('.pdf')) throw new Error(t("Выберите PDF размером не более 10 МБ."));
    const result = await requestJSON('/api/resumes',{method:'POST',headers:{'Content-Type':'application/pdf','X-Filename':encodeURIComponent(file.name)},body:file});
    await loadResources(); renderResumes(); $('resume-file').value = ''; $('selected-file').textContent = t('no_file');
    notice('resumes-alert',t('uploaded',{name:result.filename}),true);
  } catch(e) { notice('resumes-alert',e.message); }
  finally { $('upload-resume').disabled = false; }
});
$('settings-form').addEventListener('submit',async event => {
  event.preventDefault();
  try { outreach.settings = await api('/outreach/settings','PUT',{default_resume:$('default-resume').value || null,template:$('default-template').value}); notice('resumes-alert',t("Настройки сохранены."),true); }
  catch(e) { notice('resumes-alert',e.message); }
});
async function showRecipients() {
  await loadResources();
  const applications = await api('/applications');
  $('recipient-list').replaceChildren(...outreach.recipients.map(recipient => {
    const row = node('div','resource-row',recipientLabel(recipient));
    row.append(node('div','hint',t('recipient_counts',{vacancies:recipient.vacancy_count,sent:recipient.sent_count}))); return row;
  }));
  if (!outreach.recipients.length) $('recipient-list').append(node('p','muted',t("Получателей пока нет. Добавьте контакт здесь или в карточке вакансии.")));
  $('application-history').replaceChildren(...applications.map(application => {
    const row = node('div','resource-row');
    row.append(node('strong','',recipientLabel(application.recipient)),node('div','application-state',t(deliveryLabels[application.status])),node('div','hint',t('application_meta',{name:application.resume.filename,chat:application.chat_id,message:application.message_id,attempts:application.attempts.length})),node('pre','',application.text));
    if (application.error) row.append(node('div','source-error',errorText(application.error)));
    return row;
  }));
  if (!applications.length) $('application-history').append(node('p','muted',t("Откликов пока нет.")));
  if (!$('recipients-dialog').open) $('recipients-dialog').showModal();
}
$('manage-recipients').addEventListener('click',() => { notice('recipients-alert',''); showRecipients().catch(alertError); });
$('close-recipients').addEventListener('click',() => $('recipients-dialog').close());
$('recipient-add-form').addEventListener('submit',async event => {
  event.preventDefault(); $('add-recipient').disabled = true;
  try { await api('/recipients','POST',{contact:$('recipient-contact').value}); $('recipient-contact').value = ''; await showRecipients(); notice('recipients-alert',t("Получатель проверен и добавлен."),true); }
  catch(e) { notice('recipients-alert',e.message); }
  finally { $('add-recipient').disabled = false; }
});

$('verified-chat').addEventListener('change',() => {
  $('mark-delivered').disabled = !$('verified-chat').checked;
  $('allow-retry').disabled = !$('verified-chat').checked;
});
async function reviewDelivery(outcome) {
  const draft = outreach.draft;
  if (!draft || draft.status !== 'unknown' || !$('verified-chat').checked) return;
  $('mark-delivered').disabled = true; $('allow-retry').disabled = true;
  try {
    const result = await api(`/applications/${draft.id}/review`,'POST',{outcome,verified:true});
    if (outreach.draft?.id === draft.id) showReview(result);
    await refresh();
  } catch(e) { notice('compose-alert',e.message); }
}
$('mark-delivered').addEventListener('click',() => reviewDelivery('sent'));
$('allow-retry').addEventListener('click',() => reviewDelivery('not_sent'));

$('load-folders').addEventListener('click', async () => {
  try { const folders = await api('/folders'); selectOptions($('folder-select'),folders.map(f=>({id:f.id,label:f.name,userContent:true})),t("Выберите папку")); }
  catch(e) { alertError(e); }
});
$('folder-select').addEventListener('change', () => {
  $('load-chats').disabled = !$('folder-select').value;
  $('chat-list').replaceChildren(); $('chat-list').hidden = true; state.chats.clear();
});

FormValidation.install(document,t);
$('resume-file').addEventListener('change', () => { $('selected-file').removeAttribute('data-i18n'); $('selected-file').textContent = $('resume-file').files[0]?.name || t('no_file'); });

document.querySelector('.file-picker').addEventListener('keydown', event => {
  if(event.key==='Enter' || event.key===' ') { event.preventDefault(); $('resume-file').click(); }
});

$('date-order').value=state.order;
$('date-order').addEventListener('change',()=>{
  state.order=$('date-order').value; localStorage.setItem('date-order',state.order);
  state.offset=0; refresh().catch(alertError);
});

$('application-filter').addEventListener('change',()=>{
  state.applicationFilter=$('application-filter').value; state.offset=0;
  refresh().catch(alertError);
});
