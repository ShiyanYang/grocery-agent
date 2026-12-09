"""
recipes.py - pick recipes from data/recipes.jsonl that fit what the user asked for.

The agent shows the picked recipes to the model so it plans real dishes instead of inventing them.
A recipe is kept only if it fits every diet the user stated and has none of the foods they refused.
The rest are ranked: recipes that use pantry items and words the user said come first.

Example:
    >>> recipes = [
    ...     {"name": "Lentil Soup", "meal_types": ["dinner"], "diets": ["vegan", "vegetarian"],
    ...      "ingredients": ["lentils", "carrot"]},
    ...     {"name": "Beef Chili", "meal_types": ["dinner"], "diets": [], "ingredients": ["ground beef"]},
    ... ]
    >>> [r["name"] for r in find_recipes(recipes, diets={"vegetarian"}, meal_types={"dinner"})]
    ['Lentil Soup']
    >>> print(format_recipes(recipes[:1]))
    - Lentil Soup (dinner): lentils, carrot
"""
import json
import logging
import re
from pathlib import Path
from typing import Any

from agent.diets import AVOIDING_WORDS
from agent.ingredient_match import pantry_match, term_pattern
from agent.meal_types import is_negated

logger = logging.getLogger(__name__)

# A recipe: {"name": ..., "meal_types": [...], "diets": [...], "ingredients": [...]}.
Recipe = dict[str, Any]

# Meal types to pick for when the user hasn't said which meals they want.
DEFAULT_MEAL_TYPES = ["breakfast", "lunch", "dinner"]

# How much each pantry item a recipe uses counts, compared with one word the user said.
PANTRY_ITEM_POINTS = 2
WORD_POINTS = 1

# Words too common to say anything about which recipe the user wants.
STOP_WORDS = {
    "and", "the", "with", "for", "please", "days", "day", "meal", "meals", "plan", "only", "want",
    "like", "love", "some", "any", "food", "make", "give", "can", "you", "are", "have", "eat",
    "breakfast", "brunch", "lunch", "dinner", "snack", "snacks", "dessert", "desserts", "fresh",
}


def load_recipes(path: str | Path) -> list[Recipe]:
    """The recipes in a JSONL file, one per line. A missing file gives an empty list and a warning."""
    path = Path(path)
    if not path.exists():
        logger.warning(f"Recipe file not found: {path}")
        return []

    recipes = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                recipes.append(json.loads(line))
    logger.info(f"Loaded {len(recipes)} recipes from {path}")
    return recipes


def _fits_diets(recipe: Recipe, diets: set[str]) -> bool:
    """True if the recipe is tagged safe for every diet the user stated."""
    return diets <= set(recipe["diets"])


def _has_refused_food(recipe: Recipe, refused: set[str]) -> bool:
    """True if the recipe's name or an ingredient mentions a refused food ('mushroom' matches 'mushrooms')."""
    texts = [recipe["name"].lower()] + [ingredient.lower() for ingredient in recipe["ingredients"]]
    for food in refused:
        for text in texts:
            if re.search(term_pattern(food), text):
                return True
    return False


def _pantry_items_used(recipe: Recipe, pantry: list[str]) -> int:
    """How many of the recipe's ingredients are pantry items ('boneless chicken breast' ~ 'chicken breast')."""
    used = 0
    for ingredient in recipe["ingredients"]:
        for pantry_item in pantry:
            if pantry_match(ingredient, pantry_item) == "leak":
                used += 1
                break
    return used


def _wanted_words(user_text: str) -> set[str]:
    """Words the user said that may describe what they want, leaving out ones they avoid.

    "I love salmon but no chicken" -> {'salmon'}: "chicken" follows "no", and "love" is a stop word.
    """
    wanted = set()
    for match in re.finditer(r"[a-z]+", user_text.lower()):
        word = match.group()
        if len(word) < 3 or word in STOP_WORDS:
            continue
        if is_negated(user_text.lower(), match.start(), AVOIDING_WORDS):
            continue
        wanted.add(word)
    return wanted


def _recipe_words(recipe: Recipe) -> set[str]:
    """The words in a recipe's name and ingredients."""
    text = " ".join([recipe["name"]] + recipe["ingredients"]).lower()
    return set(re.findall(r"[a-z]+", text))


def _score(recipe: Recipe, pantry: list[str], wanted_words: set[str]) -> int:
    """Points for a recipe: PANTRY_ITEM_POINTS per pantry item used, WORD_POINTS per word the user said."""
    pantry_points = PANTRY_ITEM_POINTS * _pantry_items_used(recipe, pantry)
    word_points = WORD_POINTS * len(_recipe_words(recipe) & wanted_words)
    return pantry_points + word_points


def find_recipes(recipes: list[Recipe], diets: set[str] | None = None, meal_types: set[str] | None = None,
                 refused: set[str] | None = None, pantry: list[str] | None = None, user_text: str = "",
                 per_meal_type: int = 4) -> list[Recipe]:
    """The best recipes for each meal type, at most per_meal_type each, without repeats.

    diets       every diet the recipe must be safe for, e.g. {'vegetarian', 'nut-free'}
    meal_types  the meals the user asked for; empty means DEFAULT_MEAL_TYPES
    refused     foods the user refused, e.g. {'mushroom'}
    pantry      pantry items; recipes that use more of them rank higher
    user_text   everything the user said; recipes that share words with it rank higher
    Ties are broken by name, so the same request always gives the same recipes.
    """
    diets = diets or set()
    refused = refused or set()
    pantry = pantry or []
    wanted_words = _wanted_words(user_text)

    suitable = []
    for recipe in recipes:
        if _fits_diets(recipe, diets) and not _has_refused_food(recipe, refused):
            suitable.append(recipe)

    if meal_types:
        meal_types_to_fill = sorted(meal_types)
    else:
        meal_types_to_fill = DEFAULT_MEAL_TYPES

    picked = []
    for meal_type in meal_types_to_fill:
        candidates = []
        for recipe in suitable:
            if meal_type in recipe["meal_types"]:
                candidates.append(recipe)
        # Highest score first; the same score is sorted by name.
        candidates.sort(key=lambda recipe: (-_score(recipe, pantry, wanted_words), recipe["name"]))

        added = 0
        for recipe in candidates:
            if added == per_meal_type:
                break
            if recipe not in picked:
                picked.append(recipe)
                added += 1
    return picked


def format_recipes(recipes: list[Recipe]) -> str:
    """One line per recipe for the prompt: '- Lentil Soup (lunch, dinner): red lentils, onion, ...'."""
    lines = []
    for recipe in recipes:
        meal_types = ", ".join(recipe["meal_types"])
        ingredients = ", ".join(recipe["ingredients"])
        lines.append(f"- {recipe['name']} ({meal_types}): {ingredients}")
    return "\n".join(lines)
