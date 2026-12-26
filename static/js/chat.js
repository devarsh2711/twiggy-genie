import { stageName } from "./bill.js";
import { api, events, h, icon, rich, rupees, toast } from "./ui.js";
import { canListen, canSpeak, hush, listen, speak } from "./voice.js";

const TOOLS = {
  search_restaurants: "Searched", get_menu: "Read the menu", add_to_cart: "Added to cart", update_cart: "Changed the cart", view_cart: "Checked the cart",
  preview_order: "Prepared a preview", place_order: "Placed the order", track_order: "Checked the order", cancel_order: "Cancelled", get_usual: "Looked up your usual",
};

// The collapsible list of tool calls under each answer.
class Trace {
  constructor() {
    this.title = h("summary", {}, "Working");
    this.list = h("ul");
    this.el = h("details", { class: "trace" }, this.title, this.list);
    this.rows = {};
  }
  start({ id, tool, args }) {
    const what = Object.entries(args).map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(", ") : v}`).join(", ");
    this.rows[id] = { note: h("span"), time: h("span"), tool };
    this.rows[id].el = h("li", {}, h("span", {}, "•"), h("span", {}, h("strong", {}, TOOLS[tool] ?? tool), " ", this.rows[id].note, h("br"), h("code", {}, `${tool}(${what})`)), this.rows[id].time);
    this.list.append(this.rows[id].el);
  }
  end({ id, ok, ms, summary }) {
    const row = this.rows[id];
    row.note.textContent = ok ? summary : `Refused: ${summary}`;
    row.time.textContent = `${ms} ms`;
    row.el.classList.toggle("refused", !ok);
  }
  finish(engine) {
    const refused = this.el.querySelector(".refused");
    const n = Object.keys(this.rows).length;
    if (!n) return this.el.remove();
    const last = Object.values(this.rows).at(-1);
    const by = engine === "rules" ? " with built-in rules" : engine === "policy" ? "" : ` with ${engine}`;
    const outcome = this.askedAgain ? "stopped to ask you again" : refused ? "something was refused" : (TOOLS[last.tool] ?? last.tool).toLowerCase();
    this.title.textContent = `${n} step${n > 1 ? "s" : ""}${by}: ${outcome}`;
  }
}

export class Chat {
  constructor(user) {
    this.user = user;
    this.log = h("div", { class: "log", role: "log", "aria-live": "polite", "aria-label": "Chat with Genie" });
    this.input = h("input", { name: "message", placeholder: "What do you feel like eating?", "aria-label": "Message", autocomplete: "off", maxlength: "1000" });
    this.sendButton = h("button", { class: "icon", "aria-label": "Send" }, icon("send"));
    this.mic = canListen && h("button", { type: "button", class: "icon", "aria-label": "Speak your order", title: "Speak your order", onclick: () => this.toggleMic() }, icon("mic"));
    this.speaker = canSpeak && h("button", { type: "button", class: "icon", "aria-label": "Read answers aloud", title: "Read answers aloud", "aria-pressed": "false", onclick: () => this.toggleSpeaker() }, icon("speaker"));
    const form = h("form", { onsubmit: (e) => { e.preventDefault(); this.send(this.input.value); } }, this.mic, this.input, this.speaker, this.sendButton);
    this.el = h("section", { class: "chat" }, this.log, h("div", { class: "composer" }, form));
  }

  async load() {
    const { messages } = await api("GET", "/chat");
    if (!messages.length) return this.welcome();
    for (const m of messages) m.role === "user" ? this.addSaid(m.content) : this.log.append(h("div", { class: "answer" }, h("p", { class: "text" }, rich(m.content))));
    this.log.append(h("div", {}, h("button", { class: "link", onclick: () => this.reset() }, "Start a new chat")));
    this.scroll();
  }

  async welcome() {
    const { title, ideas } = await api("GET", "/suggestions");
    this.log.append(
      h("div", { class: "ideas" }, h("h1", {}, this.user.name === "Guest" ? title : `${title}, ${this.user.name}`),
        h("p", {}, "Tell me what you feel like. I know your diet and allergies, and I only order when you say yes."),
        h("ul", {}, ideas.map((idea) => h("li", {}, h("button", { class: "btn quiet", onclick: () => this.send(idea) }, idea))))),
    );
  }

  async reset() {
    await api("DELETE", "/chat");
    this.log.replaceChildren();
    this.onCart({ items: [] });
    await this.welcome();
  }

  addSaid(text) {
    this.log.append(h("div", { class: "said" }, h("p", {}, text)));
  }

  scroll() {
    this.log.scrollTop = this.log.scrollHeight;
  }

  async send(message) {
    message = message.trim();
    if (!message || this.busy) return;
    this.busy = this.sendButton.disabled = true;
    this.input.value = "";
    hush();
    this.log.querySelectorAll(".choice button").forEach((b) => (b.disabled = true)); // only the newest preview counts
    this.addSaid(message);
    const trace = new Trace();
    const text = h("p", { class: "text thinking" });
    const answer = h("div", { class: "answer" }, trace.el, text);
    this.log.append(answer);
    this.scroll();
    let reply = "";
    try {
      const response = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message }) });
      if (response.status === 401) return location.reload();
      if (!response.ok) throw new Error((await response.json()).error?.message ?? "Genie could not answer");
      for await (const { event, data } of events(response)) {
        if (event === "tool_start") trace.start(data);
        else if (event === "tool_end") trace.end(data);
        else if (event === "cart") this.onCart(data);
        else if (event === "preview") { this.onCart(data.cart); answer.append(this.preview(data)); }
        else if (event === "ask_again") { trace.askedAgain = true; answer.append(this.choice(`Yes, order for ${rupees(data.total)}`)); }
        else if (event === "order") this.onOrder(data);
        else if (event === "done") trace.finish(data.engine);
        else if (event === "text" || event === "error") {
          reply += event === "text" ? data.text : data.message;
          text.classList.remove("thinking");
          text.replaceChildren(...rich(reply));
        }
        this.scroll();
      }
      if (this.speaking && reply) speak(reply);
    } catch (error) {
      reply = `${error.message || "The connection dropped"}. Check your bill before trying again.`;
      text.replaceChildren(reply);
    } finally {
      text.classList.remove("thinking");
      this.busy = this.sendButton.disabled = false;
      if (matchMedia("(hover: hover)").matches) this.input.focus();
    }
  }

  preview(p) {
    return h(
      "div",
      { class: "preview" },
      h("h3", {}, "Checked before you order"),
      h("ul", { class: "checks" }, p.safety_checks.map((c) => h("li", {}, icon("tick"), h("span", {}, c.check), h("span", { class: "soft" }, c.detail)))),
      p.warnings.map((w) => h("p", { class: "warn" }, w)),
      this.choice(`Yes, order for ${rupees(p.total)}`),
    );
  }

  choice(label) {
    return h("div", { class: "row choice" }, h("button", { class: "btn go", onclick: () => this.send("yes") }, label), h("button", { class: "btn quiet", onclick: () => this.send("no") }, "Not yet"));
  }

  // Live order updates arrive in the chat as well as on the bill.
  orderUpdate(order) {
    if (order.status === "PLACED") return;
    const news = {
      ACCEPTED: `${order.restaurant_name} accepted your order.`,
      PREPARING: "Your food is being cooked. It can no longer be cancelled.",
      OUT_FOR_DELIVERY: "Your order is on the way.",
      DELIVERED: "Delivered. Enjoy your meal!",
      CANCELLED: "Your order was cancelled.",
    }[order.status];
    this.log.append(h("div", { class: "answer" }, h("p", { class: "text" }, h("strong", {}, `${stageName(order.status)}. `), news)));
    this.scroll();
    if (this.speaking) speak(news);
  }

  toggleSpeaker() {
    this.speaking = !this.speaking;
    this.speaker.setAttribute("aria-pressed", String(this.speaking));
    if (!this.speaking) hush();
  }

  async toggleMic() {
    if (this.listening) return this.listening.stop();
    hush();
    try {
      this.listening = listen((heard) => (this.input.value = heard));
      this.mic.classList.add("live");
      const heard = await this.listening.done;
      if (heard) this.send(heard);
    } catch (error) {
      toast(error.message);
    } finally {
      this.listening = null;
      this.mic.classList.remove("live");
    }
  }
}
