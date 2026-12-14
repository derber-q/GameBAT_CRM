(() => {
  'use strict';
  const data = document.getElementById('sale-partner-credit-data');
  const summary = document.querySelector('[data-sale-partner-credit]');
  if (!data || !summary) return;

  const form = summary.closest('form');
  const type = form.elements.sale_type;
  const customer = form.elements.customer;
  const debt = summary.querySelector('[data-partner-debt]');
  const prepayment = summary.querySelector('[data-partner-prepayment]');
  const balances = JSON.parse(data.textContent);

  function showBalance() {
    const balance = type.value === 'wholesale' && Object.hasOwn(balances, customer.value)
      ? balances[customer.value] : null;
    summary.hidden = !balance;
    if (!balance) return;
    debt.textContent = `${balance.debt_label} · ${balance.debt_amount} ₽`;
    debt.classList.toggle('badge-danger', balance.partner_owes);
    debt.classList.toggle('badge-success', balance.we_owe);
    prepayment.textContent = `Баланс предоплаты · ${balance.prepayment} ₽`;
    prepayment.classList.toggle('badge-success', balance.has_prepayment);
  }

  type.addEventListener('change', showBalance);
  customer.addEventListener('change', showBalance);
  window.addEventListener('pageshow', showBalance);
  showBalance();
})();
