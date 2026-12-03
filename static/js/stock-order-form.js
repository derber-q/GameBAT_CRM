/* ReSOURCE: Ручная закупка на склад и подсказка ранее заказанного складского количества, без подмешивания клиентских назначений. */
(() => {
  "use strict";
  const form = document.querySelector("[data-stock-order-form]");
  if (!form) return;
  const rows = [...form.querySelectorAll("[data-stock-order-row]")];
  const money = (kopecks) => `${(kopecks / 100n).toLocaleString("ru-RU")},${(kopecks % 100n).toString().padStart(2, "0")}`;
  const maxMoney = 99999999999999999999n;
  const millionths = value => {
    const text = String(value ?? "").trim().replace(",", ".");
    if (text.length > 32 || !/^\d+(?:\.\d{1,6})?$/.test(text)) return null;
    const [whole, fraction = ""] = text.split(".");
    const amount = BigInt(whole) * 1000000n + BigInt(fraction.padEnd(6, "0"));
    return amount > 0n && amount <= maxMoney ? amount : null;
  };
  // Тот же ROUND_HALF_UP, что в supplier_base_price: промежуточные USDT не округляются.
  const manualCost = (value, row) => {
    const price = millionths(value), ua = millionths(row.dataset.usdtAed);
    const ur = millionths(row.dataset.usdtRub), rate = millionths(row.dataset.aedRub);
    if (price === null) return null;
    const paired = ua !== null && ur !== null;
    if (!paired && rate === null) return null;
    const denominator = paired ? ua * 1000000n : 1000000000000n;
    const base = (price * (paired ? ur : rate) * 100n + denominator / 2n) / denominator;
    const result = base + BigInt(row.dataset.deliveryKopecks);
    return result <= maxMoney ? result : null;
  };
  for (const row of rows) {
    const select = row.querySelector("[data-stock-supplier]");
    if (!select) continue;
    const toggle = row.querySelector("[data-stock-manual-toggle]");
    const price = row.querySelector("[data-stock-manual-price]");
    if (!price.value) price.value = select.selectedOptions[0]?.dataset.priceAed ?? "";
    const choices = new Map();
    let selected = select.value;
    select.addEventListener("change", () => {
      choices.set(selected, {enabled: toggle.checked, value: price.value});
      selected = select.value;
      const option = select.selectedOptions[0];
      const saved = choices.get(selected);
      toggle.checked = saved ? saved.enabled : !option.dataset.priceAed;
      price.value = saved ? saved.value : option.dataset.priceAed;
      updateTotals();
    });
    toggle.addEventListener("change", () => updateTotals());
  }
  const updateTotals = () => {
    let total = 0n;
    let units = 0n;
    for (const row of rows) {
      const input = row.querySelector("[data-stock-order-quantity]");
      const valid = /^\d+$/.test(input.value) && input.checkValidity();
      const quantity = valid ? BigInt(input.value) : 0n;
      const select = row.querySelector("[data-stock-supplier]");
      let unit = BigInt(input.dataset.unitKopecks);
      if (select) {
        const toggle = row.querySelector("[data-stock-manual-toggle]");
        const price = row.querySelector("[data-stock-manual-price]");
        row.querySelector("[data-manual-price-field]").hidden = !toggle.checked;
        price.required = toggle.checked && quantity > 0n;
        unit = toggle.checked ? manualCost(price.value, row) :
          (select.selectedOptions[0]?.dataset.unitKopecks ? BigInt(select.selectedOptions[0].dataset.unitKopecks) : null);
        price.setCustomValidity(toggle.checked && unit === null && quantity > 0n ? "Укажите положительную цену AED, до 6 знаков после запятой." : "");
        row.querySelector("[data-stock-unit-cost]").textContent = unit === null ? "—" : money(unit);
        for (const offer of row.querySelectorAll("[data-supplier-offer]")) {
          const active = offer.dataset.supplierId === select.value;
          offer.classList.toggle("is-selected", active);
          offer.setAttribute("aria-current", String(active));
        }
      }
      const lineTotal = unit === null ? 0n : quantity * unit;
      row.querySelector("[data-stock-order-line-total]").textContent =
        (!valid && input.value || unit === null && quantity > 0n) ? "—" : money(lineTotal);
      total += lineTotal;
      units += quantity;
    }
    form.querySelector("[data-stock-order-total]").textContent = money(total);
    form.querySelector("[data-stock-order-units]").textContent = units.toLocaleString("ru-RU");
  };
  form.addEventListener("input", (event) => {
    if (event.target.matches("[data-stock-order-quantity], [data-stock-manual-price]")) updateTotals();
  });
  form.addEventListener("submit", () => {
    const packed = {};
    for (const row of rows) {
      const quantity = row.querySelector("[data-stock-order-quantity]");
      if (/^\d+$/.test(quantity.value) && BigInt(quantity.value) > 0n) {
        for (const field of row.querySelectorAll("input, select")) {
          if (!field.disabled && (field.type !== "checkbox" || field.checked)) packed[field.name] = field.value;
        }
      }
    }
    const payload = document.createElement("input");
    payload.type = "hidden"; payload.name = "stock_rows"; payload.value = JSON.stringify(packed);
    form.appendChild(payload);
    for (const row of rows) for (const field of row.querySelectorAll("input, select")) field.disabled = true;
  });
  form.querySelector("[data-stock-order-search]").addEventListener("input", (event) => {
    const query = event.target.value.trim().toLocaleLowerCase("ru-RU");
    let found = false;
    for (const group of form.querySelectorAll("[data-stock-order-group]")) {
      let groupFound = false;
      for (const row of group.querySelectorAll("[data-stock-order-row]")) {
        row.hidden = !row.dataset.search.toLocaleLowerCase("ru-RU").includes(query);
        groupFound ||= !row.hidden;
      }
      group.hidden = !groupFound;
      found ||= groupFound;
    }
    form.querySelector("[data-stock-order-no-results]").hidden = found;
  });
  updateTotals();
})();
