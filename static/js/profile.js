import { action, api, h, rupees, words } from "./ui.js";

export const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
export const DIETS = { veg: "vegetarian", jain: "Jain", eggetarian: "vegetarian with egg", nonveg: "everything" };
export const ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "egg", "soy", "shellfish"];

export const allergenChips = (chosen = []) =>
  h(
    "fieldset",
    { class: "chips" },
    h("legend", { class: "sr" }, "Allergies"),
    ALLERGENS.map((a) =>
      h("label", {}, h("input", { type: "checkbox", name: "allergens", value: a, checked: chosen.includes(a) }), words([a])),
    ),
  );

export const chosenAllergens = (form) => new FormData(form).getAll("allergens");

const options = (entries, selected) => entries.map(([value, label]) => h("option", { value, selected: value === selected }, label));
export const citySelect = (selected, props = {}) =>
  h("select", { name: "city", "aria-label": "City", ...props }, options(CITIES.map((c) => [c, c]), selected));
export const dietSelect = (selected, props = {}) =>
  h("select", { name: "diet", "aria-label": "Diet", ...props }, options(Object.entries(DIETS), selected));

export const readProfile = (form) => {
  const data = Object.fromEntries(new FormData(form));
  return { ...data, budget: Number(data.budget || 500), allergens: chosenAllergens(form) };
};

const fields = (p) => [
  h("label", {}, "Name", h("input", { name: "name", value: p.name ?? "", required: true, maxlength: "80", autocomplete: "name" })),
  h(
    "div",
    { class: "two" },
    h("label", {}, "City", citySelect(p.city)),
    h("label", {}, "Usual budget (₹)", h("input", { name: "budget", type: "number", min: "1", max: "100000", value: String(p.budget ?? 500), required: true })),
  ),
  h("label", {}, "Delivery address", h("input", { name: "address", value: p.address ?? "", maxlength: "200", placeholder: "Flat, street, area", autocomplete: "street-address" })),
  h("label", {}, "I eat", dietSelect(p.diet)),
  h("div", {}, h("strong", {}, "I'm allergic to"), allergenChips(p.allergens)),
];

const show = (dialog) => {
  dialog.addEventListener("close", () => dialog.remove());
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
};

export function openSignIn(onDone, preset = {}) {
  let mode = "signup";
  const dialog = h("dialog", { "aria-label": "Account" });
  const draw = () => {
    const signup = mode === "signup";
    const form = h(
      "form",
      {
        class: "form",
        onsubmit: action(async (e) => {
          const user = signup
            ? await api("POST", "/auth/signup", readProfile(e.target))
            : await api("POST", "/auth/login", Object.fromEntries(new FormData(e.target)));
          dialog.close();
          onDone(user);
        }),
      },
      h("h2", {}, signup ? "Create your account" : "Log in"),
      h("label", {}, "Email", h("input", { name: "email", type: "email", required: true, autocomplete: "email" })),
      h("label", {}, "Password", h("input", { name: "password", type: "password", required: true, minlength: signup ? "8" : "1", autocomplete: signup ? "new-password" : "current-password" })),
      signup && fields(preset),
      h("div", { class: "row between" }, h("button", { class: "btn" }, signup ? "Create account" : "Log in"),
        h("button", { type: "button", class: "link", onclick: () => { mode = signup ? "login" : "signup"; draw(); } }, signup ? "I have an account" : "I'm new here")),
    );
    dialog.replaceChildren(form);
  };
  draw();
  show(dialog);
}

export function openProfile(user, onSaved, onLogout) {
  const dialog = h("dialog", { "aria-label": "Your profile" });
  dialog.append(
    h(
      "form",
      { class: "form", onsubmit: action(async (e) => { const saved = await api("PUT", "/me", readProfile(e.target)); dialog.close(); onSaved(saved); }) },
      h("h2", {}, "Your profile"),
      h("p", { class: "soft" }, `Every assistant you connect follows this. Orders above ${rupees(2000)} or your budget are asked twice.`),
      fields(user),
      h("div", { class: "row between" }, h("button", { class: "btn" }, "Save profile"),
        h("span", { class: "row" },
          h("button", { type: "button", class: "link", onclick: onLogout }, "Log out"),
          h("button", { type: "button", class: "link", onclick: () => dialog.close() }, "Close"))),
    ),
  );
  show(dialog);
}
