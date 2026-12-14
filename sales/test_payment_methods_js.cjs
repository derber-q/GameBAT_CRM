const assert = require('node:assert/strict');
const { environment } = require('../core/test_barcode_focus_js.cjs');

const env = environment('sale', [{ product_type: 'cd', product_id: 1, label: 'Игра', quantity: 1,
  unit_price: '10000.00', warehouse_stock: 100 }], true);
const change = (field, value) => { field.value = value; field.dispatchEvent({type: 'change'}); };
assert.equal(env.receivedContainer.hidden, false);
assert.match(env.paymentHint.textContent, /сразу завершена/);
for (const channel of ['avito']) {
  change(env.saleType, channel);
  assert.equal(env.payment.value, 'bank_transfer_postpay');
  assert.equal(env.receivedContainer.hidden, true);
  assert.equal(env.received.disabled, true);
  assert.match(env.paymentHint.textContent, /после доставки и оплаты/);
  change(env.payment, 'bank_account');
  assert.equal(env.receivedContainer.hidden, false);
  assert.equal(env.received.disabled, false);
  assert.match(env.paymentHint.textContent, /сразу завершена/);
}
change(env.saleType, 'retail');
assert.equal(env.payment.value, 'bank_account');
for (const method of ['cash_postpay', 'bank_transfer_postpay']) {
  change(env.payment, method);
  assert.equal(env.received.disabled, true);
}
change(env.payment, 'bank_account');
env.received.value = '9999.99';
assert.throws(() => env.form.dispatchEvent({type: 'submit', preventDefault() {}}), /не может быть меньше/);
env.received.value = '10500.01';
env.form.dispatchEvent({type: 'submit', preventDefault() {throw new Error('Лишний запрет');}});
change(env.payment, 'partner_debt');
assert.equal(env.received.disabled, true);
assert.equal(env.receivedContainer.hidden, true);
assert.match(env.paymentHint.textContent, /увеличит долг партнёра/);
const deferred = environment('sale', [{product_type: 'cd', product_id: 1, label: 'Игра', quantity: 1,
  unit_price: '10000.00', warehouse_stock: 100}], true);
deferred.form.dataset.tripPrepaymentDeferred = 'true';
change(deferred.payment, 'prepayment_account');
assert.match(deferred.paymentHint.textContent, /при общей финализации рейса/);
assert.match(deferred.paymentHint.textContent, /останется неоплаченной/);
const qr = environment('sale', [{product_type: 'cd', product_id: 1, label: 'Игра', quantity: 1,
  unit_price: '10000.00', warehouse_stock: 100}], true, null,
  {rates: {qr_sbp: 8332000, qr_pay: 10335400, qr_card: 10939388}, scale: 100000000});
for (const [method, fee, total] of [['qr_sbp', '833,20', '10833,20'],
  ['qr_pay', '1033,54', '11033,54'], ['qr_card', '1093,94', '11093,94']]) {
  change(qr.payment, method);
  assert.equal(qr.qrFee.hidden, false);
  assert.equal(qr.qrFee.textContent.replace(/\s/g, ''), fee + '₽');
  assert.equal(qr.total.textContent.replace(/\s/g, ''), total + '₽');
  assert.equal(qr.received.disabled, true);
}
change(qr.saleType, 'wholesale');
assert.equal(qr.payment.value, 'cash');
assert.equal(qr.qrFee.hidden, true);
assert(qr.payment.children.every(option => option.hidden && option.disabled));
change(qr.saleType, 'retail');
assert(qr.payment.children.every(option => !option.hidden && !option.disabled));
console.log('Способы оплаты: маркетплейсы, ручной выбор, постоплата и суммы банковского перевода — OK.');
