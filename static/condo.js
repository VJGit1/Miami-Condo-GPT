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

  for (const link of document.querySelectorAll("[data-open-details]")) {
    link.addEventListener("click", () => {
      document.querySelector(link.hash).open = true;
    });
  }

  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      form.requestSubmit();
    }
  });

  const answer = document.querySelector(".result");
  if (answer) document.getElementById("answer-heading").focus();
  if (answer) {
    const copy = answer.querySelector(".copy-answer");
    const download = answer.querySelector(".download-answer");
    const status = document.getElementById("answer-status");
    const announce = (message) => {
      status.hidden = false;
      status.textContent = message;
    };

    function resultText() {
      const sections = [...answer.querySelectorAll(".result-block")]
        .map((block) => block.innerText.trim())
        .filter(Boolean);
      const chart = answer.querySelector("canvas[data-labels][data-values]");
      if (chart) {
        const labels = JSON.parse(chart.dataset.labels);
        const values = JSON.parse(chart.dataset.values);
        if (labels.length) {
          sections.push(["Chart data", ...labels.map((label, i) => label + "\t" + values[i])].join("\n"));
        }
      }
      return sections.join("\n\n");
    }

    download.hidden = false;
    download.addEventListener("click", () => {
      try {
        const content = resultText();
        if (!content) {
          announce("There is no text to download from this result.");
          return;
        }
        const title = answer.querySelector("#answer-heading").innerText.trim();
        const file = new Blob([title, "\n\n", content, "\n"], { type: "text/plain;charset=utf-8" });
        const href = URL.createObjectURL(file);
        const link = document.createElement("a");
        link.href = href;
        link.download = "condogpt-answer.txt";
        document.body.append(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(href), 1000);
        announce("Download started.");
      } catch {
        announce("Download failed. Try copying the answer.");
      }
    });

    if (navigator.clipboard) {
      copy.hidden = false;
      copy.addEventListener("click", async () => {
        try {
          const content = resultText();
          if (!content) {
            announce("There is no text to copy from this result.");
            return;
          }
          await navigator.clipboard.writeText(content);
          announce("Answer copied.");
        } catch {
          announce("Copy failed. Select the answer text and copy it.");
        }
      });
    }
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
