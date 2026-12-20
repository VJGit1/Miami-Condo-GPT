(() => {
  const form = document.getElementById("question-form");
  const input = document.getElementById("question-input");
  const ask = form.querySelector(".ask");
  const askLabel = ask.querySelector(".ask-label");
  const waiting = document.getElementById("query-status");
  const suggestions = document.querySelector(".suggestions");

  for (const example of suggestions.querySelectorAll(".example")) {
    example.addEventListener("click", () => {
      input.value = example.dataset.question;
      input.focus();
    });
  }
  suggestions.hidden = false;

  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  const answer = document.querySelector(".result");
  if (answer && navigator.clipboard) {
    const copy = answer.querySelector(".copy-answer");
    const status = document.getElementById("copy-status");
    copy.hidden = false;
    copy.addEventListener("click", async () => {
      const blocks = [...answer.querySelectorAll(".result-block")];
      const content = blocks.map((block) => block.innerText.trim()).filter(Boolean).join("\n\n");
      status.hidden = false;
      if (!content) {
        status.textContent = "No text to copy from this result.";
        return;
      }
      try {
        await navigator.clipboard.writeText(content);
        status.textContent = "Answer copied.";
      } catch {
        status.textContent = "Copy failed. Select the answer text and copy it.";
      }
    });
  }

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
    askLabel.textContent = "Looking up\u2026";
    waiting.hidden = false;
  });

  window.addEventListener("pageshow", () => {
    ask.disabled = false;
    askLabel.textContent = "Run analysis";
    waiting.hidden = true;
  });
})();
