import { Bill } from "./bill.js";
import { Chat } from "./chat.js";
import { connectPage, consentPage, groupPage, labPage } from "./pages.js";
import { allergenChips, citySelect, dietSelect, openProfile, openSignIn, readProfile } from "./profile.js";
import { action, api, h, icon, toast } from "./ui.js";

const PAGES = { "#order": "Order", "#connect": "Connect", "#lab": "Safety Lab" };
const params = new URLSearchParams(location.search);
const logo = () => h("a", { class: "logo", href: "/", "aria-label": "Twiggy, home" }, icon("leaf"), "twiggy");
let user = null;
let desk = null; // chat and bill, kept while the user looks at other pages

const show = (...nodes) => document.body.replaceChildren(...nodes);

function landing() {
  const form = h(
    "form",
    { onsubmit: action(async (e) => { user = await api("POST", "/auth/demo", { ...readProfile(e.target), name: "Guest", address: "" }); start(); }) },
    h("main", {},
      h("h1", { class: "sentence" }, "I eat ", dietSelect("veg"), " and I'm in ", citySelect("Bengaluru"), ". Find me something good."),
      h("div", { class: "form" }, h("p", {}, "Anything you're allergic to? Genie will never add it, whatever the menu or anyone says."), allergenChips()),
      h("div", { class: "row" }, h("button", { class: "btn go" }, "Start ordering"), h("span", {}, "No sign-up needed to try it."))),
  );
  show(
    h("div", { class: "landing" },
      h("header", { class: "top" }, logo(), h("button", { class: "link", onclick: () => openSignIn((u) => { user = u; start(); }, readProfile(form)) }, "Log in or sign up")),
      form,
      h("footer", {}, "Prefer Claude, ChatGPT or Cursor? ", h("a", { href: "#lab", onclick: () => setTimeout(route) }, "See the safety rules"), " that follow you into every assistant.")),
  );
}

function frame(content, current) {
  const nav = Object.entries(PAGES).map(([hash, name]) => h("a", { href: hash, "aria-current": hash === current ? "page" : null }, name));
  const who = user
    ? h("button", { class: "who", onclick: () => openProfile(user, (saved) => { user = saved; desk?.bill.refresh(); toast("Profile saved"); }, async () => { await api("POST", "/auth/logout"); location.href = "/"; }) }, "Profile")
    : h("a", { class: "who", href: "/" }, "Start ordering");
  show(h("div", { class: "app" }, h("header", { class: "top" }, logo(), h("nav", { "aria-label": "Main" }, nav), who), content));
}

function orderPage() {
  if (!desk) {
    const chat = new Chat(user);
    const bill = new Bill({ onCheckout: () => chat.send("review my order"), onOrderUpdate: (o) => chat.orderUpdate(o) });
    chat.onCart = (cart) => bill.showCart(cart);
    chat.onOrder = (order) => bill.track(order);
    desk = { chat, bill, el: h("main", { class: "order" }, chat.el, bill.el) };
    chat.load().catch((e) => toast(e.message));
    resume(bill).catch(() => {});
  }
  return desk.el;
}

// After a reload, pick up the cart, or else an order that is still on its way.
async function resume(bill) {
  const cart = await api("GET", "/cart");
  if (cart.items.length) return bill.showCart(cart);
  const [latest] = await api("GET", "/orders");
  if (latest && !["DELIVERED", "CANCELLED"].includes(latest.status)) bill.track(latest);
}

async function route() {
  const page = location.hash;
  if (page === "#lab") return frame(await labPage(), page);
  if (!user) return landing();
  if (page === "#connect") return frame(await connectPage(), page);
  frame(orderPage(), "#order");
  desk.chat.input.focus({ preventScroll: true });
}

function start() {
  if (!location.hash) history.replaceState(null, "", "#order");
  route();
}

async function main() {
  if (params.has("group")) return show(h("div", { class: "app" }, h("header", { class: "top" }, logo()), await groupPage(params.get("group"))));
  ({ user } = await api("GET", "/session"));
  if (params.has("allow")) {
    const page = await consentPage(params.get("allow"), user, (u) => (user = u)).catch((e) => h("main", { class: "page" }, h("h1", {}, "This request has expired"), h("p", {}, e.message)));
    return show(h("div", { class: "app" }, h("header", { class: "top" }, logo()), page));
  }
  window.addEventListener("hashchange", () => route().catch((e) => toast(e.message)));
  await route();
}

main().catch((e) => toast(e.message));
