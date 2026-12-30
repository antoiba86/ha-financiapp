// Show that the app is busy. Every page also works without this file.

const POLL_MS = 500;

for (const form of document.querySelectorAll("form[data-busy]")) {
  const button = form.querySelector("button");
  const label = button.textContent;
  form.addEventListener("submit", () => {
    button.textContent = form.dataset.busy;
    button.disabled = true;
  });
  // The Back button can show the old page again, with the button still disabled.
  window.addEventListener("pageshow", () => {
    button.textContent = label;
    button.disabled = false;
  });
}

async function follow(element) {
  try {
    const response = await fetch(element.dataset.poll);
    if (response.ok) {
      const state = await response.json();
      if (!state.reading && "reload" in element.dataset) {
        location.reload();
        return;
      }
      element.textContent = state.label;
      if (!state.reading) return;
      const bar = document.querySelector("progress");
      if (bar && state.percent !== null) bar.value = state.percent;
    }
  } catch {
    // The app can be restarting, so try again.
  }
  setTimeout(follow, POLL_MS, element);
}
document.querySelectorAll("[data-poll]").forEach(follow);
