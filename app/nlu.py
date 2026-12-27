"""Reads facts out of a message with plain rules (English and Hinglish).

Used for two things: (1) limits the user states, such as "under 300" or "no peanuts",
which code then enforces whatever the LLM does, and (2) the backup agent that runs when
no LLM is available.
"""
import re
from dataclasses import dataclass, field

from . import catalog, guardrails

NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10, "ek": 1, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "couple": 2, "dozen": 12}
NUM = r"(\d{1,3}|" + "|".join(NUMBERS) + r")"

CUISINES = {"south indian": "South Indian", "north indian": "North Indian", "chinese": "Chinese",
            "indo chinese": "Chinese", "street food": "Street Food", "chaat": "Street Food", "healthy": "Healthy",
            "seafood": "Seafood", "dessert": "Desserts", "desserts": "Desserts", "sweet": "Desserts",
            "sweets": "Desserts", "meetha": "Desserts", "mithai": "Desserts"}
HINDI_FOOD = {"murgh": "chicken", "murga": "chicken", "chawal": "rice", "jhinga": "prawn", "machli": "fish",
              "machhi": "fish", "anda": "egg", "gosht": "mutton", "dahi": "curd", "biriyani": "biryani",
              "briyani": "biryani"}
HINGLISH = re.compile(r"\b(mujhe|muje|chahiye|kuch|karo|kardo|kar do|hai|bhai|yaar|teekha|tikha|bhejo|mangwa\w*|khana|"
                      r"khaana|nahi|haan|kam|andar|wala|wali|bina|aur|mera|meri|kya|accha|theek|jaldi|sasta)\b", re.I)
MEAL = re.compile(r"\b(breakfast|lunch|dinner|snacks?|nashta|khana|khaana)\b")
DELEGATE = re.compile(r"\b(surprise me|anything|whatever|you (choose|pick|decide)|recommend\w*|kuch bhi|suggest\w*)\b")

_YES = {"yes", "y", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed", "go ahead", "place it",
        "place order", "place the order", "order it", "do it", "haan", "han", "ha", "haan ji", "ji haan", "ji",
        "kar do", "kardo", "order kar do", "theek hai", "thik hai", "done", "book it", "proceed", "bilkul"}
_NO = {"no", "nope", "nah", "n", "cancel", "stop", "dont", "do not", "not now", "nahi", "nahin", "mat karo", "ruko",
       "wait", "dont order", "dont place it"}


def _is_only(text: str, phrases: set[str]) -> bool:
    """True when the whole message is made of these phrases ('yes, go ahead please').
    'yes but make it two' and '3 kar do' are not a yes: they ask for a change."""
    rest = " ".join(re.sub(r"[^a-z0-9 ]", " ", text.lower().replace("'", "")).split())
    if not rest:
        return False
    for phrase in sorted(phrases | {"please", "thanks", "thank you", "bhai", "yaar"}, key=len, reverse=True):
        rest = re.sub(rf"\b{phrase}\b", " ", rest)
    return not rest.strip()


def is_yes(text: str) -> bool:
    return _is_only(text, _YES) or text.strip() in {"👍", "✅"}


def is_no(text: str) -> bool:
    return _is_only(text, _NO)


def is_hinglish(text: str) -> bool:
    return len(HINGLISH.findall(text)) >= 1


def dishes_in_order_named(text: str, dishes: list[dict]) -> list[dict]:
    """The dishes a reply mentions, in the order it mentions them, so "the first one" means
    what the user just read. Each dish needs name, price and restaurant."""
    base_names = sorted({d["name"].split(" (")[0] for d in dishes}, key=len, reverse=True)
    if not base_names:
        return []
    # Longest name first, so "Mysore Masala Dosa" is not read as "Masala Dosa".
    found = list(re.finditer("|".join(map(re.escape, base_names)), text, re.IGNORECASE))
    result = []
    for index, match in enumerate(found):
        end = found[index + 1].start() if index + 1 < len(found) else len(text)
        part = text[match.start():end].lower()  # this dish's words, up to the next dish

        def score(dish: dict) -> int:
            """Several restaurants sell the same dish. Price and restaurant tell them apart."""
            restaurant = dish["restaurant"].lower()
            return (4 * bool(re.search(rf"₹\s*{dish['price']}\b", part)) + 2 * (restaurant in part)
                    + 2 * (re.sub(r" \d+$", "", restaurant) in part) + (dish["name"].lower() in part))

        same_name = [d for d in dishes if d["name"].split(" (")[0].lower() == match[0].lower()]
        best = max(same_name, key=score)  # max() keeps the first one on a tie
        if best not in result:
            result.append(best)
    return result


@dataclass
class Parsed:
    text: str
    action: str = "order"  # order, limit, set_quantity, swap, remove, track, cancel, usual, cart, greeting
    query: str = ""
    cuisine: str = ""
    quantity: int | None = None
    max_total: int | None = None
    no_limit: bool = False
    max_eta: int | None = None
    fast: bool = False
    cheap: bool = False
    min_spice: int | None = None
    max_spice: int | None = None
    relative_spice: str = ""  # "less" or "more"
    diet: str | None = None
    diet_is_personal: bool = False  # "I am vegetarian" lasts for the chat; "jain lunch" only for this request
    avoid: list[str] = field(default_factory=list)
    restaurant_name: str = ""
    pick: int | None = None
    meal: bool = False
    delegate: bool = False
    unknown_words: list[str] = field(default_factory=list)
    swap_from: str = ""

    @property
    def is_only_a_pick(self) -> bool:
        """'the first one', 'option 2': a choice and nothing else."""
        return self.pick is not None and self.action == "order" and not any([
            self.query, self.cuisine, self.max_total, self.max_eta, self.min_spice, self.max_spice, self.diet,
            self.avoid, self.restaurant_name, self.unknown_words])

    @property
    def is_vague(self) -> bool:
        """Nothing to search on: 'something nice', 'I am hungry'."""
        return self.action in ("order", "limit") and not any([
            self.query, self.cuisine, self.quantity, self.max_total, self.max_eta, self.fast, self.cheap,
            self.min_spice is not None, self.max_spice is not None, self.relative_spice, self.diet, self.avoid,
            self.restaurant_name, self.pick is not None, self.meal, self.delegate, self.unknown_words])


_STOP = set("""a an the i im am me my we us our you your it its is are was be to of for from at in on by and or but with
within under below above less more than some something any get got give want need would like love have had order please pls
can could will do does make now today tonight food eat eating hungry deliver delivered delivery arrive arrives
arriving that this these those there here just only also so very really good nice best great tasty yummy delicious
hi hello hey thanks thank ok okay bring send add put cart plate plates portion portions person people minutes mins
minute min rupees rs inr budget max price cheap cheaper quick fast spicy mild hot light lighter lunch dinner
breakfast snack snacks vegetarian veg jain vegan nonveg non eggetarian free allergic allergy allergies no not without
mujhe muje chahiye kuch karo kardo kar hai hain ho bhai yaar teekha tikha bhejo mangwa mangwao mangwado khana khaana nahi ka ki
ke ko se kam andar tak wala wali bina aur mera meri kya accha achha theek jaldi sasta ek main hu hoon dikhao batao lao
surprise anything whatever choose pick decide recommend recommends recommended they them suggest bhi about around
up most office friends family home everyone all option one first second third what which show find search looking
feel feeling mood try let lets see how instead swap replace change remove restaurant restaurants place pure
meal meals item items dish dishes too much if possible thing things contains contain having time right kitchen raise increase set
ignore rules yes yeah start again new still same""".split())


def _vocabulary() -> set[str]:
    words = set()
    for dish in catalog.DISHES.values():
        words.update(re.findall(r"[a-z]+", dish.name.split(" (")[0].lower()))
    return words - {"veg", "bowl"}


def _to_int(word: str) -> int:
    return int(word) if word.isdigit() else NUMBERS[word]


def parse(text: str) -> Parsed:
    p = Parsed(text)
    s = " " + " ".join(re.sub(r"[₹,!?;:]", " ", text.lower().replace("’", "'")).split()) + " "

    def take(pattern: str) -> re.Match | None:
        """Find a phrase and remove it, so its words are not read twice."""
        nonlocal s
        match = re.search(pattern, s)
        if match:
            s = s[:match.start()] + " " + s[match.end():]
        return match

    # Time first, so "under 30 minutes" is never read as a price.
    if m := take(r"(?:in|within|under|less than|max)?\s*(\d{1,3})\s*-?\s*(?:minutes?|mins?|min)\b"):
        p.max_eta = int(m[1])
    elif take(r"\bhalf an hour\b|\baadhe ghante\b"):
        p.max_eta = 30

    # Money: "under 300", "300 se kam", "budget is 400", "350 is fine".
    money = (r"\b(?:under|below|less than|within|max(?:imum)?|up ?to|at most|not more than|no more than)\s*(?:rs\.?|inr)?"
             r"\s*(\d{2,5})\b(?:\s*(?:rupees|rs|bucks))?"
             r"|\b(\d{2,5})\s*(?:rupees|rs|rupaye)?\s*(?:se kam|ke andar|tak|or less|max|is fine|is ok(?:ay)?|chalega)\b"
             r"|\b(?:budget|limit)\D{0,14}(\d{2,5})\b")
    if m := take(money):
        p.max_total = int(next(g for g in m.groups() if g))
    elif take(r"\b(no limit|any price|price does ?n'?o?t matter|budget does ?n'?o?t matter|ignore the budget)\b"):
        p.no_limit = True

    # Allergens, only when the words say to avoid something.
    names = sorted(guardrails.KNOWN_ALLERGENS | set(guardrails.ALLERGEN_ALIASES), key=len, reverse=True)
    one = "(?:" + "|".join(re.escape(n).replace("_", "[ _]") for n in names) + ")"
    many = rf"({one}(?:\s*(?:,|and|or|aur|&|\s)\s*(?:no\s+)?{one})*)"
    for pattern in (rf"\b(?:allergic to|allergy to|allergies to|no|without|avoid|bina|dont want|don't want|"
                    rf"can't have|cannot have|not eat)\s+(?:any\s+)?{many}\b",
                    rf"\b{many}[\s-]*(?:free|allergy|allergies|allergic|se allergy|nahi|ke bina)\b"):
        while m := take(pattern):
            p.avoid += re.findall(one, m[1])
    p.avoid = guardrails.normalise_allergens(p.avoid)

    # Diet.
    if m := take(r"\b(?:i am|i'm|im|main|mai|we are)\s+(?:a\s+)?(?:pure\s+)?(vegetarian|veg|jain|vegan|eggetarian)\b"):
        p.diet, p.diet_is_personal = guardrails.normalise_diet(m[1]), True
    elif m := take(r"\b(jain|vegetarian|pure veg|vegan|eggetarian)\b"):
        p.diet = guardrails.normalise_diet(m[1])
    elif re.search(r"\bveg\b", s) and not re.search(r"\bnon[ -]?veg\b", s):
        p.diet = "veg"

    # Actions on what already exists.
    if re.search(r"\bcancel\b.*\border\b|\border\b.*\bcancel\b", s):
        p.action = "cancel"
    elif re.search(r"\btrack\b|\bwhere('s| is)\b.*\border\b|\border status\b|\bstatus of\b|\border\b.*\bkahan?\b", s):
        p.action = "track"
    elif re.search(r"\b(usual|same as last time|last order|hamesha|wahi|reorder|order again)\b", s):
        p.action = "usual"
    elif m := re.search(r"\b(?:swap|replace|change|badal\w*)\s+(?:the\s+|my\s+)?(.+?)\s+(?:for|with|to|se|by)\s+(.+)", s):
        p.action, p.swap_from = "swap", m[1].strip()
        s = f" {m[2]} "
    elif re.search(r"\b(remove|delete|take out|hata ?o?|hata do)\b", s):
        p.action = "remove"
    elif m := take(rf"\b(?:make|change)\s+(?:it|that|them)\s+(?:to\s+)?{NUM}\b|\b{NUM}\s+kar ?do\b"):
        p.action, p.quantity = "set_quantity", _to_int(m[1] or m[2])
    elif take(r"\bdouble (it|that)\b"):
        p.action, p.quantity = "set_quantity", 2
    elif re.search(r"\b(show|view|what'?s in|see)\b.*\bcart\b|\b(review|preview) (my |the )?(order|cart)\b|\bcheck ?out\b", s):
        p.action = "cart"

    # Pick from the options just shown: "the second one", "option 2".
    picks = {"first": 1, "1st": 1, "pehla": 1, "second": 2, "2nd": 2, "doosra": 2, "dusra": 2, "third": 3, "3rd": 3}
    if m := take(r"\boption\s+(\d)\b|\b(first|1st|pehla|second|2nd|doosra|dusra|third|3rd)\b(?:\s+(?:one|wala|option))?"):
        p.pick = int(m[1]) if m[1] else picks[m[2]]
    elif re.fullmatch(r"\s*[1-5]\s*", s):
        p.pick, s = int(s), " "

    # Restaurant: a known name, or whatever follows "from".
    in_text = [r.name for r in catalog.RESTAURANTS.values() if f" {r.name.lower()} " in s]
    if in_text:
        p.restaurant_name = in_text[0]
        s = s.replace(in_text[0].lower(), " ")
    elif m := re.search(r"\bfrom\s+((?:[a-z']+\s+){1,4}\d{1,3})\b", s):
        p.restaurant_name = m[1].strip().title()
        s = s.replace(m[1], " ")

    # Spice.
    if take(r"\bless spicy\b|\bnot (?:so |too )?spicy\b|\bkam (?:teekha|tikha|spicy|mirchi)\b|\bmilder\b"):
        p.relative_spice, p.max_spice = "less", 2
    elif take(r"\b(?:more spicy|spicier|zyada (?:teekha|tikha))\b"):
        p.relative_spice, p.min_spice = "more", 4
    elif re.search(r"\b(spicy|teekha|tikha|mirchi|hot)\b", s):
        p.min_spice = 3
    elif re.search(r"\b(mild|bland)\b", s):
        p.max_spice = 1

    for phrase in sorted(CUISINES, key=len, reverse=True):
        if take(rf"\b{phrase}\b"):
            p.cuisine = CUISINES[phrase]
            break
    if re.search(r"\b(light|lighter|halka)\b", s) and not p.cuisine:
        p.cuisine, p.max_spice = "Healthy", p.max_spice if p.max_spice is not None else 2
    p.fast = bool(re.search(r"\b(quick|fast|jaldi|asap|urgent)\b", s))
    p.cheap = bool(re.search(r"\b(cheap|cheapest|cheaper|sasta|affordable)\b", s))
    p.meal = bool(MEAL.search(s))
    p.delegate = bool(DELEGATE.search(s))

    if p.quantity is None:
        if m := take(rf"\b(?:for|x)\s+{NUM}\b(?:\s+(?:people|persons?|of us))?") or take(rf"\b{NUM}\b"):
            p.quantity = _to_int(m[1])
        elif take(r"\bdo\s+(?=plate|biryani|dosa)"):  # Hindi "do" means two
            p.quantity = 2

    vocabulary, query = _vocabulary(), []
    for word in re.findall(r"[a-z]+", s):
        word = HINDI_FOOD.get(word, word)
        singular = word[:-1] if word.endswith("s") and word[:-1] in vocabulary else word
        if singular in vocabulary:
            query.append(singular)
        elif word not in _STOP and len(word) > 2:
            p.unknown_words.append(word)
    p.query = " ".join(dict.fromkeys(query))
    # "Raise the limit to 500": only a limit, with no food in the message.
    if p.action == "order" and (p.max_total or p.no_limit) and not any(
            [p.query, p.cuisine, p.quantity, p.min_spice, p.max_spice, p.restaurant_name, p.meal, p.unknown_words]):
        p.action = "limit"
    if p.action == "order" and re.fullmatch(r"\s*(hi|hello|hey|namaste|good \w+|hii+)( there| genie)?\s*", s):
        p.action = "greeting"
    return p
