/* Черновики форм во вкладке. Склад, деньги и документы создаёт только сервер. */
(() => {
  'use strict';
  const user = document.body.dataset.documentDraftUser;
  if (!user) return;
  const prefix = `gamebat:document-draft:${user}:`;
  const completedKey = `${prefix}completed`;
  const read = key => { try { return JSON.parse(sessionStorage.getItem(key)); } catch (_) { return null; } };
  const write = (key, value) => { try { sessionStorage.setItem(key, JSON.stringify(value)); } catch (_) {} };
  const remove = key => { try { sessionStorage.removeItem(key); } catch (_) {} };
  const completed = () => read(completedKey) || [];
  const node = document.getElementById('document-draft-completed');
  let confirmations = [];
  try { confirmations = JSON.parse(node?.textContent || '[]'); } catch (_) {}
  if (Array.isArray(confirmations)) {
    const tokens = new Set(completed());
    confirmations.forEach(entry => {
      if (!['sale', 'supply'].includes(entry.kind) || typeof entry.token !== 'string') return;
      tokens.add(entry.token);
      const key = prefix + entry.kind;
      if (read(key)?.token === entry.token) remove(key);
    });
    write(completedKey, [...tokens].slice(-100));
  }

  const controls = root => [...root.querySelectorAll('input, select, textarea')].filter(input =>
    !['file', 'password', 'submit', 'button'].includes(input.type) &&
    !['csrfmiddlewaretoken', 'operation_confirmation', 'settlement_confirmation'].includes(input.name));
  const snapshot = root => controls(root).map(input => ({name: input.name || '', type: input.type,
    value: input.value, checked: Boolean(input.checked)}));
  function restore(root, values) {
    const inputs = controls(root);
    (values || []).forEach((saved, index) => {
      const input = inputs[index];
      if (!input || input.disabled || input.name !== saved.name || input.type !== saved.type) return;
      input.value = saved.value;
      if (['checkbox', 'radio'].includes(input.type)) input.checked = saved.checked;
    });
  }

  window.GameBAT = window.GameBAT || {};
  window.GameBAT.documentDrafts = {
    snapshot, restore,
    begin(form) {
      const kind = form.dataset.documentDraft;
      if (!['sale', 'supply'].includes(kind)) return null;
      const key = prefix + kind;
      const source = form.dataset.draftSource || 'manual';
      const tokenInput = form.querySelector('[name="creation_key"], [name="document_draft_id"]');
      const stored = read(key);
      if (stored && (stored.source !== source || completed().includes(stored.token))) remove(key);
      const saved = stored?.schema === 1 && stored.source === source &&
        !completed().includes(stored.token) && form.dataset.draftPosted !== 'POST' ? stored : null;
      // Заголовок восстанавливается до инициализации товарных строк и обработчиков выбора.
      const header = () => controls(form).filter(input => !input.closest('tbody'));
      if (saved) {
        const inputs = header();
        saved.header?.forEach((value, index) => {
          const input = inputs[index];
          if (!input || input.disabled || input.name !== value.name || input.type !== value.type) return;
          input.value = value.value;
          if (['checkbox', 'radio'].includes(input.type)) input.checked = value.checked;
        });
      }
      const token = tokenInput?.value;
      const controller = {saved, token, activate(serialize) {
        let timer;
        const save = () => {
          if (!token || completed().includes(token)) return;
          const active = document.activeElement;
          const inputs = controls(form);
          const state = {schema: 1, source, token, ...serialize(),
            header: header().map(input => ({name: input.name || '', type: input.type,
              value: input.value, checked: Boolean(input.checked)})),
            scroll: {x: window.scrollX, y: window.scrollY}, focus: inputs.indexOf(active)};
          write(key, state);
        };
        const schedule = () => { clearTimeout(timer); timer = setTimeout(save, 120); };
        form.addEventListener('input', schedule);
        form.addEventListener('change', schedule);
        form.addEventListener('click', schedule);
        form.addEventListener('submit', save);
        new MutationObserver(schedule).observe(form, {childList: true, subtree: true});
        window.addEventListener('pagehide', save);
        document.addEventListener('visibilitychange', () => { if (document.hidden) save(); });
        window.addEventListener('pageshow', event => {
          if (event.persisted && (completed().includes(token) || read(key)?.token !== token)) location.reload();
        });
        if (saved) requestAnimationFrame(() => {
          controls(form)[saved.focus]?.focus({preventScroll: true});
          window.scrollTo(saved.scroll?.x || 0, saved.scroll?.y || 0);
        });
        save();
      }};
      return controller;
    },
  };
})();
