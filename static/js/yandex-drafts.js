/* ReSOURCE: локальный порядок фотографий и предупреждение о несохранённом тексте. */
(() => {
  "use strict";
  document.querySelectorAll("[data-ym-image-list]").forEach((list) => {
    const orderForm = list.parentElement.querySelector("[data-ym-order]");
    if (!orderForm) return;
    list.addEventListener("click", (event) => {
      const button = event.target.closest("[data-ym-move]");
      if (!button) return;
      const figure = button.closest("[data-ym-image]");
      if (!figure || figure.parentElement !== list) return;
      const previous = figure.previousElementSibling;
      const next = figure.nextElementSibling;
      if (button.dataset.ymMove === "up" && previous) list.insertBefore(figure, previous);
      if (button.dataset.ymMove === "down" && next) list.insertBefore(next, figure);
      const inputs = orderForm.querySelector("[data-ym-order-inputs]");
      if (!inputs) return;
      inputs.replaceChildren();
      list.querySelectorAll("[data-ym-image]").forEach((item, index) => {
        const input = document.createElement("input");
        input.type = "hidden";
        input.name = "image";
        input.value = item.dataset.ymImage;
        inputs.append(input);
        const caption = item.querySelector("figcaption");
        if (caption) caption.textContent = index === 0 ? "Главное изображение" : `Дополнительное изображение ${index}`;
      });
    });
  });
  document.querySelectorAll("[data-ym-draft-form]").forEach((form) => {
    let changed = false;
    const panel = form.parentElement;
    const revision = form.querySelector('input[name$="-revision"]');
    function updateRevision(value) {
      if (!revision || !/^\d+$/.test(String(value))) return;
      panel.querySelectorAll('input[type="hidden"]').forEach((input) => {
        if (input.name === "revision" || input.name === revision.name) input.value = String(value);
      });
    }
    form.addEventListener("input", () => { changed = true; });
    form.addEventListener("submit", async (event) => {
      const button = event.submitter;
      if (!button?.matches("[data-ym-export]") || !window.fetch) {
        changed = false;
        return;
      }
      event.preventDefault();
      let output = form.querySelector("[data-ym-export-status]");
      if (!output) {
        output = document.createElement("p");
        output.dataset.ymExportStatus = "";
        output.setAttribute("role", "status");
        form.append(output);
      }
      output.className = "muted";
      output.textContent = "Сохраняем черновик и готовим AI-шаблон…";
      button.disabled = true;
      try {
        // Составные поля заполняют скрытые значения другими обработчиками submit.
        await new Promise((resolve) => window.setTimeout(resolve, 0));
        const response = await fetch(button.formAction, {
          method: "POST", body: new FormData(form), credentials: "same-origin",
          headers: {"X-Requested-With": "XMLHttpRequest"}
        });
        if (!response.ok || !response.headers.get("Content-Type")?.includes("application/zip")) {
          let details = {};
          try { details = await response.json(); } catch (_) { /* Ошибка доступа может быть HTML-страницей. */ }
          if (details.revision !== undefined) updateRevision(details.revision);
          const errors = Object.values(details.errors || {}).flat().map((error) => error.message);
          throw new Error(details.message || errors.join(" ") || "Не удалось скачать AI-шаблон. Обновите страницу и повторите попытку.");
        }
        const blob = await response.blob();
        updateRevision(response.headers.get("X-Draft-Revision"));
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        const disposition = response.headers.get("Content-Disposition") || "";
        link.download = disposition.match(/filename="?([^";]+)/i)?.[1] || "GameBAT_Yandex.zip";
        document.body.append(link);
        link.click();
        link.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 60000);
        changed = false;
        output.className = "muted";
        output.textContent = "Черновик сохранён. Скачивание AI-шаблона началось. Данные на Маркет не отправлялись.";
      } catch (error) {
        output.className = "error-text";
        output.textContent = error.message;
      } finally {
        button.disabled = false;
      }
    });
    panel.querySelectorAll("form").forEach((other) => {
      if (other === form) return;
      other.addEventListener("submit", (event) => {
        if (changed && !window.confirm("В редакторе есть несохранённый текст. Продолжить с ранее сохранённым черновиком?")) event.preventDefault();
      });
    });
  });
})();
