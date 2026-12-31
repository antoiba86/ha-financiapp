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
  setTimeout(follow, Number(element.dataset.every) || POLL_MS, element);
}
document.querySelectorAll("[data-poll]").forEach(follow);

// Say the balance of the day under the finger or the mouse.
for (const chart of document.querySelectorAll("[data-points]")) {
  const points = JSON.parse(chart.dataset.points);
  const svg = chart.querySelector("svg");
  const cursor = chart.querySelector(".cursor");
  const show = (event) => {
    const box = svg.getBoundingClientRect();
    const place = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width));
    const index = Math.round(place * (points.length - 1));
    const x = (index / (points.length - 1)) * svg.viewBox.baseVal.width;
    cursor.setAttribute("x1", x);
    cursor.setAttribute("x2", x);
    chart.querySelector("output").textContent = points[index].join(" · ");
    chart.classList.add("active");
  };
  svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointermove", show);
}

// Mark every transaction of the page, and count them on the button.
for (const form of document.querySelectorAll("form[data-select]")) {
  const boxes = [...form.querySelectorAll("input[name=id]")];
  const all = form.querySelector("[data-select-all]");
  const button = form.querySelector("button");
  const label = button.textContent;
  const count = () => {
    const ticked = boxes.filter((box) => box.checked).length;
    all.querySelector("input").checked = ticked === boxes.length;
    button.textContent =
      ticked === 0 ? label : ticked === 1 ? button.dataset.one : button.dataset.many.replace("#", ticked);
  };
  all.hidden = boxes.length === 0;
  all.addEventListener("change", (event) => {
    for (const box of boxes) box.checked = event.target.checked;
    count();
  });
  form.addEventListener("change", count);
  window.addEventListener("pageshow", count);
}

// Apply a filter when the user selects it. The button also works without this file.
for (const form of document.querySelectorAll("form[data-auto]")) {
  form.addEventListener("change", (event) => {
    if (event.target.matches("select, [type=checkbox]")) form.requestSubmit();
  });
  // The Back button can show the old page with the new selection.
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) form.reset();
  });
}
