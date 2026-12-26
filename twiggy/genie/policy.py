"""Decisions Genie makes in code, before any model is involved.

- `read_limits`: diet, allergies, budget, time and spice the user states in the message.
- `is_yes` / `is_no`: the only thing that can release an order.
- `question_for`: ask or act? Adding to a cart is easy to undo, so Genie acts whenever the message
  gives it something to go on. It asks only when there is nothing to search for, or when the message
  points at something that does not exist ("make it two" with an empty cart). It never asks twice in
  a row: after one question it goes ahead with a sensible default.
"""

import re
from dataclasses import dataclass, field

from ..guardrails import normalise_allergens, stricter_diet

_FOOD_WORDS = (
    r"(?:tree[\s-]?nuts?|peanuts?|ground\s?nuts?|nuts?|dairy|milk|lactose|gluten|wheat|soya?|soy|eggs?|anda|"
    r"shellfish|prawns?|shrimps?|crabs?|cashews?|almonds?|sesame|mustard|fish|moongfali|mungfali|doodh|seafood)"
)
_LIST = rf"{_FOOD_WORDS}(?:\s*(?:,|and|or|aur|&)\s*(?:no\s+)?{_FOOD_WORDS})*"
_AVOID = [
    re.compile(rf"\b(?:no|without|avoid|skip|minus|bina|except)\s+(?:any\s+)?({_LIST})", re.I),
    re.compile(rf"\ballerg(?:ic|y)\s+(?:to|from|of|hai)?\s*({_LIST})", re.I),
    re.compile(rf"\b({_LIST})\s*[- ]?\s*(?:free|allerg(?:y|ies|ic))\b", re.I),
    re.compile(rf"\b({_LIST})\s+(?:mat|nahi|nahin|na)\b", re.I),
    re.compile(rf"\b(?:can'?t|cannot|don'?t|do not)\s+(?:eat|have|want)\s+({_LIST})", re.I),
]
_NONVEG = re.compile(r"\bnon[\s-]?veg(?:etarian)?\b", re.I)
_VEGAN = re.compile(r"\bvegan\b", re.I)
_JAIN = re.compile(r"\bjain\b", re.I)
_VEG = re.compile(r"(?<!not )(?<!not a )\b(?:pure\s+)?(?:vegetarian|veg|veggie|shakahari)\b(?:\s+only)?", re.I)

_AMOUNT = (
    r"(?:₹|rs\.?|inr)?\s*(\d{2,5})(?!\s*(?:min|mins|minutes?|m\b|people|persons?))\s*(?:₹|rs\.?|rupees?|rupaye|bucks)?"
)
_BUDGET = [
    re.compile(rf"\b(?:under|below|within|less than|upto|up to|max(?:imum)?|at most|not more than)\s*{_AMOUNT}", re.I),
    re.compile(rf"{_AMOUNT}\s*(?:ke\s+andar|se\s+kam|tak|max|or less)\b", re.I),
    re.compile(rf"\bbudget\s*(?:is|of|to|=|:)?\s*{_AMOUNT}", re.I),
]
_ETA = re.compile(
    r"\b(?:arrives?\s+)?(?:in|within|under|by)?\s*(\d{1,3})\s*(?:minutes?|mins?)(?:\s+(?:me|mein))?\b", re.I
)
_MILD = re.compile(r"\b(?:not (?:too )?spicy|mild|light|no spice)\b", re.I)
_MILDER = re.compile(r"\b(?:less spicy|milder|kam (?:mirchi|teekha|tikha))\b", re.I)
_SPICY = re.compile(r"\b(?:spicy|spiciest|teekha|tikha|hot and spicy|extra hot|masaledar|chatpata)\b", re.I)


@dataclass
class Limits:
    avoid: list[str] = field(default_factory=list)
    diet: str | None = None
    max_total: int | None = None
    max_eta: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    milder: bool = False  # "less spicy": less than what is in the cart, or mild if there is no cart
    portions: int | None = None  # filled in by agent.py, which remembers it until a dish is added
    rest: str = ""  # the message without the parts already understood
    stated: bool = False  # this message stated a limit (as opposed to one remembered from earlier)


def read_limits(message: str) -> Limits:
    found, text, avoid = Limits(), message, []

    def take(pattern: re.Pattern) -> re.Match | None:
        nonlocal text
        match = pattern.search(text)
        if match:
            text = text[: match.start()] + " " + text[match.end() :]
        return match

    for pattern in _AVOID:
        while match := take(pattern):
            avoid += re.findall(_FOOD_WORDS, match.group(1), re.I)
    if take(_VEGAN):
        found.diet = "veg"
        avoid += ["dairy", "egg"]
    if take(_JAIN):
        found.diet = "jain"
    if not take(_NONVEG) and take(_VEG):
        found.diet = stricter_diet("veg", found.diet)
    for pattern in _BUDGET:
        if match := take(pattern):
            found.max_total = int(match.group(1))
            break
    if match := take(_ETA):
        found.max_eta = int(match.group(1))
    if take(_MILDER):
        found.milder = True
    elif take(_MILD):
        found.max_spice = 1
    elif take(_SPICY):
        found.min_spice = 3
    found.avoid = normalise_allergens(avoid)
    found.rest = " ".join(text.split())
    found.stated = text != message
    return found


_FILLER = r"(?:\s*(?:please|pls|genie|ji|bhai|now|it|the|my|order|this|that|again|sure|yes|yeah|ok|okay|haan|place|confirm|kar do|karo|do))*"
_YES = re.compile(
    rf"(?:yes|yep|yeah|yup|ya|y|ok|okay|sure|confirm(?:ed)?|go ahead|do it|place|order|proceed|perfect|"
    rf"sounds good|haa?n|ha|ji|theek hai|thik hai|kar do|bilkul|done){_FILLER}[\s.!👍]*",
    re.I,
)
_NO = re.compile(
    r"(?:no|nope|nah|cancel(?: (?:it|that|this))?|stop|don'?t(?: (?:order|place|do)(?: it)?)?|nahi|nahin|mat karo|"
    r"not now|wait|leave it|never ?mind)(?:\s+(?:thanks|thank you|please|it))*[\s.!]*",
    re.I,
)


def _plain(message: str) -> str:
    return re.sub(r"[,;]+", " ", message).strip()


def is_yes(message: str) -> bool:
    """True only if the whole message is a yes. "Yes, but make it two" is an edit, not a yes."""
    return bool(_YES.fullmatch(_plain(message)))


def is_no(message: str) -> bool:
    return bool(_NO.fullmatch(_plain(message)))


_CHECKOUT = re.compile(
    r"(?:please\s+)?(?:check ?out|review(?: my| the)? order|(?:place|preview|confirm)(?: my| the)? order|order (?:it|this)(?: now)?)"
    r"(?:\s+(?:please|now))*[\s.!]*",
    re.I,
)


def is_checkout(message: str) -> bool:
    return bool(_CHECKOUT.fullmatch(message.strip()))


_POINTS_BACK = re.compile(
    r"\b(?:make (?:it|that|them)|one more|another one|same (?:again|thing)|double (?:it|that)|"
    r"(?:remove|swap|replace|change) (?:it|that|this)|(?:ek|do|teen) aur|\d+ (?:more|of (?:them|those|it)))\b",
    re.I,
)
_VAGUE = re.compile(
    r"\b(?:something|anything|whatever|food|hungry|eat|order|surprise|suggest|recommend|kuch|khana|bhook|meal)\b",
    re.I,
)


_NOT_A_REQUEST = re.compile(r"\b(?:my order|track|status|where|cancel|usual|regular|cart|kahan)\b", re.I)


def question_for(message: str, limits: Limits, has_signal: bool, has_context: bool, just_asked: bool) -> str | None:
    """The clarifying question to ask, or None to go ahead."""
    if _POINTS_BACK.search(message) and not has_context and not has_signal:
        return "Your cart is empty, so I don't know what to change yet. Which dish would you like, and how many?"
    if (
        _VAGUE.search(message)
        and not _NOT_A_REQUEST.search(message)
        and not has_signal
        and not limits.stated
        and not has_context
        and not just_asked
    ):
        return "Happy to! What are you in the mood for: something spicy, a light meal, biryani, Chinese or a dessert?"
    return None
