// The page a friend sees from a shared link. No account needed.
"use strict";
const code = location.pathname.split("/").pop();

async function call(path = "", body) {
  const response = await fetch(`/api/groups/${encodeURIComponent(code)}${path}`, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.message || "That did not work. Try again."), { closed: data.error === "GROUP_CLOSED" });
  return data;
}

function showCart(group) {
  $("cart").replaceChildren(el("ul", { className: "lines" }, ...group.items.map((item) => el("li", {}, plate(item.name),
    el("div", {}, el("p", {}, item.name), item.added_by ? el("p", { className: "facts" }, `Added by ${item.added_by}`) : null),
    el("span", { className: "price" }, `× ${item.quantity}`)))),
  el("div", { className: "total" }, el("span", {}, "Total"), el("span", { className: "price" }, `₹${group.total}`)));
}

function showMenu(group) {
  const mine = [...document.querySelectorAll("[name=allergens]:checked")].map((box) => box.value);
  const add = async (dish) => {
    const form = $("friend");
    if (!form.reportValidity()) return;
    try {
      showCart(await call("/items", { name: form.elements.name.value, dish_id: dish.dish_id, allergens: mine }));
      toast(`Added ${dish.name}`);
    } catch (problem) { toast(problem.message); if (problem.closed) close(problem.message); }
  };
  const safe = group.menu.filter((dish) => !dish.allergens.some((a) => mine.includes(a)));
  $("menu-grid").replaceChildren(...safe.map((dish) => dishCard(dish, add)));
}

function close(message) {
  $("title").textContent = "This group order is closed";
  $("intro").textContent = message;
  $("group-body").hidden = true;
}

call().then((group) => {
  $("title").textContent = `Add to ${group.host}'s order`;
  $("intro").textContent = `From ${group.restaurant_name}. ${group.host} will review and place it.`;
  $("group-body").hidden = false;
  addAllergenChoices(document.querySelector(".allergens"), () => showMenu(group));
  showCart(group);
  showMenu(group);
  setInterval(() => { if (!document.hidden) call().then(showCart).catch((p) => { if (p.closed) close(p.message); }); }, 15000);
}).catch((problem) => close(problem.message));
