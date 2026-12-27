// The Genie page: landing demo, accounts, chat, cart and live order tracking.
// Plain JavaScript with no build step. Shared helpers are in shared.js.
"use strict";

const STATUS_TEXT = { PLACED: "Order placed", ACCEPTED: "Restaurant accepted", PREPARING: "Being cooked", OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered", CANCELLED: "Cancelled" };
const STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const STARTERS = ["Something spicy under ₹300", "A light lunch", "Kuch meetha chahiye", "Surprise me"];
let profile = null, signingUp = true, busy = false, awaitingYes = false, live = null;

async function api(path, method = "GET", body) {
  const response = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body) });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg.replace("Value error, ", "")).join(" ") : data.detail;
    throw Object.assign(new Error(data.message || detail || "Something went wrong. Try again."), { status: response.status, code: data.error });
  }
  return data;
}

// --- Profile form (used for sign up and for editing) ---

function buildProfileFields(target) {
  target.append($("profile-fields").content.cloneNode(true));
  addAllergenChoices(target.querySelector(".allergens"));
  target.querySelector(".locate").onclick = (event) => {
    const button = event.target;
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => { target.querySelector("[name=lat]").value = coords.latitude; target.querySelector("[name=lng]").value = coords.longitude; button.textContent = "Location added"; },
      () => { button.textContent = "Location is blocked. The city centre will be used."; });
  };
  target.querySelector("[name=city]").onchange = () => { target.querySelector("[name=lat]").value = target.querySelector("[name=lng]").value = ""; };
}

function readProfile(form) {
  const data = new FormData(form), number = (name) => (data.get(name) ? Number(data.get(name)) : null);
  const extra = (profile?.allergens || []).filter((a) => !(a in ALLERGENS)); // keep ones without a checkbox
  return { diet: data.get("diet"), allergens: [...data.getAll("allergens"), ...extra], city: data.get("city"), address: data.get("address"), lat: number("lat"), lng: number("lng"), budget: Number(data.get("budget")) };
}

function setSigningUp(value) {
  signingUp = value;
  document.querySelectorAll(".signup-only").forEach((node) => { node.hidden = !value; });
  // Hidden required fields would silently block the login form.
  $("signup-profile").querySelectorAll("input, select").forEach((node) => { node.disabled = !value; });
  $("auth-form").elements.name.required = value;
  $("auth-title").textContent = value ? "Create your account" : "Log in";
  $("auth-submit").textContent = value ? "Create account" : "Log in";
  $("auth-switch").textContent = value ? "I already have an account" : "Create a new account";
}

document.querySelectorAll("[data-auth]").forEach((button) => { button.onclick = () => { setSigningUp(button.dataset.auth === "signup"); $("auth-dialog").showModal(); }; });
$("guest").onclick = async () => {
  try { profile = await api("/api/auth/guest", "POST"); await start(); }
  catch (problem) { $("guest-error").textContent = problem.message; }
};

$("auth-switch").onclick = () => setSigningUp(!signingUp);

$("auth-form").onsubmit = async (event) => {
  event.preventDefault();
  const form = event.target, error = form.querySelector(".error");
  const login = { email: form.elements.email.value, password: form.elements.password.value };
  error.textContent = "";
  $("auth-submit").disabled = true;
  try {
    profile = signingUp ? await api("/api/auth/signup", "POST", { ...readProfile(form), ...login, name: form.elements.name.value })
                        : await api("/api/auth/login", "POST", login);
    $("auth-dialog").close();
    await start();
  } catch (problem) { error.textContent = problem.message; }
  $("auth-submit").disabled = false;
};

function openProfile() {
  const form = $("profile-form");
  for (const name of ["diet", "city", "address", "budget", "lat", "lng"]) form.elements[name].value = profile[name];
  form.querySelectorAll("[name=allergens]").forEach((box) => { box.checked = profile.allergens.includes(box.value); });
  $("profile-dialog").showModal();
}

$("profile-form").onsubmit = async (event) => {
  event.preventDefault();
  const error = event.target.querySelector(".error");
  error.textContent = "";
  try {
    profile = await api("/api/me", "PUT", readProfile(event.target));
    $("profile-dialog").close();
    renderCart(await api("/api/cart"));
    if (document.querySelector(".empty")) showEmpty();
    toast("Profile saved");
  } catch (problem) { error.textContent = problem.message; }
};

document.querySelectorAll("[data-close]").forEach((button) => { button.onclick = () => button.closest("dialog").close(); });

const ACTIONS = {
  profile: openProfile, connect: openConnect, "new-chat": newChat,
  logout: async () => { await api("/api/auth/logout", "POST"); location.reload(); },
};
document.querySelectorAll("[data-do]").forEach((button) => { button.onclick = () => { $("menu").hidePopover(); ACTIONS[button.dataset.do](); }; });

// --- Cart and orders ---

/** The bar at the bottom of a phone screen: the cart if there is one, otherwise the live order. */
const barText = { cart: null, order: null };
function updateBar() {
  const text = barText.cart || barText.order;
  $("cart-bar").hidden = !text;
  if (text) $("cart-bar").replaceChildren(...text.map((part) => el("span", {}, part)));
}

async function setQuantity(item, quantity) {
  try { awaitingYes = false; retirePreviews(); renderCart(await api("/api/cart/items", "POST", { dish_id: item.dish_id, quantity, mode: "set" })); }
  catch (problem) { toast(problem.message); }
}

/** Add from a dish card. If the cart belongs to another restaurant, ask before emptying it. */
async function addDish(dish, replace = false) {
  try {
    const cart = await api("/api/cart/items", "POST", { dish_id: dish.dish_id, replace_cart: replace });
    awaitingYes = false;
    retirePreviews();
    renderCart(cart);
    toast(`Added ${dish.name}`);
  } catch (problem) {
    if (problem.code !== "CART_HAS_OTHER_RESTAURANT") { toast(problem.message); return; }
    $("replace-text").textContent = `One order comes from one restaurant. Your cart will be emptied, then ${dish.name} will be added.`;
    $("replace-yes").onclick = () => { $("replace-dialog").close(); addDish(dish, true); };
    $("replace-dialog").showModal();
  }
}

function renderCart(cart) {
  const box = $("cart"), count = cart.items.reduce((sum, item) => sum + item.quantity, 0);
  barText.cart = count ? [`${count} ${count === 1 ? "item" : "items"}, ₹${cart.total}`, awaitingYes ? "Confirm order" : "View cart"] : null;
  updateBar();
  if (!count) {
    box.replaceChildren(el("p", { className: "facts" }, "Dishes you choose will appear here."));
    return;
  }
  const lines = el("ul", { className: "lines" });
  for (const item of cart.items) {
    const step = (label, sign, quantity) => {
      const button = el("button", { type: "button", onclick: () => setQuantity(item, quantity) }, sign);
      button.setAttribute("aria-label", `${label} ${item.name}`);
      return button;
    };
    lines.append(el("li", {}, plate(item.name),
      el("div", {}, el("p", {}, vegMark(item.veg_type), item.name),
        item.added_by ? el("p", { className: "facts" }, `Added by ${item.added_by}`) : null,
        el("div", { className: "stepper" }, step("One less", "−", item.quantity - 1), el("span", {}, String(item.quantity)), step("One more", "+", item.quantity + 1))),
      el("span", { className: "price" }, `₹${item.line_total}`)));
  }
  box.replaceChildren(el("p", { className: "facts" }, cart.restaurant_name), lines,
    el("div", { className: "total" }, el("span", {}, "Total"), el("span", { className: "price" }, `₹${cart.total}`)),
    el("p", { className: "facts" }, `About ${cart.eta_minutes} minutes to ${profile.address}. Delivery is free.`),
    ...(cart.over_budget ? [el("p", { className: "notice" }, `This is above your usual ₹${cart.budget}.`)] : []),
    el("div", { className: "stack buttons" },
      awaitingYes ? el("button", { className: "primary large", onclick: () => send("yes") }, "Yes, place this order")
                  : el("button", { className: "primary large", onclick: () => send("review my order") }, "Review order"),
      el("button", { onclick: shareGroup }, "Order with friends")));
}

/** Live tracking: the plate travels along the line as the order moves. */
function renderOrder(order) {
  const box = $("order"), step = STEPS.indexOf(order.status), last = order.timeline.at(-1);
  box.hidden = false;
  barText.order = [STATUS_TEXT[order.status], "Track order"];
  updateBar();
  let track = box.querySelector(".track");
  if (box.dataset.id !== order.order_id || !track) { // build once, then only move the plate, so it animates
    track = el("div", { className: "track" }, el("div", { className: "travelled" }), ...STEPS.map(() => el("i")), plate(order.items[0].name));
    box.dataset.id = order.order_id;
    box.replaceChildren(el("h2", {}), track, el("p", { className: "facts" }), el("div", { className: "row spread" }, el("span", { className: "facts" }, `${order.restaurant_name}, ₹${order.total}`), el("span", {})));
    void track.offsetWidth;
  }
  const time = new Date(last.at * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  box.querySelector("h2").textContent = STATUS_TEXT[order.status];
  box.querySelector(":scope > .facts").textContent = `Since ${time}. Order ${order.order_id}`;
  track.hidden = step < 0;
  track.style.setProperty("--progress", Math.max(step, 0) / (STEPS.length - 1));
  track.querySelectorAll("i").forEach((dot, i) => dot.classList.toggle("done", i <= step));
  box.querySelector(".row").lastChild.replaceChildren(...(order.can_cancel ? [el("button", { onclick: async () => {
    try { renderOrder(await api(`/api/orders/${order.order_id}/cancel`, "POST")); } catch (problem) { toast(problem.message); }
  } }, "Cancel order")] : []));
}

$("cart-bar").onclick = () => document.body.classList.add("show-side");
$("close-side").onclick = () => document.body.classList.remove("show-side");

function connectLive() {
  live?.close();
  live = new EventSource("/api/events"); // reconnects by itself
  live.onmessage = async ({ data }) => {
    const event = JSON.parse(data);
    if (event.type === "cart" && !busy) { awaitingYes = false; retirePreviews(); renderCart(event.data); }
    if (event.type === "order") {
      renderOrder(await api(`/api/orders/${event.data.order_id}`));
      if (event.data.status !== "PLACED") addMessage("update", `Order ${event.data.order_id}: ${STATUS_TEXT[event.data.status].toLowerCase()}.`);
    }
  };
}

async function shareGroup() {
  try {
    const { path } = await api("/api/groups", "POST");
    $("group-link").value = location.origin + path;
    $("group-status").textContent = "";
    $("group-dialog").showModal();
  } catch (problem) { toast(problem.message); }
}
async function copy(field, status) {
  try { await navigator.clipboard.writeText(field.value); status.textContent = "Copied."; }
  catch { field.select(); status.textContent = "Press Ctrl+C to copy."; }
}
$("copy-group").onclick = () => copy($("group-link"), $("group-status"));

// --- Connect an assistant ---

function showToken(token) {
  const url = `${location.origin}/mcp`;
  $("mcp-url").value = url;
  $("mcp-token").value = token;
  $("mcp-config").value = JSON.stringify({ mcpServers: { twiggy: { url, headers: { Authorization: `Bearer ${token}` } } } }, null, 2);
}
async function openConnect() {
  showToken((await api("/api/me/mcp-token", "POST")).token);
  $("connect-status").textContent = "";
  $("connect-dialog").showModal();
}
$("copy-config").onclick = () => copy($("mcp-config"), $("connect-status"));
$("revoke").onclick = async () => {
  await api("/api/me/revoke-tokens", "POST");
  showToken((await api("/api/me/mcp-token", "POST")).token);
  connectLive();
  $("connect-status").textContent = "Old tokens no longer work. This is your new one.";
};

// --- Chat ---

function addMessage(kind, text) {
  document.querySelector(".empty")?.remove();
  const node = el("div", { className: `message ${kind}` }, text);
  $("messages").append(node);
  scrollDown();
  return node;
}
const scrollDown = () => { $("messages").scrollTop = $("messages").scrollHeight; };

/** The first screen: a greeting, dishes that suit the time of day, and things to say. */
async function showEmpty() {
  const name = profile.name === "Guest" ? "" : `, ${profile.name.split(" ")[0]}`;
  const picks = el("div", { className: "dishes" }), starters = el("div", { className: "row starters" });
  const intro = el("p", { className: "lead" }, "Say a dish, a taste, a price or a time.");
  $("messages").replaceChildren(el("div", { className: "empty" }, el("h1", {}, `What do you feel like${name}?`), intro, starters, picks));
  for (const text of STARTERS) starters.append(el("button", { type: "button", onclick: () => send(text) }, text));
  const data = await api("/api/suggestions").catch(() => null);
  if (!data) return;
  if (data.usual.length) starters.prepend(el("button", { type: "button", onclick: () => send("my usual please") }, `Your usual ${baseName(data.usual[0].name)}`));
  picks.before(el("h2", {}, { breakfast: "Good for breakfast", lunch: "Good for lunch", dinner: "Good for dinner" }[data.day_part] || `Good for a ${data.day_part}`));
  picks.append(...data.dishes.map((dish) => dishCard(dish, addDish)));
}

function showDishes(dishes) {
  $("messages").append(el("div", { className: "dishes" }, ...dishes.map((dish) => dishCard(dish, addDish))));
}

function showPreview(preview) {
  $("messages").append(el("div", { className: "card preview" },
    el("div", { className: "plates" }, ...preview.items.slice(0, 4).map((item) => plate(item.name))),
    el("p", { className: "total" }, el("span", { className: "price" }, `₹${preview.total}`), el("span", { className: "facts" }, `about ${preview.eta_minutes} min`)),
    el("div", { className: "row" }, el("button", { className: "primary", onclick: () => send("yes") }, "Yes, place this order"),
      el("button", { onclick: () => $("chat-input").focus() }, "Change something"))));
}

/** An old preview must not look like it can still be confirmed. */
function retirePreviews() { document.querySelectorAll(".preview").forEach((node) => node.remove()); }

/** The tool trace: a line that opens to show each MCP call. */
function addTrace() {
  const summary = el("summary", { className: "working" }, "Looking through the menus"), list = el("ol"), box = el("details", { className: "trace" }, summary, list);
  $("messages").append(box);
  let count = 0;
  return {
    add(event) {
      count += 1;
      summary.textContent = `${event.name}: ${event.summary}`;
      const line = el("li", { className: event.ok ? "" : "failed" }, el("strong", {}, event.name), ` ${event.summary} (${event.ms} ms)`);
      if (Object.keys(event.args).length) line.append(el("code", {}, JSON.stringify(event.args)));
      list.append(line);
      scrollDown();
    },
    finish(done) {
      summary.classList.remove("working");
      if (!count) { box.remove(); return; }
      const by = { rules: "backup rules", code: "app rules" }[done.engine] || done.engine;
      summary.textContent = `${count} tool ${count === 1 ? "call" : "calls"} in ${(done.ms / 1000).toFixed(1)} s, by ${by}`;
    },
  };
}

async function send(text) {
  if (busy || !text.trim()) return;
  busy = true;
  $("send").disabled = true;
  $("chat-input").value = "";
  document.body.classList.remove("show-side");
  retirePreviews();
  addMessage("user", text);
  const trace = addTrace(), reply = addMessage("genie", "");
  let cart = null, preview = null, options = null;
  try {
    const response = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text }) });
    if (response.status === 401) { location.reload(); return; }
    if (!response.ok) throw new Error();
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const parts = buffer.split("\n\n");
      buffer = parts.pop(); // the last part may be incomplete
      for (const part of parts) {
        if (!part.startsWith("data:")) continue;
        const event = JSON.parse(part.slice(5));
        if (event.type === "text") reply.textContent += event.text;
        if (event.type === "replace_text") reply.textContent = event.text;
        if (event.type === "tool") trace.add(event);
        if (event.type === "cart") { cart = event.cart; preview = null; }
        if (event.type === "preview") preview = event.preview;
        if (event.type === "options") options = event.dishes;
        if (event.type === "order") renderOrder(event.order);
        if (event.type === "done") { awaitingYes = event.awaiting_yes; trace.finish(event); }
      }
      scrollDown();
    }
    if (preview && awaitingYes) showPreview(preview);
    else if (options) showDishes(options);
    scrollDown();
    speak(reply.textContent);
  } catch {
    reply.textContent = "The connection dropped. Check your cart and orders, then try again.";
  }
  busy = false;
  $("send").disabled = false;
  renderCart(await api("/api/cart").catch(() => cart || { items: [] }));
}

$("chat-form").onsubmit = (event) => { event.preventDefault(); send($("chat-input").value); };
async function newChat() { await api("/api/chat/history", "DELETE"); awaitingYes = false; showEmpty(); renderCart(await api("/api/cart")); }

// --- Voice: built into the browser, so it needs no key ---

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let listening = null;
if (!Recognition) { $("mic").disabled = true; $("mic").title = "This browser cannot listen. Try Chrome or Edge."; }
$("mic").onclick = () => {
  if (listening) { listening.stop(); return; }
  speechSynthesis?.cancel();
  listening = new Recognition();
  listening.lang = $("voice-language").value;
  listening.interimResults = true;
  listening.onresult = ({ results }) => {
    const last = results[results.length - 1];
    $("chat-input").value = last[0].transcript;
    if (last.isFinal) { $("speak-replies").checked = true; send(last[0].transcript); }
  };
  listening.onerror = ({ error }) => { if (error === "not-allowed") addMessage("genie", "The microphone is blocked. Allow it in your browser settings, or type instead."); };
  listening.onend = () => { listening = null; $("mic").setAttribute("aria-pressed", "false"); $("chat-input").placeholder = "What do you feel like eating?"; };
  listening.start();
  $("mic").setAttribute("aria-pressed", "true");
  $("chat-input").placeholder = "Listening";
};
function speak(text) {
  if (!$("speak-replies").checked || !window.speechSynthesis) return;
  const words = new SpeechSynthesisUtterance(text.replaceAll("₹", "rupees "));
  words.lang = $("voice-language").value;
  speechSynthesis.speak(words);
}

// --- Landing page demo: plates that do not fit your choices fade away ---

const DEMO_FILTERS = { "Vegetarian": (d) => d.veg, "Spicy": (d) => d.spice >= 3, "No peanuts": (d) => !d.has.includes("peanut"), "No dairy": (d) => !d.has.includes("dairy"), "No gluten": (d) => !d.has.includes("gluten") };
const demoDish = (name, veg, spice, ...has) => ({ name, veg, spice, has });
const DEMO_DISHES = [ // facts from the dataset
  demoDish("Butter Chicken", false, 2, "dairy"), demoDish("Mysore Masala Dosa", true, 4), demoDish("Pani Puri", true, 3, "gluten"),
  demoDish("Veg Hakka Noodles", true, 2, "gluten", "soy"), demoDish("Prawn Curry", false, 4, "shellfish"), demoDish("Lemon Rice", true, 1, "peanut"),
  demoDish("Kadai Paneer", true, 3, "dairy"), demoDish("Hyderabadi Chicken Biryani", false, 4), demoDish("Quinoa Salad", true, 0, "tree_nut"),
  demoDish("Rasmalai", true, 0, "dairy", "tree_nut"), demoDish("Idli Sambar", true, 1), demoDish("Kung Pao Chicken", false, 4, "peanut", "soy")];

function buildDemo() {
  const table = $("demo-table");
  for (const dish of DEMO_DISHES) table.append(el("figure", {}, plate(dish.name), el("figcaption", {}, dish.name)));
  const update = () => {
    const chosen = [...$("demo-filters").querySelectorAll(":checked")].map((box) => DEMO_FILTERS[box.value]);
    let fits = 0;
    DEMO_DISHES.forEach((dish, i) => {
      const ok = chosen.every((test) => test(dish));
      fits += ok;
      table.children[i].classList.toggle("no", !ok);
    });
    $("demo-count").textContent = chosen.length ? `${fits} of ${DEMO_DISHES.length} dishes fit you` : "The live menu has 3,000 dishes from 120 restaurants";
  };
  for (const name of Object.keys(DEMO_FILTERS)) $("demo-filters").append(el("label", {}, el("input", { type: "checkbox", value: name, onchange: update }), el("span", {}, name)));
  update();
}

// --- Start ---

async function start() {
  $("welcome").hidden = true;
  $("app").hidden = false;
  const [history, cart, orders] = await Promise.all([api("/api/chat/history"), api("/api/cart"), api("/api/orders")]);
  $("account").textContent = profile.name.split(" ")[0];
  if (!history.length) showEmpty();
  for (const m of history) addMessage(m.role === "user" ? "user" : "genie", m.text);
  renderCart(cart);
  const recent = orders[0]; // an order that ended over 10 minutes ago is not news
  if (recent && (!["DELIVERED", "CANCELLED"].includes(recent.status) || Date.now() / 1000 - recent.timeline.at(-1).at < 600)) renderOrder(recent);
  connectLive();
}

buildProfileFields($("signup-profile"));
buildProfileFields($("edit-profile"));
setSigningUp(true);
api("/api/me").then((me) => { profile = me; return start(); }).catch(() => { $("welcome").hidden = false; });
buildDemo();
