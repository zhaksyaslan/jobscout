const assert=require('node:assert/strict');
const validation=require('../web/validation.js');
function field(nativeMissing=false) {
  return {
    nativeMissing, custom:'',
    setCustomValidity(text){ this.custom=text; },
    get validity(){ return {valid: !this.nativeMissing && !this.custom,valueMissing:this.nativeMissing}; }
  };
}
const translate=key=>({field_required:'Выберите значение.',field_invalid:'Некорректное значение.'}[key]);
const resume=field(true);
validation.message(resume,translate);
assert.equal(resume.custom,'Выберите значение.');
// Selecting a PDF changes native constraints, but a stale customError persists
// until cleared. The old input-only handler missed change/programmatic updates.
resume.nativeMissing=false;
assert.equal(resume.validity.valid,false);
const listeners={};
validation.install({addEventListener(name,handler){listeners[name]=handler;}},translate);
listeners.change({target:resume});
assert.equal(resume.validity.valid,true);
validation.message(resume,translate);
assert.equal(resume.custom,'');
resume.custom='old';
validation.clearForm({querySelectorAll:()=>[resume]});
assert.equal(resume.validity.valid,true);
// Repeated submission must not replace a stale message with another customError.
resume.custom='old';
validation.message(resume,translate);
assert.equal(resume.custom,'');
const text=field(true);
validation.message(text,translate);
assert.notEqual(text.custom,'');
text.nativeMissing=false;
listeners.input({target:text});
assert.equal(text.validity.valid,true);
listeners.change({target:{}}); // Non-input change targets must be harmless.
console.log('Form validation regression checks passed.');
