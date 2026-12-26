// Small helpers. All text goes through text nodes, never innerHTML, so names from the menu,
// friends or the model can never become markup.

export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key in el && typeof value !== "string") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

const ICONS = {
  leaf: '<path d="M16 30V14" stroke="#fff" stroke-width="3" stroke-linecap="round"/><path d="M16 18C16 9 22 4 29 4c0 8-5 14-13 14Z" fill="#5cc795"/><path d="M16 23C16 17 11 12 4 12c0 7 5 11 12 11Z" fill="#f2b705"/>',
  mic: '<g fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"><rect x="11.5" y="3" width="9" height="16" rx="4.5"/><path d="M6 15c0 6 4 9 10 9s10-3 10-9M16 24v5"/></g>',
  speaker: '<path d="M4 12h5l7-6v20l-7-6H4z" fill="currentColor"/><path d="M21 11c3 3 3 7 0 10M25 7c5 5 5 13 0 18" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"/>',
  send: '<path d="M4 16h22M17 7l9 9-9 9" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>',
  tick: '<path d="M5 17l7 7L27 8" fill="none" stroke="#1f8a5b" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>',
};

export function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 32 32");
  svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = ICONS[name]; // fixed strings from the table above
  return svg;
}

const MARKS = { veg: "Vegetarian", egg: "Contains egg", nonveg: "Non-vegetarian" };
export const mark = (type) => h("span", { class: `mark ${type}`, role: "img", "aria-label": MARKS[type], title: MARKS[type] });
export const rupees = (n) => `₹${n.toLocaleString("en-IN")}`;
export const words = (list) => list.map((x) => x.replaceAll("_", " ")).join(", ");

// Genie writes **bold** and nothing else.
export function rich(text) {
  return text.split(/\*\*(.+?)\*\*/s).map((part, i) => (i % 2 ? h("strong", {}, part) : part));
}

export function toast(message) {
  document.querySelector(".toast")?.remove();
  const el = h("div", { class: "toast", role: "status" }, message);
  document.body.append(el);
  setTimeout(() => el.remove(), 4500);
}

export async function copy(text) {
  try {
    await navigator.clipboard.writeText(text);
    toast("Copied");
  } catch {
    toast("Select the text and copy it yourself; the browser blocked copying");
  }
}

export async function api(method, path, body) {
  const response = await fetch(`/api${path}`, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body && JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.error?.message ?? "Please check the form and try again");
    error.status = response.status;
    throw error;
  }
  return data;
}

// Runs an action, shows its error if it fails, and keeps the button from being pressed twice.
export const action = (fn) => async (event) => {
  event.preventDefault();
  const button = event.submitter ?? event.currentTarget;
  button.disabled = true;
  try {
    await fn(event);
  } catch (error) {
    toast(error.message);
  } finally {
    button.disabled = false;
  }
};

// Reads a server-sent event stream from fetch (EventSource cannot POST).
export async function* events(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop();
    for (const block of blocks) {
      const [, event, data] = block.match(/^event: (.*)\ndata: (.*)$/s);
      yield { event, data: JSON.parse(data) };
    }
  }
}
