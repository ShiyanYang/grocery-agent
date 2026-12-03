"""
diets.py - work out which diets the user stated and which ingredients they refused.

Used to pick recipes the user can eat. Like meal_types.py, this reads the user's words with
simple keyword rules, so it misses some phrasings; a missed diet means recipes are not filtered
for it, and the meal-plan checks and the eval still apply.

Example:
    >>> sorted(find_diets("I'm vegetarian. No nuts please."))
    ['nut-free', 'vegetarian']
    >>> sorted(find_refused_ingredients("No mushrooms or olives."))
    ['mushroom', 'olive']
"""
import re

from agent.meal_types import MEAL_TYPE_ALIASES, MEAL_TYPES, NEGATION_WORDS, is_negated

# Words that state a diet on their own: "I'm vegan", "I have coeliac disease".
# Negated, they don't count: "I'm not vegetarian", "non-vegetarian".
# "veggie" is left out: it is mostly an adjective ("veggie burgers"), not a diet.
DIET_WORDS = {
    "vegetarian": "vegetarian",
    "vegan": "vegan",
    "pescatarian": "pescatarian",
    "pescetarian": "pescatarian",
    "coeliac": "gluten-free",
    "celiac": "gluten-free",
}

# Foods that state a diet when the user avoids them: "no nuts", "allergic to peanuts",
# "gluten-free", "dairy free". Mentioned without that ("nuts are fine"), they don't count.
# "no red meat" counts as vegetarian: stricter than asked, which is the safe side.
AVOIDED_FOODS = {
    "meat": "vegetarian",
    "nut": "nut-free",
    "peanut": "nut-free",
    "almond": "nut-free",
    "walnut": "nut-free",
    "cashew": "nut-free",
    "gluten": "gluten-free",
    "wheat": "gluten-free",
    "dairy": "dairy-free",
    "lactose": "dairy-free",
    "milk": "dairy-free",
}

# Words before a diet word that cancel it: "I'm not vegan", "non-vegetarian".
DIET_NEGATION_WORDS = NEGATION_WORDS + ["non"]

# Words before a food that mean the user avoids it, on top of NEGATION_WORDS:
# "allergic to nuts", "I don't eat meat", "I can't have gluten", "non-dairy".
AVOIDING_WORDS = NEGATION_WORDS + [
    "allergic", "allergy", "avoid", "intolerant", "non",
    "don't", "dont", "doesn't", "can't", "cant", "cannot", "never", "won't",
]

# Walking back from a food to an avoiding word stops at these, because they start something
# new: "No nuts, but I love milk" doesn't avoid milk.
LIST_BREAKING_WORDS = {
    "but", "i", "i'm", "we", "we're", "my", "is", "are", "love", "like", "want", "please",
    "fine", "ok", "okay",
}

# How far back to look for an avoiding word in a list: "allergic to shellfish, eggs and nuts".
LIST_WINDOW = 10

# Words right after a food that mean the user avoids it: "gluten-free", "nut allergy", "lactose intolerant".
AVOIDING_WORDS_AFTER = ["free", "allergy", "allergies", "intolerant", "intolerance"]

# Words after which the next word is an ingredient the user refused: "no mushrooms".
# Fewer than NEGATION_WORDS: "not" is followed by many things that aren't food ("not sure").
REFUSING_WORDS = ["no", "without", "skip", "minus"]

# Words that follow "no" but are not ingredients: "no thanks", "no dietary restrictions".
NOT_INGREDIENTS = {
    "thanks", "thank", "dietary", "restrictions", "restriction", "preference", "preferences",
    "allergies", "allergy", "problem", "problems", "more", "other", "need", "idea", "matter",
    "way", "one", "i", "it", "the", "a", "an", "and", "or", "but", "worries", "special",
}

# Words that end an ingredient phrase after "no": "no mushrooms please", "no onions in the salad".
PHRASE_ENDING_WORDS = {
    "please", "thanks", "thank", "only", "at", "in", "on", "for", "with", "because", "since",
    "is", "are", "i", "we", "my", "today", "this", "that", "but", "either",
}

# Words dropped from the front of an ingredient phrase: "skip the berries" -> "berries".
LEADING_WORDS = {"the", "any", "a", "an", "more"}


# Plurals ending in "-ies" whose singular ends in "-ie", not "-y": "cookies" -> "cookie", not "cooky".
IES_TO_IE = {"pies", "cookies", "brownies", "smoothies", "veggies", "rotisseries"}


def _food_pattern(food: str) -> str:
    """Regex for a food word with an optional plural: 'nut' matches 'nuts' but not 'nutmeg'."""
    return rf"\b{food}(?:s|es)?\b"


def _is_followed_by_avoiding_word(text: str, end: int) -> bool:
    """True if the word ending at `end` is followed by an AVOIDING_WORDS_AFTER word: 'gluten-free', 'nut allergy'."""
    words = "|".join(AVOIDING_WORDS_AFTER)
    return re.match(rf"\s*-?\s*(?:{words})\b", text[end:], re.IGNORECASE) is not None


def _is_in_avoided_list(text: str, start: int, end: int) -> bool:
    """True if the food at text[start:end] is in a list that an avoiding word starts.

    'allergic to shellfish and nuts' and 'No eggs, dairy or gluten' avoid every food listed;
    'No nuts, but I love milk' and 'No onions, milk is fine' don't avoid milk.
    Looks back up to LIST_WINDOW words in the same sentence (commas don't stop it), and stops
    at a LIST_BREAKING_WORDS word.
    """
    # "milk is fine": the food starts a statement of its own.
    if re.match(r"\s+(?:is|are)\b", text[end:], re.IGNORECASE):
        return False

    sentence_start = 0
    for punctuation in re.finditer(r"[.;!?]", text[:start]):
        sentence_start = punctuation.end()
    words_before = re.findall(r"[a-z']+", text[sentence_start:start].lower())[-LIST_WINDOW:]

    for word in reversed(words_before):
        if word in AVOIDING_WORDS:
            return True
        if word in LIST_BREAKING_WORDS:
            return False
    return False


def find_diets(text: str) -> set[str]:
    """The diets stated in text, e.g. "I'm vegetarian. No nuts please." -> {'vegetarian', 'nut-free'}.

    Possible diets: vegetarian, vegan, pescatarian, gluten-free, nut-free, dairy-free.
    """
    found = set()
    for word, diet in DIET_WORDS.items():
        for match in re.finditer(rf"\b{word}\b", text, re.IGNORECASE):
            if not is_negated(text, match.start(), DIET_NEGATION_WORDS):
                found.add(diet)

    for food, diet in AVOIDED_FOODS.items():
        for match in re.finditer(_food_pattern(food), text, re.IGNORECASE):
            avoided = (_is_in_avoided_list(text, match.start(), match.end())
                       or _is_followed_by_avoiding_word(text, match.end()))
            if avoided:
                found.add(diet)
    return found


def _singular(word: str) -> str:
    """'mushrooms' -> 'mushroom', 'tomatoes' -> 'tomato', 'berries' -> 'berry', 'peaches' -> 'peach'.

    Words ending in "us" are already singular ('hummus', 'couscous', 'asparagus'), and a few
    "-ies" words drop only the "s" ('cookies' -> 'cookie').
    """
    if word in IES_TO_IE:
        return word[:-1]
    if word.endswith("us"):
        return word
    if word.endswith("ies"):
        return word[:-3] + "y"
    for ending in ("oes", "ches", "shes", "xes"):
        if word.endswith(ending):
            return word[:-2]
    if word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def _is_known_word(word: str) -> bool:
    """True for words that are handled elsewhere, so they are not refused ingredients:
    meal types ('no lunch'), diet foods ('no nuts') and words like 'thanks'."""
    singular = _singular(word)
    if word in NOT_INGREDIENTS or singular in NOT_INGREDIENTS:
        return True
    if singular in MEAL_TYPES or singular in MEAL_TYPE_ALIASES:
        return True
    if singular in AVOIDED_FOODS or singular in DIET_WORDS:
        return True
    return False


def _ingredient_phrases(refusal: str) -> list[str]:
    """Split what follows "no" into ingredient phrases.

    'red peppers or olives please' -> ['red peppers', 'olives']: the list is split on "or", "and",
    "nor" and commas; each phrase ends at a word like "please" or "on"; "the" and "any" in front
    are dropped.
    """
    phrases = []
    for item in re.split(r"\s*,\s*|\s+(?:or|and|nor)\s+", refusal.lower()):
        words = []
        for word in item.split():
            if word in PHRASE_ENDING_WORDS:
                break
            if not words and word in LEADING_WORDS:
                continue
            words.append(word)
        if words:
            phrases.append(" ".join(words))
    return phrases


def find_refused_ingredients(text: str) -> set[str]:
    """Ingredients the user refused, with the last word singular: "No red peppers or olives." -> {'red pepper', 'olive'}.

    Reads what follows "no", "without", "skip" or "minus" up to the end of the clause.
    Phrases that name a meal type or a diet food are left out, since meal_types.py and
    find_diets handle them: "no lunch", "no nuts", "no red meat".
    """
    found = set()
    refusing = "|".join(REFUSING_WORDS)
    for match in re.finditer(rf"\b(?:{refusing})\s+([a-z][a-z ,]*)", text, re.IGNORECASE):
        for phrase in _ingredient_phrases(match.group(1)):
            words = phrase.split()
            if any(_is_known_word(word) for word in words):
                continue
            words[-1] = _singular(words[-1])
            found.add(" ".join(words))
    return found
