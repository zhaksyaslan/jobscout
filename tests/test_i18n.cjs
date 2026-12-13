const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
require('../web/locales.js');
const {t,errorText,localizedDate,setLanguage,catalogs} = require('../web/i18n.js');
const source = JSON.parse(fs.readFileSync(path.join(__dirname,'../web/locales.json'),'utf8'));
assert.deepEqual(catalogs,source,'runtime catalogs match their JSON source');
assert.deepEqual(Object.keys(catalogs.ru).sort(),Object.keys(catalogs.en).sort());
for(const key of Object.keys(catalogs.ru)) {
  assert.ok(!/[А-Яа-яЁё]/.test(catalogs.en[key]),`English catalog contains Russian: ${key}`);
  const placeholders = value => [...value.matchAll(/\{(\w+)\}/g)].map(m=>m[1]).sort();
  assert.deepEqual(placeholders(catalogs.ru[key]),placeholders(catalogs.en[key]),`placeholder parity: ${key}`);
}
for(const file of ['app.js','index.html']) {
  const text=fs.readFileSync(path.join(__dirname,'../web',file),'utf8');
  const keys = file.endsWith('.js') ? [...text.matchAll(/\bt\(['"]([^'"\n]+)['"]/g)].map(m=>m[1])
    : [...text.matchAll(/data-i18n(?:-placeholder|-aria-label)?="([^"]+)"/g)].map(m=>m[1]);
  for(const key of keys) assert.ok(Object.hasOwn(catalogs.en,key),`${file}: missing ${key}`);
}
setLanguage('ru');
assert.equal(t('progress',{scanned:10,done:1,total:2,matches:3}),'Просмотрено 10 · Источники 1/2 · Совпадений 3');
const status=t('Черновик готов');
const date=localizedDate('2026-12-01T12:00:00Z');
const params={name:'Имя рекрутера',status,scanned:10,matches:3};
setLanguage('en');
assert.equal(t('source_progress',params),'Имя рекрутера · Draft ready · 10 scanned · 3 found');
assert.equal(t('recipient_label',{name:'Ошибка',username:' · @recruiter',id:42,bot:''}),'Ошибка · @recruiter · ID 42');
assert.equal(errorText('Unknown resume'),'Resume not found.');
assert.equal(errorText('RuntimeError: Telegram session is busy in another process; retry later'),'The Telegram session is busy in another process. Try again later.');
assert.equal(errorText('ValueError: date_from must include a timezone'),'date_from must be an ISO 8601 date with a timezone.');
assert.equal(errorText('1 validation error for SearchInput\nchat_ids\nField required'),'Check the request fields and try again.');
assert.equal(errorText('A wait of 25 seconds is required'),'Telegram requested a pause. Try again after 25 seconds.');
assert.equal(errorText('OSError: offline'),'Network connection failed. Check your connection and try again.');
assert.equal(errorText(new Error('arbitrary unrecognized server failure')),'The operation failed. Check the server log.');
setLanguage('ru');
assert.equal(errorText('Unknown resume'),'Резюме не найдено.');
assert.equal(errorText('ConnectionError: connection lost'),'Ошибка сети. Проверьте соединение и повторите попытку.');
assert.equal(t('recipient_label',{name:'English Name',username:'',id:42,bot:''}),'English Name · ID 42');
console.log(`Localization checks passed (${Object.keys(catalogs.en).length} keys in each language).`);
