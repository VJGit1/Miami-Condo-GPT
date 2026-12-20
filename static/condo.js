(() => {
  const form = document.getElementById("question-form");
  const input = document.getElementById("question-input");
  const ask = form.querySelector(".ask");
  const waiting = document.getElementById("query-status");
  const suggestions = document.querySelector(".suggestions");

  for (const example of suggestions.querySelectorAll(".example")) {
    example.addEventListener("click", () => {
      input.value = example.firstChild.textContent.trim();
      input.focus();
    });
  }
  suggestions.hidden = false;

  form.addEventListener("submit", (event) => {
    if (!input.value.trim()) {
      event.preventDefault();
      input.value = "";
      input.reportValidity();
      return;
    }
    if (ask.disabled) {
      event.preventDefault();
      return;
    }
    ask.disabled = true;
    ask.textContent = "Looking up…";
    waiting.hidden = false;
  });

  window.addEventListener("pageshow", () => {
    ask.disabled = false;
    ask.textContent = "Ask CondoGPT";
    waiting.hidden = true;
  });
})();
