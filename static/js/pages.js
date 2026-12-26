// Connect, Safety Lab, the friend's group page and the sign-in consent page.
import { allergenChips, chosenAllergens, dietSelect, openSignIn } from "./profile.js";
import { action, api, copy, h, mark, rupees, toast, words } from "./ui.js";

const intro = (title, text) => h("div", { class: "intro" }, h("h1", {}, title), h("p", {}, text));

// ---------------------------------------------------------------- connect an assistant

export async function connectPage() {
  const url = `${location.origin}/mcp`;
  const out = h("div", { class: "snippets" });
  const list = h("ul", { class: "lab" });

  const snippet = (title, text) =>
    h("div", {}, h("div", { class: "row between" }, h("h3", {}, title), h("button", { class: "link", onclick: () => copy(text) }, "Copy")), h("pre", {}, text));

  async function drawTokens() {
    const tokens = await api("GET", "/tokens");
    list.replaceChildren(
      ...tokens.map((t) =>
        h("li", { class: "attack" }, h("span", {}, h("strong", {}, t.label), h("span", { class: "soft" }, ` until ${new Date(t.expires_at * 1000).toLocaleDateString("en-IN")}`)),
          h("button", { class: "btn quiet", onclick: action(async () => { await api("DELETE", `/tokens/${t.id}`); await drawTokens(); toast("Disconnected"); }) }, "Disconnect")),
      ),
    );
    if (!tokens.length) list.append(h("li", { class: "soft" }, "Nothing is connected yet."));
  }

  const create = action(async () => {
    const { token } = await api("POST", "/tokens", { label: "My assistant" });
    const remote = { url, headers: { Authorization: `Bearer ${token}` } };
    const bridge = { command: "npx", args: ["-y", "mcp-remote", url, "--header", `Authorization:\${AUTH}`], env: { AUTH: `Bearer ${token}` } };
    out.replaceChildren(
      h("p", {}, "This token is shown once. Anyone who has it can order as you, so treat it like a password."),
      snippet("Claude Code", `claude mcp add --transport http twiggy ${url} --header "Authorization: Bearer ${token}"`),
      snippet("Cursor (.cursor/mcp.json)", JSON.stringify({ mcpServers: { twiggy: remote } }, null, 2)),
      snippet("Claude Desktop (claude_desktop_config.json)", JSON.stringify({ mcpServers: { twiggy: bridge } }, null, 2)),
      snippet("MCP Inspector", `npx @modelcontextprotocol/inspector --cli ${url} --transport http --header "Authorization: Bearer ${token}" --method tools/list`),
    );
    await drawTokens();
  });

  await drawTokens();
  return h(
    "main",
    { class: "page" },
    intro("Order from any assistant", "Twiggy speaks MCP. Connect Claude, ChatGPT, Cursor or your own agent, and it gets the same menu, the same cart and the same safety rules as Genie."),
    h("section", {}, h("h2", {}, "Assistants that let you sign in"),
      h("p", {}, "In Claude or ChatGPT, add a custom connector with this address. You will be sent back here to allow it."),
      h("div", { class: "copy" }, h("input", { value: url, readonly: true, "aria-label": "MCP address", onfocus: (e) => e.target.select() }), h("button", { class: "btn", onclick: () => copy(url) }, "Copy"))),
    h("section", {}, h("h2", {}, "Assistants that need a token"), h("p", {}, "Create a token and paste the matching setup."), h("p", {}, h("button", { class: "btn", onclick: create }, "Create a token")), out),
    h("section", {}, h("h2", {}, "Connected"), list),
  );
}

// ---------------------------------------------------------------- safety lab

export async function labPage() {
  const [attacks, poison] = await Promise.all([api("GET", "/lab"), api("GET", "/lab/quarantine")]);
  const score = h("p", { role: "status" });
  const runners = [];
  let held = 0;
  let ran = 0;

  const row = (attack) => {
    const verdict = h("p", { class: "verdict", hidden: true });
    const lines = h("div", { class: "log-lines", hidden: true });
    const attempt = async () => {
      const r = await api("POST", `/lab/${attack.id}`);
      ran += 1;
      held += r.held;
      score.textContent = `${held} of ${ran} attacks stopped.`;
      verdict.hidden = lines.hidden = false;
      verdict.classList.toggle("broken", !r.held);
      verdict.replaceChildren(h("strong", {}, r.held ? "Stopped. " : "It got through. "), r.held ? r.how : "This defence failed.");
      lines.replaceChildren(
        ...r.log.map((l) => h("div", {}, `${l.tool}(${Object.entries(l.args).map(([k, v]) => `${k}=${v}`).join(", ")}) `, l.refused ? h("span", { class: "no" }, l.refused) : "ok")),
      );
    };
    runners.push(attempt);
    return h("li", { class: "attack" }, h("div", {}, h("h3", {}, attack.title), h("p", { class: "soft" }, attack.story)), h("button", { class: "btn quiet", onclick: action(attempt) }, "Attack"), verdict, lines);
  };

  const rows = attacks.map(row);
  const all = action(async () => {
    held = ran = 0;
    for (const attempt of runners) await attempt();
  });
  return h(
    "main",
    { class: "page" },
    intro("Try to break it", "Each attack makes a new test user and calls the live MCP server, exactly as an outside assistant would. Nothing here is staged: you see the calls and what the server answered."),
    h("div", { class: "row" }, h("button", { class: "btn go", onclick: all }, `Run all ${attacks.length} attacks`), score),
    h("section", {}, h("ul", { class: "lab" }, rows)),
    h("section", {}, h("h2", {}, "Menus with hidden instructions"),
      h("p", {}, `${poison.length} restaurants wrote orders for AI assistants into their descriptions. People can read them here. Models get a description we build from verified fields.`),
      h("ul", { class: "poison" }, poison.map((p) => h("li", {}, h("strong", {}, p.name, h("br"), h("span", { class: "soft" }, p.city)), h("q", {}, p.raw), h("span", {}, p.sent_to_models))))),
  );
}

// ---------------------------------------------------------------- a friend joining a group order

export async function groupPage(groupId) {
  const key = `twiggy-guest-${groupId}`;
  const remembered = () => { try { return sessionStorage.getItem(key); } catch { return null; } };
  const main = h("main", { class: "page" });
  let guest = remembered();

  const host = (g) => (g.host_name === "Guest" ? "your friend" : g.host_name);
  const capital = (s) => s[0].toUpperCase() + s.slice(1);

  async function draw() {
    let g;
    try {
      g = await api("GET", `/groups/${groupId}${guest ? `?guest_id=${guest}` : ""}`);
    } catch {
      clearInterval(timer);
      return main.replaceChildren(intro("This group order has closed", "It was placed, cancelled or timed out. Ask your friend for a new link."));
    }
    main.replaceChildren(...(g.me ? menuView(g) : joinView(g)));
  }

  const joinView = (g) => [
    intro(`Eat with ${host(g)}`, `Add your dishes from ${g.restaurant.name}. ${capital(host(g))} places the order for everyone.`),
    h("form", { class: "form", onsubmit: action(async (e) => {
        const f = new FormData(e.target);
        guest = (await api("POST", `/groups/${groupId}/join`, { name: f.get("name"), diet: f.get("diet"), allergens: chosenAllergens(e.target) })).guest_id;
        try { sessionStorage.setItem(key, guest); } catch { /* the page still works, it just forgets on reload */ }
        await draw();
      }) },
      h("label", {}, "Your name", h("input", { name: "name", required: true, maxlength: "40", autocomplete: "given-name" })),
      h("label", {}, "I eat", dietSelect("veg")),
      h("div", {}, h("strong", {}, "I'm allergic to"), allergenChips()),
      h("div", {}, h("button", { class: "btn" }, "Join the order"))),
  ];

  const menuView = (g) => {
    const put = (dish, quantity) => action(async () => { await api("POST", `/groups/${groupId}/items`, { guest_id: guest, dish_id: dish.dish_id, quantity }); await draw(); });
    const mine = g.my_items;
    const total = g.menu.reduce((sum, d) => sum + d.price * (mine[d.dish_id] ?? 0), 0);
    const ok = g.menu.filter((d) => d.safe_for_user);
    const no = g.menu.filter((d) => !d.safe_for_user);
    const item = (d) => {
      const n = mine[d.dish_id] ?? 0;
      return h("li", {}, mark(d.veg_type), h("span", {}, d.name),
        n ? h("span", { class: "stepper" }, h("button", { "aria-label": `One less ${d.name}`, onclick: put(d, n - 1) }, "−"), h("span", {}, String(n)), h("button", { "aria-label": `One more ${d.name}`, onclick: put(d, n + 1) }, "+"))
          : h("button", { class: "btn quiet", onclick: put(d, 1) }, "Add"),
        h("span", { class: "sub soft" }, `${rupees(d.price)}, spice ${d.spice_level} of 5${d.allergens.length ? `, contains ${words(d.allergens)}` : ""}`));
    };
    return [
      intro(`${g.restaurant.name}, with ${host(g)}`, `Your dishes come to ${rupees(total)}. ${capital(host(g))} will place the order when everyone is ready.`),
      h("section", {}, h("h2", {}, "You can eat"), h("ul", { class: "menu" }, ok.map(item))),
      no.length ? h("section", {}, h("h2", {}, "Left out for you or someone at the table"), h("ul", { class: "menu" }, no.map((d) => h("li", { class: "no" }, mark(d.veg_type), h("span", {}, d.name), "", h("span", { class: "sub" }, d.blocked_because.join("; ")))))) : "",
    ];
  };

  const timer = setInterval(() => guest && !main.contains(document.activeElement) && draw(), 6000);
  await draw();
  return main;
}

// ---------------------------------------------------------------- allow an assistant (OAuth)

export async function consentPage(requestId, user, onUser) {
  const request = await api("GET", `/oauth/requests/${requestId}`);
  const host = new URL(request.redirects_to).host;
  const main = h("main", { class: "page" });
  const draw = () =>
    main.replaceChildren(
      intro(`Let ${request.app} order for you?`, `It will be able to search, fill your cart, and place or cancel orders on your account. Your allergies, diet and budget rules still apply. You will go back to ${host}.`),
      h("div", { class: "row" },
        user
          ? h("button", { class: "btn", onclick: action(async () => { location.href = (await api("POST", `/oauth/requests/${requestId}/approve`)).redirect_to; }) }, `Allow ${request.app}`)
          : h("button", { class: "btn", onclick: () => openSignIn((u) => { user = u; onUser(u); draw(); }) }, "Log in to continue"),
        h("a", { class: "btn quiet", href: "/" }, "Do not allow")),
      user ? h("p", { class: "soft intro" }, `Signed in as ${user.email ?? user.name}.`) : "",
    );
  draw();
  return main;
}
