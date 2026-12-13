'use strict';
(function(root) {
  function clear(field) {
    if (typeof field?.setCustomValidity === 'function') field.setCustomValidity('');
  }
  function clearForm(form) {
    form?.querySelectorAll('input,textarea,select').forEach(clear);
  }
  function message(field, translate) {
    if (typeof field?.setCustomValidity !== 'function') return;
    // customError itself makes validity.valid false. Clear our old message
    // before examining the browser's current native constraints.
    clear(field);
    if (field.validity.valid) return;
    field.setCustomValidity(translate(field.validity.valueMissing ? 'field_required' : 'field_invalid'));
  }
  function install(document, translate) {
    document.addEventListener('invalid',event=>message(event.target,translate),true);
    document.addEventListener('input',event=>clear(event.target));
    document.addEventListener('change',event=>clear(event.target));
  }
  root.FormValidation = {clear,clearForm,message,install};
  if(typeof module!=='undefined') module.exports=root.FormValidation;
})(globalThis);
