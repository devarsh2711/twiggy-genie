// The paper bill beside the chat: the live cart, then the order it became.
import { action, api, copy, h, mark, rupees, words } from "./ui.js";

const STAGES = { PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Cooking", OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered" };
export const stageName = (s) => STAGES[s] ?? "Cancelled";
const clock = (t) => new Date(t * 1000).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" });

export class Bill {
  constructor({ onCheckout, onOrderUpdate }) {
    this.el = h("aside", { class: "side empty", "aria-label": "Your bill" });
    this.onCheckout = onCheckout;
    this.onOrderUpdate = onOrderUpdate;
    this.group = null;
    this.stamped = null;
    this.showEmpty();
  }

  async refresh() {
    this.showCart(await api("GET", "/cart"));
  }

  draw(summary, ...content) {
    const open = this.el.classList.contains("open");
    const fold = h("button", { class: "fold row between", onclick: () => this.el.classList.toggle("open"), "aria-expanded": String(open) }, h("strong", {}, summary), h("span", { class: "link" }, "Show or hide bill"));
    this.el.classList.remove("empty");
    this.el.replaceChildren(h("div", { class: "bill" }, fold, content), this.friends ?? "");
  }

  showEmpty() {
    this.friends = null;
    this.draw("Your bill is empty", h("header", {}, h("h2", {}, "Your bill")), h("p", { class: "soft" }, "Dishes appear here as Genie adds them. You can change quantities here or in the chat."));
    this.el.classList.add("empty");
  }

  showCart(cart) {
    if (!cart.items.length) {
      this.stopGroup();
      if (!this.tracking) this.showEmpty();
      return;
    }
    this.stopTracking();
    this.friends = this.friendsView();
    this.draw(
      `${cart.items.reduce((n, i) => n + i.quantity, 0)} on the bill, ${rupees(cart.total)}`,
      h("header", {}, h("h2", {}, cart.restaurant_name), h("p", { class: "soft" }, `About ${cart.eta_minutes} minutes to your door`)),
      h("div", { class: "dash" }),
      h("ul", { class: "lines" }, cart.items.map((i) => this.line(i))),
      h("div", { class: "dash" }),
      h("div", { class: "row between" }, h("strong", {}, "To pay"), h("span", { class: "total money" }, rupees(cart.total))),
      h(
        "dl",
        {},
        h("dt", {}, "Avoiding"), h("dd", {}, words(cart.avoiding_allergens) || "nothing"),
        h("dt", {}, cart.max_total ? "Your limit for this order" : "Your usual budget"), h("dd", { class: "money" }, rupees(cart.max_total ?? cart.budget)),
      ),
      cart.problems.map((p) => h("p", { class: "error" }, p)),
      h("button", { class: "btn go", onclick: () => this.onCheckout() }, "Review order"),
    );
  }

  line(i) {
    const set = (quantity) => action(async () => this.showCart(await api("PUT", `/cart/items/${i.dish_id}`, { quantity })));
    return h(
      "li",
      {},
      mark(i.veg_type),
      h("span", {}, i.name),
      h("span", { class: "money" }, rupees(i.line_total)),
      h(
        "span",
        { class: "sub row" },
        i.added_by
          ? h("span", { class: "soft" }, `${i.quantity} for ${i.added_by}`)
          : h("span", { class: "stepper" },
              h("button", { "aria-label": `One less ${i.name}`, onclick: set(i.quantity - 1) }, "−"),
              h("span", {}, String(i.quantity)),
              h("button", { "aria-label": `One more ${i.name}`, onclick: set(i.quantity + 1) }, "+")),
      ),
    );
  }

  // ---- group orders

  friendsView() {
    if (!this.group) {
      return h("div", { class: "friends" }, h("p", { class: "soft" }, "Eating together? Friends can add their own dishes, and everyone's allergies are respected."),
        h("button", { class: "btn quiet", onclick: action(() => this.startGroup()) }, "Order with friends"));
    }
    return h("div", { class: "friends" }, h("strong", {}, "Send this link to your friends"),
      h("div", { class: "copy" }, h("input", { value: this.group.url, readonly: true, "aria-label": "Group order link", onfocus: (e) => e.target.select() }),
        h("button", { class: "btn", onclick: () => copy(this.group.url) }, "Copy")),
      h("p", { class: "soft" }, "Their dishes show up on this bill. Only you can place the order."));
  }

  async startGroup() {
    this.group = await api("POST", "/groups");
    this.poll = setInterval(() => this.refresh().catch(() => {}), 4000);
    await this.refresh();
  }

  stopGroup() {
    clearInterval(this.poll);
    this.group = null;
  }

  // ---- the order after it is placed

  track(order) {
    this.stopGroup();
    this.stopTracking();
    this.friends = null;
    this.tracking = new EventSource(`/api/orders/${order.order_id}/events`);
    this.tracking.addEventListener("status", (e) => {
      const latest = JSON.parse(e.data);
      this.showOrder(latest);
      this.onOrderUpdate(latest);
      if (["DELIVERED", "CANCELLED"].includes(latest.status)) this.tracking?.close();
    });
    this.showOrder(order);
  }

  stopTracking() {
    this.tracking?.close();
    this.tracking = null;
  }

  showOrder(order) {
    const reached = Object.fromEntries(order.history.map((x) => [x.status, x.at]));
    const key = order.order_id + order.status;
    const stamp = h("span", { class: `stamp${order.status === "CANCELLED" ? " bad" : ""}${key !== this.stamped ? " fresh" : ""}` }, stageName(order.status));
    this.stamped = key;
    this.draw(
      `${stageName(order.status)}: ${order.restaurant_name}`,
      h("header", {}, h("h2", {}, order.restaurant_name), h("p", { class: "soft" }, `Ordered at ${clock(order.placed_at)}`)),
      h("div", { class: "dash" }),
      h("ul", { class: "lines" }, order.items.map((i) => h("li", {}, h("span", { class: "money" }, String(i.quantity)), h("span", {}, i.name, i.added_by ? h("span", { class: "soft" }, ` for ${i.added_by}`) : ""), h("span", { class: "money" }, rupees(i.unit_price * i.quantity))))),
      h("div", { class: "dash" }),
      h("div", { class: "row between" }, h("strong", {}, "Total"), h("span", { class: "total money" }, rupees(order.total))),
      h("ol", { class: "stages" }, Object.entries(STAGES).map(([id, name]) => h("li", { class: reached[id] ? "done" : "" }, name, h("span", { class: "money soft" }, reached[id] ? clock(reached[id]) : "")))),
      h("p", { class: "soft" }, `To ${order.address}. The kitchen and rider are simulated, so a delivery takes about five minutes.`),
      order.can_cancel && h("button", { class: "btn quiet", onclick: action(async () => { await api("POST", `/orders/${order.order_id}/cancel`); }) }, "Cancel order"),
      stamp,
    );
  }
}
