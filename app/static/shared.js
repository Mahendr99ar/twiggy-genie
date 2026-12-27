// Helpers used by both pages. Text from the server is always set with textContent, never as
// HTML, so a restaurant or a friend cannot inject code into the page.
"use strict";

const $ = (id) => document.getElementById(id);
const ALLERGENS = { dairy: "Dairy", gluten: "Gluten", soy: "Soy", peanut: "Peanut", tree_nut: "Tree nuts", egg: "Egg", shellfish: "Shellfish" };
const VEG_LABEL = { veg: "Vegetarian", egg: "Contains egg", nonveg: "Non-vegetarian" };

/** Create an element: el("p", {className: "x"}, "text", child) */
function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((child) => child !== null));
  return node;
}

const baseName = (name) => name.split(" (")[0];

/** Every dish type has one drawing, made by scripts/draw_food.py. */
function plate(name, className = "plate") {
  const slug = baseName(name).toLowerCase().replaceAll(" ", "-");
  return el("img", { className, src: `/static/food/${slug}.svg`, alt: "", width: 120, height: 120 });
}

/** The green, amber or red mark printed on Indian food packets. */
function vegMark(type) {
  const mark = el("span", { className: `mark ${type}`, title: VEG_LABEL[type] });
  mark.setAttribute("role", "img");
  mark.setAttribute("aria-label", VEG_LABEL[type]);
  return mark;
}

/** A dish with its picture, facts and an Add button. */
function dishCard(dish, onAdd) {
  const facts = [dish.eta_minutes && `${dish.eta_minutes} min`, `Spice ${dish.spice_level}/5`].filter(Boolean).join(", ");
  const button = el("button", { type: "button", onclick: () => onAdd(dish) }, "Add");
  button.setAttribute("aria-label", `Add ${dish.name}`);
  const contains = dish.allergens?.length ? `Contains ${dish.allergens.map((a) => ALLERGENS[a].toLowerCase()).join(", ")}` : "";
  return el("article", { className: "dish" }, plate(dish.name),
    el("h3", {}, vegMark(dish.veg_type), dish.name),
    el("p", { className: "facts" }, dish.restaurant || contains || "No listed allergens"),
    el("p", { className: "facts" }, facts),
    el("div", { className: "row spread" }, el("span", { className: "price" }, `₹${dish.price}`), button));
}

function addAllergenChoices(target, onchange = null) {
  for (const [value, label] of Object.entries(ALLERGENS))
    target.append(el("label", {}, el("input", { type: "checkbox", name: "allergens", value, onchange }), el("span", {}, label)));
}

let toastTimer;
function toast(text) {
  $("toast").textContent = text;
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 3500);
}
