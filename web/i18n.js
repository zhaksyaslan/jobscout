'use strict';
const catalogs = globalThis.JOBSCOUT_LOCALES;
let language = typeof localStorage !== 'undefined' && localStorage.getItem('language') === 'en' ? 'en' : 'ru';
// Records identify whole rendered UI messages. No substring replacement is used.
const renderedMessages = new Map();
function formatMessage(key, params = {}, depth = 0) {
  const template = catalogs[language][key] ?? key;
  return template.replace(/\{(\w+)\}/g, (_, name) => {
    let value = params[name] ?? '';
    const record = typeof value === 'string' ? renderedMessages.get(value) : null;
    const nested = ['status','receipt','error','previous','recipient','from','to','date','keywords'];
    if (record && depth < 8 && (nested.includes(name) || (name === 'name' && record.key === 'source_name'))) {
      value = record.kind === 'date' ? localizedDate(record.value) : formatMessage(record.key,record.params,depth+1);
    }
    return String(value);
  });
}
function t(key, params = {}) {
  if (!Object.hasOwn(catalogs.ru,key)) return key;
  const value = formatMessage(key,params);
  renderedMessages.set(value,{key,params});
  return value;
}
function localizedDate(value) {
  const text = new Date(value).toLocaleString(language === 'en' ? 'en-GB' : 'ru-RU',{dateStyle:'medium',timeStyle:'short'});
  renderedMessages.set(text,{kind:'date',value});
  return text;
}
function errorText(error) {
  const message = typeof error === 'string' ? error : error?.message || '';
  if (!message) return '';
  if (Object.hasOwn(catalogs.ru,message)) return t(message);
  const known = renderedMessages.get(message);
  if (known) return known.kind === 'date' ? localizedDate(known.value) : t(known.key,known.params);
  // Exceptions already stored by previous versions retain their useful category.
  const stripped = message.replace(/^[A-Za-z][A-Za-z0-9_]*(?:Error|Exception):\s*/, '');
  if (Object.hasOwn(catalogs.ru,stripped)) return t(stripped);
  const dates = message.match(/(date_from|date_to) must (?:be an ISO 8601 datetime with timezone|include a timezone)/);
  if (dates) return t('error_dates',{field:dates[1]});
  if (/validation errors? for|Input should|Field required|extra_forbidden|JSON decode/i.test(message)) return t('validation_error');
  const flood = message.match(/(?:wait of|retry (?:after|in))\s+(\d+)\s*(?:seconds|s\b)/i);
  if (flood) return t('error_flood',{seconds:flood[1]});
  if (/Timeout|timed out/i.test(message)) return t('error_timeout');
  if (/Failed to fetch|Load failed|NetworkError|OSError|ConnectionError|connection lost|offline|ENOTFOUND|ECONN/i.test(message)) return t('error_network');
  const telegram = message.match(/\b([A-Za-z]+(?:Error|Exception))\b/);
  if (telegram) return t('error_telegram',{type:telegram[1]});
  return t('unexpected_error');
}
async function requestJSON(url, options = {}) {
  const headers = {...options.headers,'Accept-Language':language};
  let response;
  try { response = await fetch(url,{...options,headers}); }
  catch { throw new Error(t('network_error')); }
  let data;
  try { data = await response.json(); }
  catch { throw new Error(t('http_error',{status:response.status})); }
  if (!response.ok) throw new Error(data.error ? errorText(data.error) : t('http_error',{status:response.status}));
  return data;
}
function translatePage() {
  document.documentElement.lang = language;
  document.title = t('Поиск вакансий');
  document.querySelectorAll('[data-i18n]').forEach(element => {
    const text = t(element.dataset.i18n);
    if (element.textContent !== text) element.textContent = text;
  });
  for (const attribute of ['placeholder','aria-label']) {
    document.querySelectorAll(`[data-i18n-${attribute}]`).forEach(element => {
      const value=t(element.getAttribute(`data-i18n-${attribute}`));
      if (element.getAttribute(attribute)!==value) element.setAttribute(attribute,value);
    });
  }
  const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
  const nodes=[]; while(walker.nextNode()) nodes.push(walker.currentNode);
  for(const text of nodes) {
    const parent=text.parentElement;
    // User-authored content is never translated, even if it resembles a UI label.
    if(!parent || parent.closest('script,style,textarea,pre,.card h3,.card-preview,.tags,.user-content')) continue;
    const record=renderedMessages.get(text.nodeValue);
    if(!record) continue;
    const value=record.kind==='date' ? localizedDate(record.value) : t(record.key,record.params);
    if(text.nodeValue!==value) text.nodeValue=value;
  }
  const button=document.getElementById('language');
  const label=language==='ru'?'EN':'RU';
  if(button && button.textContent!==label) button.textContent=label;
  document.querySelectorAll('#language').forEach(button=>button.setAttribute('aria-label',t('switch_language')));
}
function setLanguage(next) {
  language=next==='en'?'en':'ru';
  if(typeof localStorage!=='undefined') localStorage.setItem('language',language);
  if(typeof document!=='undefined') {
    translatePage();
    document.querySelectorAll('input,textarea,select').forEach(field=>field.setCustomValidity(''));
  }
}
if(typeof document!=='undefined') {
  const observer=new MutationObserver(()=>{
    observer.disconnect(); translatePage();
    observer.observe(document.body,{childList:true,subtree:true,characterData:true});
  });
  document.querySelectorAll('#language').forEach(button=>button.addEventListener('click',()=>setLanguage(language==='ru'?'en':'ru')));
  translatePage(); observer.observe(document.body,{childList:true,subtree:true,characterData:true});
}
if(typeof module!=='undefined') module.exports={t,errorText,localizedDate,setLanguage,catalogs};
