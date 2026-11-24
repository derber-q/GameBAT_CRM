/* Обязательный комментарий при уменьшении; сервер повторяет проверку. */
document.querySelectorAll('[data-prepayment-form]').forEach(form => {
  const directions = form.querySelectorAll('[name="direction"]');
  const comment = form.querySelector('[name="comment"]');
  if (!comment || !directions.length) return;
  const sync = () => {
    const decrease = form.querySelector('[name="direction"]:checked')?.value === 'decrease';
    comment.required = decrease;
    comment.setAttribute('aria-required', String(decrease));
  };
  directions.forEach(input => input.addEventListener('change', sync));
  sync();
});
