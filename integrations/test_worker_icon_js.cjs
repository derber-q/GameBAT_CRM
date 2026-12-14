// Проверка трёх состояний индикатора реальным скриптом без сети и звука.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const template = fs.readFileSync('templates/base.html', 'utf8');
assert.match(template, /<svg class="worker-start-icon"[^>]+viewBox="0 0 24 24"/);
assert.match(template, /<span class="worker-error-icon" aria-hidden="true">!<\/span>/);
assert.ok(!template.includes('⏻'));
const source = fs.readFileSync('static/js/worker-monitoring.js', 'utf8');

async function check(mode, fails = false) {
  const icon = {
    hidden: true, dataset: {}, attributes: {},
    setAttribute(name, value) { this.attributes[name] = value; },
    querySelector() { throw new Error('Индикатор не должен переписывать SVG текстовым глифом'); },
  };
  const feedStatus = {textContent: ''};
  const root = {dataset: {statusUrl: '/fake-status'}, querySelector: () => feedStatus};
  const document = {
    querySelector: selector => selector === '[data-worker-monitor]' ? root
      : selector === '[data-worker-alert]' ? icon : null,
    querySelectorAll: () => [], addEventListener() {},
  };
  let audioCreated = 0;
  const context = {
    document, AbortController, setTimeout: () => 1, clearTimeout() {},
    Audio: class { constructor() { audioCreated++; } },
    window: {addEventListener() {}},
    fetch: async () => {
      if (fails) throw new Error('Synthetic status failure');
      return {ok: true, redirected: false, json: async () => ({
        alarm: mode === 'error', starting: mode === 'starting', reconnecting: mode === 'reconnecting',
        incidents: mode === 'error' ? [{id: 'worker-error'}] : [], services: [],
        server_time: new Date().toISOString(), controller_label: 'Тестовый контроллер',
        mode: 'managed', running_count: 0, stopped_count: 0, disabled_count: 0,
      })};
    },
  };
  vm.runInNewContext(source, context);
  await new Promise(resolve => setImmediate(resolve));
  const expected = fails || mode === 'reconnecting' ? 'starting' : mode;
  assert.equal(icon.dataset.state, expected);
  assert.equal(icon.hidden, expected === 'healthy');
  assert.equal(icon.attributes['aria-label'], icon.title);
  assert.ok(icon.title.length > 0);
  if (mode === 'reconnecting' && !fails) assert.match(icon.title, /Восстановление связи с Telegram/);
  assert.equal(audioCreated, 0);
}

(async () => {
  for (const mode of ['starting', 'reconnecting', 'error', 'healthy']) await check(mode);
  await check('error', true);
  console.log('Worker indicator: startup, reconnection, error, healthy and unavailable feed without audio: OK');
})().catch(error => { console.error(error); process.exitCode = 1; });
