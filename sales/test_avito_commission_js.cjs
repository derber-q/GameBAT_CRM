const assert = require('node:assert/strict');
const cases = require('./avito_commission_cases.json');
const { environment } = require('../core/test_barcode_focus_js.cjs');

for (const testCase of cases) {
  const rows = testCase.lines.map((price, index) => ({
    product_type: 'cd', product_id: index + 1, label: `Товар ${index + 1}`,
    quantity: 1, unit_price: price, unit_discount: '0.00', warehouse_stock: 1,
  }));
  const env = environment('sale', rows, true);
  env.saleType.value = 'avito';
  env.saleType.dispatchEvent({ type: 'change' });
  if (testCase.extra) {
    env.payment.value = 'bank_account';
    env.payment.dispatchEvent({ type: 'change' });
    const cents = value => BigInt(value.replace('.', ''));
    const received = testCase.lines.reduce((sum, value) => sum + cents(value), cents(testCase.extra));
    env.received.value = `${received / 100n}.${String(received % 100n).padStart(2, '0')}`;
    env.received.dispatchEvent({ type: 'input' });
  }
  const expected = testCase.net.replace('.', ',') + '₽';
  assert.equal(env.netTotal.textContent.replace(/[\s\u00a0\u202f]/g, ''), expected,
    `Выплата для ${testCase.lines.join(' + ')}`);
}
console.log('Avito: суммы после комиссии совпадают с контрольными примерами.');
