/* ReSOURCE: Форма прихода: состав, вес, CUSA/PPSA, штрихкоды и цены. Проведение подтверждается серверным сервисом. */
(() => {
  "use strict";
  const form = document.getElementById("supply-form");
  if (!form) return;
  const draft = window.GameBAT.documentDrafts?.begin(form);
  const fixedComposition = form.dataset.fixedComposition === 'true';
  const tripEditable = form.dataset.tripEditable === 'true';
  const suppliers = JSON.parse(document.getElementById("supplier-data").textContent);
  const initialLines = draft?.saved ? draft.saved.rows : JSON.parse(document.getElementById("initial-supply-lines").textContent);
  const initialExpenses = draft?.saved ? draft.saved.expenses : JSON.parse(document.getElementById("initial-expense-lines").textContent);
  const lines = document.getElementById("supply-lines");
  const expenses = document.getElementById("expense-lines");
  const warehouse = document.getElementById("id_warehouse");
  const csrfToken = form.querySelector('input[name="csrfmiddlewaretoken"]').value;
  let pendingBarcodeSaves = 0;
  const barcodeFeedback = form.querySelector("[data-supply-barcode-feedback]");
  let inventoryRequest = 0;

  function showSupplyInventory(row, result) {
    const output = row.querySelector("[data-supply-stock-reference]");
    if (!output) return;
    if (!warehouse?.value) { output.textContent = "Выберите склад для просмотра остатка и мест хранения."; return; }
    output.textContent = result && result.warehouse_stock !== null && result.warehouse_stock !== undefined
      ? `На складе: ${result.warehouse_stock} шт. (${result.storage_locations || "место не указано"})`
      : "Остаток и места хранения недоступны. Повторно выберите склад.";
  }

  async function refreshSupplyInventory() {
    const request = ++inventoryRequest;
    const warehouseId = warehouse?.value;
    const rows = [...lines.querySelectorAll("tr")].filter(row => row.dataset.supplyProductId);
    if (!warehouseId) { rows.forEach(row => showSupplyInventory(row, null)); return; }
    const refs = [...new Set(rows.map(row => `${row.dataset.supplyProductType}:${row.dataset.supplyProductId}`))];
    if (!refs.length) return;
    rows.forEach(row => { row.querySelector("[data-supply-stock-reference]").textContent = "Обновление остатка…"; });
    try {
      const batches = [];
      for (let index = 0; index < refs.length; index += 100) batches.push(refs.slice(index, index + 100));
      const payloads = await Promise.all(batches.map(async batch => {
        const params = new URLSearchParams({context: "supply", warehouse: warehouseId, items: batch.join(",")});
        const response = await fetch(`${form.dataset.autocompleteUrl}?${params}`, {headers: {Accept: "application/json"}});
        if (!response.ok) throw new Error("Не удалось получить остатки.");
        return response.json();
      }));
      if (request !== inventoryRequest || warehouse?.value !== warehouseId) return;
      const byProduct = new Map(payloads.flatMap(payload => payload.results).map(result => [`${result.type}:${result.id}`, result]));
      rows.forEach(row => showSupplyInventory(row, byProduct.get(`${row.dataset.supplyProductType}:${row.dataset.supplyProductId}`)));
    } catch (_) {
      if (request === inventoryRequest) rows.forEach(row => showSupplyInventory(row, null));
    }
  }

  function focusBarcodeQuantity(quantity) {
    quantity.focus({ preventScroll: true });
    quantity.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  form.addEventListener("submit", (event) => {
    if (pendingBarcodeSaves) {
      event.preventDefault();
      form.querySelector('[data-barcode-saving="true"]')?.focus();
    }
  });

  function removeButton(row) {
    const cell = document.createElement("td");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "remove-row";
    button.title = "Удалить строку";
    button.setAttribute("aria-label", "Удалить строку");
    button.textContent = "×";
    button.addEventListener("click", () => row.remove());
    cell.append(button);
    return cell;
  }

  function addProductLine(value = {}) {
    const row = document.createElement("tr");
    row.documentDraftValue = value;
    const productCell = document.createElement("td");
    const tripRow = document.createElement('input');
    tripRow.type = 'hidden'; tripRow.name = 'trip_row'; tripRow.value = value.trip_row || '';
    if (tripEditable) productCell.append(tripRow);
    const wrap = document.createElement("div");
    wrap.className = "autocomplete-wrap";
    const search = document.createElement("input");
    search.type = "text";
    search.name = "product_search";
    search.dataset.productSearch = "true";
    search.placeholder = "Начните вводить название товара...";
    search.autocomplete = "off";
    search.required = true;
    search.value = value.label || "";
    const type = document.createElement("input");
    type.type = "hidden";
    type.name = "product_type";
    type.value = value.product_type || "";
    const id = document.createElement("input");
    id.type = "hidden";
    id.name = "product_id";
    id.value = value.product_id || "";
    const suggestionBox = document.createElement("div");
    suggestionBox.className = "suggestions";
    const weightPrompt = document.createElement("div");
    weightPrompt.className = "supply-weight-prompt";
    weightPrompt.hidden = true;
    wrap.append(search, type, id, suggestionBox, weightPrompt);
    productCell.append(wrap);
    const stockReference = document.createElement("small");
    stockReference.className = "help-text";
    stockReference.dataset.supplyStockReference = "true";
    productCell.append(stockReference);
    const codesReference = document.createElement("div");
    codesReference.className = "help-text";
    codesReference.dataset.supplyGameCodes = "true";
    codesReference.setAttribute("aria-live", "polite");
    productCell.append(codesReference);
    function showGameCodes(result) {
      const isCD = result?.type === 'cd' || result?.product_type === 'cd';
      codesReference.hidden = !isCD;
      codesReference.textContent = isCD ? `CUSA / PPSA: ${String(result.cusa_ppsa_code || '').trim() || '—'}` : '';
    }
    showGameCodes(value);
    search.addEventListener('input', () => showGameCodes(null));
    if (value.product_id) {
      row.dataset.supplyProductType = value.product_type;
      row.dataset.supplyProductId = String(value.product_id);
    }

    if (form.dataset.barcodeUrl) {
      let selectedProduct = null;
      const addBarcode = document.createElement("button");
      addBarcode.type = "button";
      addBarcode.className = "button button-secondary button-small supply-add-barcode";
      addBarcode.textContent = "Добавить новый штрихкод";
      addBarcode.hidden = true;
      const editor = document.createElement("div");
      editor.className = "supply-barcode-editor";
      editor.hidden = true;
      const label = document.createElement("label");
      label.textContent = "Новый штрихкод";
      const barcodeInput = document.createElement("input");
      barcodeInput.type = "text";
      barcodeInput.maxLength = 100;
      barcodeInput.autocomplete = "off";
      barcodeInput.setAttribute("aria-label", "Новый штрихкод");
      label.append(barcodeInput);
      const actions = document.createElement("div");
      actions.className = "heading-actions";
      const saveBarcode = document.createElement("button");
      saveBarcode.type = "button";
      saveBarcode.className = "button button-small";
      saveBarcode.textContent = "Сохранить штрихкод";
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "button button-secondary button-small";
      cancel.textContent = "Отмена";
      const feedback = document.createElement("span");
      feedback.className = "help-text";
      feedback.setAttribute("role", "status");
      const help = document.createElement("small");
      help.className = "help-text";
      help.textContent = "Сохраняется сразу в карточке товара, до приёмки прихода.";
      actions.append(saveBarcode, cancel);
      editor.append(label, actions, help);
      productCell.append(addBarcode, editor, feedback);
      function selectBarcodeProduct(result) {
        selectedProduct = result && result.id ? {type: result.type, id: result.id} : null;
        const allowed = selectedProduct && (
          selectedProduct.type === "cd" ? form.dataset.canCdBarcode : form.dataset.canTechBarcode
        ) === "true";
        addBarcode.hidden = !allowed;
        editor.hidden = true;
        barcodeInput.value = "";
        feedback.textContent = "";
      }
      row.selectBarcodeProduct = selectBarcodeProduct;
      selectBarcodeProduct({type: value.product_type, id: value.product_id});
      search.addEventListener("input", () => selectBarcodeProduct(null));
      addBarcode.addEventListener("click", () => {
        editor.hidden = false;
        feedback.textContent = "";
        barcodeInput.focus();
      });
      cancel.addEventListener("click", () => { editor.hidden = true; barcodeInput.value = ""; });
      saveBarcode.addEventListener("click", async () => {
        if (!selectedProduct || saveBarcode.disabled) return;
        const barcode = barcodeInput.value.trim();
        feedback.classList.remove("error-text");
        if (!barcode) {
          feedback.textContent = "Введите штрихкод.";
          barcodeInput.focus();
          return;
        }
        saveBarcode.disabled = true;
        cancel.disabled = true;
        search.disabled = true;
        addBarcode.disabled = true;
        barcodeInput.readOnly = true;
        barcodeInput.dataset.barcodeSaving = "true";
        pendingBarcodeSaves += 1;
        feedback.textContent = "Сохранение штрихкода… Дождитесь завершения перед приёмкой прихода.";
        try {
          const payload = new URLSearchParams({product_type: selectedProduct.type, product_id: selectedProduct.id, barcode, csrfmiddlewaretoken: csrfToken});
          const response = await fetch(form.dataset.barcodeUrl, {
            method: "POST", body: payload,
            headers: {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
          });
          const data = await response.json().catch(() => ({}));
          if (!response.ok || !data.ok) throw new Error(data.error || "Не удалось добавить штрихкод. Проверьте доступ и повторите.");
          editor.hidden = true;
          barcodeInput.value = "";
          feedback.textContent = `Штрихкод ${data.barcode} добавлен в карточку товара.`;
        } catch (error) {
          feedback.classList.add("error-text");
          feedback.textContent = error.message || "Нет соединения. Повторите сохранение.";
        } finally {
          pendingBarcodeSaves -= 1;
          saveBarcode.disabled = false;
          cancel.disabled = false;
          search.disabled = false;
          addBarcode.disabled = false;
          barcodeInput.readOnly = false;
          delete barcodeInput.dataset.barcodeSaving;
        }
      });
      barcodeInput.addEventListener("keydown", (event) => {
        if (event.key === "Enter") { event.preventDefault(); saveBarcode.click(); }
      });
    }

    function hideWeightPrompt() {
      weightPrompt.hidden = true;
      weightPrompt.replaceChildren();
      row.classList.remove("supply-line-needs-weight");
    }

    function requestProductWeight(result, afterSave) {
      hideWeightPrompt();
      if (!result || Number(result.weight_grams) > 0) return;
      id.value = "";
      row.classList.add("supply-line-needs-weight");
      weightPrompt.hidden = false;
      const label = document.createElement("label");
      label.textContent = "Введите вес товара, г";
      const controls = document.createElement("div");
      controls.className = "supply-weight-controls";
      const input = document.createElement("input");
      input.type = "number";
      input.min = "1";
      input.step = "1";
      input.inputMode = "numeric";
      const save = document.createElement("button");
      save.type = "button";
      save.className = "button button-small";
      save.textContent = "Сохранить и добавить";
      const feedback = document.createElement("span");
      feedback.className = "error-text";
      if (result.can_set_weight === false) {
        input.disabled = true;
        save.disabled = true;
        feedback.textContent = "Нет права изменять вес товара. Обратитесь к администратору.";
      }
      save.addEventListener("click", async () => {
        feedback.textContent = "";
        if (!/^\d+$/.test(input.value.trim()) || Number(input.value) < 1) {
          feedback.textContent = "Введите целый вес не меньше 1 г.";
          return;
        }
        save.disabled = true;
        try {
          const payload = new URLSearchParams({
            product_type: result.type,
            product_id: result.id,
            weight_grams: input.value.trim(),
            csrfmiddlewaretoken: csrfToken,
          });
          const response = await fetch(form.dataset.weightUrl, {
            method: "POST",
            body: payload,
            headers: { "Accept": "application/json", "X-Requested-With": "XMLHttpRequest" },
          });
          const data = await response.json().catch(() => ({}));
          if (!response.ok || !data.ok) throw new Error(data.error || "Не удалось сохранить вес.");
          type.value = result.type;
          id.value = result.id;
          result.weight_grams = data.weight_grams;
          hideWeightPrompt();
          if (afterSave) afterSave();
          else cost.focus();
        } catch (error) {
          feedback.textContent = error.message;
          save.disabled = false;
        }
      });
      input.addEventListener("keydown", (event) => {
        if (event.key !== "Enter") return;
        event.preventDefault();
        save.click();
      });
      controls.append(input, save);
      weightPrompt.append(label, controls, feedback);
      input.focus();
    }

    function requestProductCodes(result, afterSave) {
      hideWeightPrompt();
      if (!result || form.dataset.editing === "true" || !result.requires_game_codes || result.cusa_ppsa_code) {
        if (afterSave) afterSave();
        return;
      }
      id.value = "";
      weightPrompt.hidden = false;
      row.classList.add("supply-line-needs-weight");
      const label = document.createElement("label");
      label.textContent = "Введите CUSA / PPSA диска (несколько — через запятую)";
      const input = document.createElement("input");
      input.type = "text";
      input.placeholder = "Любой формат: 036923, PPSA-01234";
      const save = document.createElement("button");
      save.type = "button";
      save.className = "button button-small";
      save.textContent = "Сохранить и добавить";
      const feedback = document.createElement("span");
      feedback.className = "error-text";
      if (result.can_set_game_codes === false) {
        input.disabled = save.disabled = true;
        feedback.textContent = "Нет права изменять CUSA / PPSA. Обратитесь к администратору.";
      }
      save.addEventListener("click", async () => {
        save.disabled = true;
        feedback.textContent = "";
        try {
          const response = await fetch(form.dataset.codesUrl, {
            method: "POST",
            body: new URLSearchParams({product_id: result.id, cusa_ppsa_code: input.value, csrfmiddlewaretoken: csrfToken}),
            headers: {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"},
          });
          const data = await response.json().catch(() => ({}));
          if (!response.ok || !data.ok) throw new Error(data.error || "Не удалось сохранить CUSA / PPSA.");
          result.cusa_ppsa_code = data.cusa_ppsa_code;
          showGameCodes(result);
          type.value = result.type;
          id.value = result.id;
          hideWeightPrompt();
          if (afterSave) afterSave();
        } catch (error) {
          feedback.textContent = error.message;
          save.disabled = false;
        }
      });
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") { event.preventDefault(); save.click(); }
      });
      weightPrompt.append(label, input, save, feedback);
      input.focus();
    }

    const supplierCell = document.createElement("td");
    const supplierSelect = document.createElement("select");
    supplierSelect.name = "supplier_id";
    supplierSelect.required = true;
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Выберите поставщика";
    supplierSelect.append(placeholder);
    suppliers.forEach((supplier) => {
      const option = document.createElement("option");
      option.value = supplier.id;
      option.textContent = supplier.label;
      supplierSelect.append(option);
    });
    supplierSelect.value = value.supplier_id || "";
    supplierCell.append(supplierSelect);
    if (form.dataset.tripArrival === 'true') {
      const supplierValue = document.createElement('input');
      supplierValue.type = 'hidden'; supplierValue.name = 'supplier_id'; supplierValue.value = supplierSelect.value;
      supplierSelect.disabled = true;
      supplierCell.append(supplierValue);
      search.readOnly = true;
    }

    const quantityCell = document.createElement("td");
    const quantity = document.createElement("input");
    quantity.type = "number";
    quantity.name = "quantity";
    quantity.min = form.dataset.tripArrival === 'true' ? '0' : '1';
    quantity.step = "1";
    quantity.required = true;
    quantity.value = value.quantity ?? "";
    quantityCell.append(quantity);

    const costCell = document.createElement("td");
    const cost = document.createElement("input");
    cost.type = "number";
    cost.name = "purchase_unit_cost";
    cost.min = "0";
    cost.step = "0.000001";
    cost.required = true;
    cost.value = value.purchase_unit_cost || "";
    if (form.dataset.tripArrival === 'true') cost.readOnly = true;
    costCell.append(cost);

    row.append(productCell, supplierCell, quantityCell, costCell, removeButton(row));
    lines.append(row);
    const selectProduct = (result, metadata = {}) => {
      row.documentDraftValue = result || {};
      showGameCodes(result);
      if (tripEditable) tripRow.value = '';
      if (result) {
        row.dataset.supplyProductType = result.type;
        row.dataset.supplyProductId = String(result.id);
        showSupplyInventory(row, result);
      } else {
        delete row.dataset.supplyProductType;
        delete row.dataset.supplyProductId;
        stockReference.textContent = "";
      }
      row.selectBarcodeProduct?.(result);
      const focusQuantity = metadata.exactBarcode ? () => focusBarcodeQuantity(quantity) : null;
      if (result && metadata.exactBarcode && !quantity.value) quantity.value = "1";
      const requestCodes = () => requestProductCodes(result, focusQuantity);
      requestProductWeight(result, requestCodes);
      if (result && Number(result.weight_grams) > 0) requestCodes();
    };
    row.selectSupplyProduct = (result) => {
      search.value = result.label;
      type.value = result.type;
      id.value = result.id;
      if (!quantity.value) quantity.value = "1";
      selectProduct(result, { exactBarcode: true });
    };
    if (!fixedComposition) window.GameBAT.attachAutocomplete({
      input: search,
      typeInput: type,
      idInput: id,
      suggestions: suggestionBox,
      endpoint: form.dataset.autocompleteUrl,
      warehouseInput: warehouse,
      searchContext: form.dataset.searchContext,
      onSelect: (result, metadata = {}) => {
        selectProduct(result, metadata);
        if (result && metadata.exactBarcode) void window.GameBAT.playBarcodeFeedback?.(true);
      },
    });
    if (value.product_id && !fixedComposition) {
      const initialProduct = {
        ...value,
        id: value.product_id,
        type: value.product_type,
        weight_grams: value.weight_grams,
        can_set_weight: value.can_set_weight !== false,
      };
      row.documentDraftValue = initialProduct;
      const requestCodes = () => requestProductCodes(initialProduct);
      requestProductWeight(initialProduct, requestCodes);
      if (Number(initialProduct.weight_grams) > 0) requestCodes();
    }
    if (!value.label) search.focus();
    return row;
  }

  async function addByBarcode(barcode) {
    if (!barcodeFeedback) return;
    barcodeFeedback.classList.remove("error-text");
    barcodeFeedback.textContent = "Поиск…";
    try {
      const params = new URLSearchParams({ q: barcode, context: "supply" });
      if (warehouse?.value) params.set("warehouse", warehouse.value);
      const response = await fetch(`${form.dataset.autocompleteUrl}?${params.toString()}`, {
        headers: { "Accept": "application/json", "X-Requested-With": "XMLHttpRequest" },
      });
      if (!response.ok) throw new Error("Не удалось выполнить поиск.");
      const payload = await response.json();
      const matches = payload.results.filter((result) => (result.barcodes || [result.barcode]).some(
        (value) => String(value || "").trim() === barcode,
      ));
      if (!matches.length) throw new Error("Товар с таким штрихкодом не найден.");
      if (matches.length > 1) throw new Error("Этот штрихкод указан у нескольких товаров. Выберите товар через обычный поиск.");
      let row = [...lines.querySelectorAll("tr")].find((candidate) => (
        !candidate.querySelector('input[name="product_id"]').value
        && !candidate.querySelector('input[name="product_search"]').value.trim()
      ));
      if (!row) row = addProductLine({ label: matches[0].label });
      row.selectSupplyProduct(matches[0]);
      barcodeFeedback.textContent = `Добавлено: ${matches[0].label}`;
      void window.GameBAT.playBarcodeFeedback?.(true);
    } catch (error) {
      void window.GameBAT.playBarcodeFeedback?.(false);
      barcodeFeedback.textContent = error.message;
      barcodeFeedback.classList.add("error-text");
    }
  }

  if (!fixedComposition && window.GameBAT.registerGlobalBarcodeHandler) {
    window.GameBAT.registerGlobalBarcodeHandler(addByBarcode);
  }

  function addExpenseLine(value = {}) {
    const row = document.createElement("tr");
    const nameCell = document.createElement("td");
    const name = document.createElement("input");
    name.type = "text";
    name.name = "expense_name";
    name.placeholder = "Например, доставка";
    name.value = value.name || "";
    nameCell.append(name);
    const amountCell = document.createElement("td");
    const amount = document.createElement("input");
    amount.type = "number";
    amount.name = "expense_amount";
    amount.min = "0";
    amount.step = "0.01";
    amount.value = value.amount || "";
    amountCell.append(amount);
    row.append(nameCell, amountCell, removeButton(row));
    expenses.append(row);
  }

  document.querySelectorAll(".add-supply-line").forEach((button) => {
    button.addEventListener("click", () => addProductLine());
  });
  document.getElementById("add-expense").addEventListener("click", addExpenseLine);
  form.addEventListener("submit", (event) => {
    const selected = [...lines.querySelectorAll('input[name="product_id"]')].every((input) => input.value);
    if (!selected) {
      event.preventDefault();
      window.alert("Выберите существующий товар из списка.");
      return;
    }
    if (form.dataset.editing === "true") {
      const confirmed = document.getElementById("revision-confirmed");
      const dialog = document.getElementById("supply-revision-dialog");
      if (confirmed && confirmed.value !== "1") {
        event.preventDefault();
        dialog.showModal();
      }
    }
  });
  const revisionDialog = document.getElementById("supply-revision-dialog");
  if (revisionDialog) {
    revisionDialog.querySelector("[data-revision-cancel]").addEventListener("click", () => revisionDialog.close());
    revisionDialog.querySelector("[data-revision-confirm]").addEventListener("click", () => {
      document.getElementById("revision-confirmed").value = "1";
      revisionDialog.close();
      form.requestSubmit();
    });
  }
  (draft?.saved ? initialLines : initialLines.length ? initialLines : [{}]).forEach(addProductLine);
  if (form.dataset.tripArrival === 'true') {
    form.querySelectorAll('.add-supply-line, #add-expense').forEach(node => { node.hidden = true; });
  }
  (draft?.saved ? initialExpenses : initialExpenses.length ? initialExpenses : fixedComposition ? [] : [{}]).forEach(addExpenseLine);
  if (draft?.saved) {
    [...lines.querySelectorAll('tr')].forEach((row, index) => {
      window.GameBAT.documentDrafts.restore(row, initialLines[index]?.draft_controls);
    });
    [...expenses.querySelectorAll('tr')].forEach((row, index) => {
      window.GameBAT.documentDrafts.restore(row, initialExpenses[index]?.draft_controls);
    });
  }
  if (fixedComposition) {
    form.querySelectorAll('.add-supply-line, #add-expense, .remove-row').forEach(node => { node.hidden = true; });
    lines.querySelectorAll('input:not([type="hidden"])').forEach(node => { node.readOnly = true; });
    lines.querySelectorAll('select').forEach(node => { node.disabled = true; });
    const transport = document.getElementById('id_weight_transport_cost');
    if (transport) transport.readOnly = true;
  }
  if (warehouse) warehouse.addEventListener("change", refreshSupplyInventory);
  refreshSupplyInventory();
  draft?.activate(() => ({
    rows: [...lines.querySelectorAll('tr')].map(row => {
      const field = name => row.querySelector(`[name="${name}"]`)?.value || '';
      return {...row.documentDraftValue, product_type: field('product_type') || row.dataset.supplyProductType,
        product_id: field('product_id') || row.dataset.supplyProductId,
        label: field('product_search'), supplier_id: field('supplier_id'), quantity: field('quantity'),
        purchase_unit_cost: field('purchase_unit_cost'), trip_row: field('trip_row'),
        draft_controls: window.GameBAT.documentDrafts.snapshot(row)};
    }),
    expenses: [...expenses.querySelectorAll('tr')].map(row => ({
      name: row.querySelector('[name="expense_name"]').value,
      amount: row.querySelector('[name="expense_amount"]').value,
      draft_controls: window.GameBAT.documentDrafts.snapshot(row),
    })),
  }));
})();
