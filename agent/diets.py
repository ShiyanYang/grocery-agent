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
# Negated, they don't count: "I'm not vegetarian".
DIET_WORDS = {
    "vegetarian": "vegetarian",
    "veggie": "vegetarian",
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

# Words before a food that mean the user avoids it, on top of NEGATION_WORDS: "allergic to nuts".
AVOIDING_WORDS = NEGATION_WORDS + ["allergic", "allergy", "avoid", "intolerant"]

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


def _food_pattern(food: str) -> str:
    """Regex for a food word with an optional plural: 'nut' matches 'nuts' but not 'nutmeg'."""
    return rf"\b{food}(?:s|es)?\b"


def _is_followed_by_avoiding_word(text: str, end: int) -> bool:
    """True if the word ending at `end` is followed by an AVOIDING_WORDS_AFTER word: 'gluten-free', 'nut allergy'."""
    words = "|".join(AVOIDING_WORDS_AFTER)
    return re.match(rf"\s*-?\s*(?:{words})\b", text[end:], re.IGNORECASE) is not None


def find_diets(text: str) -> set[str]:
    """The diets stated in text, e.g. "I'm vegetarian. No nuts please." -> {'vegetarian', 'nut-free'}.

    Possible diets: vegetarian, vegan, pescatarian, gluten-free, nut-free, dairy-free.
    """
    found = set()
    for word, diet in DIET_WORDS.items():
        for match in re.finditer(rf"\b{word}\b", text, re.IGNORECASE):
            if not is_negated(text, match.start()):
                found.add(diet)

    for food, diet in AVOIDED_FOODS.items():
        for match in re.finditer(_food_pattern(food), text, re.IGNORECASE):
            if is_negated(text, match.start(), AVOIDING_WORDS) or _is_followed_by_avoiding_word(text, match.end()):
                found.add(diet)
    return found


def _singular(word: str) -> str:
    """'mushrooms' -> 'mushroom', 'tomatoes' -> 'tomato', 'berries' -> 'berry', 'peaches' -> 'peach'."""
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


def find_refused_ingredients(text: str) -> set[str]:
    """Ingredients the user refused, in singular form: "No mushrooms or olives." -> {'mushroom', 'olive'}.

    Takes the word right after "no", "without", "skip" or "minus", and words joined to it by "or".
    Meal types and diet foods are left out, since meal_types.py and find_diets handle them.
    Only one word is taken, so "no red peppers" gives 'red', not 'red pepper'.
    """
    found = set()
    refusing = "|".join(REFUSING_WORDS)
    for match in re.finditer(rf"\b(?:{refusing})\s+([a-z]+(?:\s+or\s+[a-z]+)*)", text, re.IGNORECASE):
        for word in re.split(r"\s+or\s+", match.group(1).lower()):
            if not _is_known_word(word):
                found.add(_singular(word))
    return found
