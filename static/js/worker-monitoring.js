/* Визуальный статус. GET не запускает обработчики. */
(() => {
  'use strict';
  const root = document.querySelector('[data-worker-monitor]');
  if (!root) return;
  const icon = document.querySelector('[data-worker-alert]');
  const feedStatus = root.querySelector('[data-worker-feed-status]');
  let stopped = false;
  let timer, flight, controller;
  const text = (selector, value) => { const node = document.querySelector(selector); if (node) node.textContent = value; };
  const date = (value, fallback = 'Нет данных') => value && Number.isFinite(Date.parse(value))
    ? new Date(value).toLocaleString('ru-RU', {timeZone: 'Europe/Moscow'}) : fallback;
  function setIcon(mode, label) {
    if (!icon) return;
    icon.hidden = mode === 'healthy';
    icon.dataset.state = mode;
    icon.title = label;
    icon.setAttribute('aria-label', label);
  }
  function unavailable() {
    setIcon('starting', 'Подключение к CRM: ожидаются актуальные данные об обработчиках');
    feedStatus.textContent = 'Нет актуальных данных об обработчиках. Проверьте сеть и вход в CRM.';
    text('[data-worker-summary]', feedStatus.textContent);
    for (const button of document.querySelectorAll('[data-worker-command] button')) button.disabled = true;
  }
  function render(data) {
    setIcon(data.alarm ? 'error' : data.starting || data.reconnecting ? 'starting' : 'healthy',
      data.alarm ? (data.controller_alarm ? 'Контроллер недоступен' : 'Проблема обработчиков')
        : data.reconnecting ? 'Восстановление связи с Telegram — автоматическое переподключение'
          : data.starting ? 'Обработчики запускаются — ожидается подтверждение работы' : 'Обработчики работают');
    feedStatus.textContent = '';
    text('[data-worker-summary]', data.controller_label + (data.alarm ? ' · Требуется внимание' : data.reconnecting ? ' · Связь с Telegram восстанавливается автоматически' : data.starting ? ' · Обработчики запускаются' : data.mode === 'managed' ? ' · Все необходимые обработчики работают' : ''));
    text('[data-worker-counts]', `Работают: ${data.running_count} · Запускаются: ${data.starting_count || 0} · Восстанавливают связь: ${data.reconnecting_count || 0} · Требуют внимания: ${data.stopped_count} · Отключены или не настроены: ${data.disabled_count}`);
    text('[data-worker-observed]', date(data.observed_at));
    for (const agent of data.print_agents || []) {
      const node = document.querySelector(`[data-print-agent="${agent.id}"]`);
      if (!node) continue;
      for (const field of node.querySelectorAll('[data-agent-field]')) {
        const key = field.dataset.agentField;
        let value = agent[key];
        if (key === 'connected') value = value ? 'Подключён' : 'Нет связи';
        if (key === 'printer_available') value = value == null ? 'Нет данных' : value ? 'Да' : 'Нет';
        if (key === 'last_seen_at') value = date(value);
        field.textContent = value ?? '';
      }
    }
    for (const row of data.services) {
      const node = document.querySelector(`[data-worker-row="${row.code}"]`);
      if (!node) continue;
      node.dataset.alarm = String(row.alarm);
      for (const field of node.querySelectorAll('[data-field]')) {
        const key = field.dataset.field;
        let value = row[key];
        if (key.endsWith('_at')) value = date(value, key === 'next_at' ? (row.code === 'print' ? 'По поступлению' : 'Не запланировано') : 'Нет данных');
        if (key === 'next_at' && row.overdue) value = `Просрочено с ${value}`;
        if (key === 'failures') value = row.continuous_recovery ? `${value} · повторы без ограничения` : `${value} / 3`;
        if (key === 'paused') value = value ? 'Приостановлено' : 'Разрешено для необходимых обработчиков';
        field.textContent = value ?? '';
      }
      const button = node.querySelector('[data-worker-command] button');
      if (button) button.disabled = !row.can_start || data.commands?.some(command => command.service === row.code && ['queued', 'running'].includes(command.state));
    }
    const restore = document.querySelector('.worker-summary [data-worker-command] button');
    if (restore) restore.disabled = !data.services.some(row => row.can_start);
    if (data.commands?.length) {
      const names = Object.fromEntries(data.services.map(row => [row.code, row.name]));
      const seen = new Set();
      text('[data-worker-command-result]', data.commands.filter(command => {
        if (seen.has(command.service)) return false; seen.add(command.service); return true;
      }).map(command => `${names[command.service]}: ${command.label}${command.result ? ` — ${command.result}` : ''}`).join(' · '));
    }
    const history = document.querySelector('[data-worker-history]');
    if (history && data.history) {
      history.replaceChildren();
      for (const item of data.history) {
        const tr = document.createElement('tr');
        for (const value of [date(item.created_at), item.service, item.kind, item.result, item.actor]) {
          const td = document.createElement('td'); td.textContent = value; tr.append(td);
        }
        history.append(tr);
      }
    }
  }
  async function poll() {
    if (flight || stopped) return flight;
    clearTimeout(timer);
    controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 10000);
    flight = (async () => {
      try {
        const response = await fetch(root.dataset.statusUrl, {credentials: 'same-origin', cache: 'no-store', signal: controller.signal});
        if (!response.ok || response.redirected) throw new Error('Status unavailable');
        const data = await response.json();
        if (!Array.isArray(data.services) || !Number.isFinite(Date.parse(data.server_time))) throw new Error('Invalid status');
        if (!stopped) render(data);
      } catch (_) { if (!stopped) unavailable(); }
      finally { clearTimeout(timeout); flight = null; if (!stopped) timer = setTimeout(poll, 15000); }
    })();
    return flight;
  }
  document.querySelector('[data-worker-refresh]')?.addEventListener('click', poll);
  for (const form of document.querySelectorAll('[data-worker-command]')) form.addEventListener('submit', async event => {
    event.preventDefault();
    const button = form.querySelector('button');
    if (button.disabled) return;
    button.disabled = true;
    form.dataset.requestId ||= crypto.randomUUID?.() || 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, c => {
      const r = Math.floor(Math.random() * 16); return (c === 'x' ? r : (r & 3) | 8).toString(16);
    });
    const body = new FormData(form); body.set('request_id', form.dataset.requestId);
    try {
      const response = await fetch(form.action, {method: 'POST', credentials: 'same-origin', body});
      if (!response.ok || response.redirected) throw new Error('Command failed');
      const data = await response.json(); text('[data-worker-command-result]', data.message);
      delete form.dataset.requestId;
    } catch (_) { text('[data-worker-command-result]', 'Не удалось подтвердить приём команды. Повторите запрос; он защищён от дублирования.'); }
    finally { await poll(); }
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
  window.addEventListener('pagehide', () => { stopped = true; clearTimeout(timer); controller?.abort(); });
  window.addEventListener('pageshow', () => { if (stopped) { stopped = false; poll(); } });
  poll();
})();
