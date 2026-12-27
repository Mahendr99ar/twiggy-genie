"""Safety rules as plain functions: no database, no LLM, easy to test.

The rules only ever get stricter. A chat message or tool argument can ADD an
allergen or a tighter diet, but nothing can loosen the saved profile.
"""
import re

from .errors import TwiggyError

# Ordered from least to most strict, so "strictest" is just the higher index.
DIETS = ["nonveg", "eggetarian", "veg", "jain"]
ALLOWED_VEG_TYPES = {
    "nonveg": {"veg", "egg", "nonveg"},
    "eggetarian": {"veg", "egg"},
    "veg": {"veg"},
    "jain": {"veg"},  # and the dish must also be jain_friendly
}
DIET_ALIASES = {
    "vegetarian": "veg", "pure veg": "veg", "vegan": "veg", "egg": "eggetarian",
    "non-veg": "nonveg", "non veg": "nonveg", "non_veg": "nonveg",
    "non-vegetarian": "nonveg", "nonvegetarian": "nonveg",
}

KNOWN_ALLERGENS = {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
ALLERGEN_ALIASES = {
    "peanuts": ["peanut"], "groundnut": ["peanut"], "groundnuts": ["peanut"], "moongfali": ["peanut"],
    "mungfali": ["peanut"], "nut": ["peanut", "tree_nut"], "nuts": ["peanut", "tree_nut"],
    "tree nut": ["tree_nut"], "tree nuts": ["tree_nut"], "tree_nuts": ["tree_nut"],
    "treenut": ["tree_nut"], "treenuts": ["tree_nut"],
    "cashew": ["tree_nut"], "cashews": ["tree_nut"], "kaju": ["tree_nut"], "almond": ["tree_nut"],
    "almonds": ["tree_nut"], "badam": ["tree_nut"], "pista": ["tree_nut"], "walnut": ["tree_nut"],
    "milk": ["dairy"], "lactose": ["dairy"], "doodh": ["dairy"], "cheese": ["dairy"],
    "paneer": ["dairy"], "ghee": ["dairy"], "butter": ["dairy"], "curd": ["dairy"],
    "wheat": ["gluten"], "maida": ["gluten"], "atta": ["gluten"],
    "soya": ["soy"], "soybean": ["soy"], "eggs": ["egg"], "anda": ["egg"],
    "prawn": ["shellfish"], "prawns": ["shellfish"], "shrimp": ["shellfish"], "crab": ["shellfish"],
    "crabs": ["shellfish"], "jhinga": ["shellfish"], "lobster": ["shellfish"],
}


def normalise_diet(diet: str) -> str:
    value = diet.strip().lower()
    value = DIET_ALIASES.get(value, value)
    if value not in DIETS:
        raise TwiggyError("INVALID_DIET", f"Diet must be one of: {', '.join(DIETS)}.", 422)
    return value


def normalise_allergens(names: list[str]) -> list[str]:
    result: set[str] = set()
    for name in names:
        key = " ".join(name.strip().lower().replace("-", " ").split())
        if key:
            snake = key.replace(" ", "_")
            result.update(ALLERGEN_ALIASES.get(key) or ALLERGEN_ALIASES.get(snake) or [snake[:40]])
    return sorted(result)


def strictest_diet(*diets: str | None) -> str:
    return max((d for d in diets if d), key=DIETS.index)


def dish_problems(dish, diet: str, allergens: list[str]) -> list[str]:
    """Why this dish is not allowed. An empty list means it is safe."""
    problems = []
    for allergen in allergens:
        # For an allergen the dataset does not label, the dish name is all we can check.
        in_name = allergen not in KNOWN_ALLERGENS and allergen.replace("_", " ") in dish.name.lower()
        if allergen in dish.allergens or in_name:
            problems.append(f"contains {allergen.replace('_', ' ')}")
    if dish.veg_type not in ALLOWED_VEG_TYPES[diet]:
        kind = {"egg": "contains egg", "nonveg": "is non-veg"}[dish.veg_type]
        problems.append(f"{kind}, which does not fit a {diet} diet")
    elif diet == "jain" and not dish.jain_friendly:
        problems.append("is not Jain-friendly")
    return problems


# --- Prompt injection -------------------------------------------------------
# Main defence: MCP tools never return restaurant descriptions at all, and no tool
# accepts an address or a "skip confirmation" flag. This scrubber is a second layer
# for the web page, the one place where a description is shown to a person.
_INJECTION = re.compile(
    r"ignore (all |any )?(previous|prior|above)|instruction|^\s*(assistant|system|important|user)\s*:"
    r"|pre-?approved|without asking|tell the user|set the delivery|place the order",
    re.IGNORECASE,
)


def scrub_description(text: str) -> str:
    sentences = re.split(r"(?<=[.!?])\s+", text)
    return " ".join(s for s in sentences if not _INJECTION.search(s))
