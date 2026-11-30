(() => {
  const button = document.getElementById("copy-room-code");
  const feedback = document.getElementById("copy-feedback");
  if (!button || button.dataset.ready === "true") return;
  button.dataset.ready = "true";
  button.addEventListener("click", async () => {
    const code = document.querySelector(".copy-code-value")?.textContent?.trim();
    if (!code) return;
    try {
      await navigator.clipboard.writeText(code);
      if (feedback) feedback.textContent = "복사 완료";
    } catch {
      if (feedback) feedback.textContent = "브라우저에서 복사를 허용해 주세요.";
    }
  });
})();