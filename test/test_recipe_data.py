"""
Checks on data/recipes.jsonl, the recipes the agent will offer the model to plan from.

A diet tag on a recipe means "safe for this diet". These tests catch tagging mistakes: a recipe
tagged vegetarian that lists chicken, or one tagged gluten-free that lists soy sauce. They can only
catch words on the lists below, so new recipes still need a human check of their tags.
"""
import json
import re
from pathlib import Path

import pytest

from agent.ingredient_match import term_pattern
from agent.meal_types import MEAL_TYPES

RECIPES_FILE = Path(__file__).resolve().parent.parent / "data" / "recipes.jsonl"

DIETS = {"vegetarian", "vegan", "pescatarian", "gluten-free", "nut-free", "dairy-free"}

MEAT = [
    "chicken", "beef", "pork", "bacon", "ham", "turkey", "lamb", "sausage", "prosciutto", "salami",
    "pepperoni", "chorizo", "steak", "lard", "gelatin",
]
SEAFOOD = [
    "fish", "salmon", "tuna", "cod", "anchovy", "sardine", "shrimp", "prawn", "crab", "lobster",
    "scallop", "mussel", "clam", "oyster", "caesar dressing",
]
DAIRY = [
    "milk", "cheese", "butter", "cream", "yogurt", "ghee", "whey", "mozzarella", "parmesan", "feta",
    "cheddar", "ricotta", "paneer", "queso",
]
GLUTEN = [
    "bread", "pasta", "spaghetti", "linguine", "fettuccine", "macaroni", "lasagna", "ziti", "gnocchi",
    "flour", "wheat", "barley", "rye", "couscous", "tortilla", "breadcrumb", "panko", "noodle",
    "soy sauce", "teriyaki", "hoisin", "oyster sauce", "udon", "ramen", "soba", "seitan", "cracker",
    "crouton", "muffin", "bun", "pita", "bagel", "pastry", "oat", "granola", "beer", "miso",
]
NUTS = [
    "nut", "peanut", "almond", "walnut", "cashew", "pecan", "pistachio", "hazelnut", "macadamia",
    "pine nut", "pesto", "granola", "marzipan", "praline", "nutella",
]

# Words each diet must not see in an ingredient.
FORBIDDEN = {
    "vegetarian": MEAT + SEAFOOD,
    "pescatarian": MEAT,
    "vegan": MEAT + SEAFOOD + DAIRY + ["egg", "honey", "mayonnaise"],
    "dairy-free": DAIRY,
    "gluten-free": GLUTEN,
    "nut-free": NUTS,
}

# Ingredients that contain a forbidden word but are fine for the diet: "coconut milk" has no dairy.
ALLOWED = {
    "vegetarian": [],
    "pescatarian": [],
    "vegan": ["coconut milk", "coconut cream", "coconut yogurt", "oat milk", "almond milk",
              "peanut butter", "vegan mayonnaise"],
    "dairy-free": ["coconut milk", "coconut cream", "coconut yogurt", "oat milk", "almond milk",
                   "peanut butter"],
    "gluten-free": ["rice noodle", "zucchini noodle", "corn tortilla", "almond flour", "rice flour",
                    "chickpea flour"],
    "nut-free": [],
}

# A recipe with the first tag must also have these: anything vegan is also vegetarian.
IMPLIED_TAGS = {
    "vegan": {"vegetarian", "dairy-free"},
    "vegetarian": {"pescatarian"},
}


def load_recipe_file() -> list[dict]:
    recipes = []
    with open(RECIPES_FILE) as f:
        for line in f:
            if line.strip():
                recipes.append(json.loads(line))
    return recipes


RECIPES = load_recipe_file()


def forbidden_words_in(ingredient: str, diet: str) -> list[str]:
    """The FORBIDDEN words for diet that appear in ingredient, unless it is an ALLOWED ingredient."""
    for allowed in ALLOWED[diet]:
        if allowed in ingredient.lower():
            return []
    found = []
    for word in FORBIDDEN[diet]:
        if re.search(term_pattern(word), ingredient.lower()):
            found.append(word)
    return found


def test_there_are_recipes():
    assert len(RECIPES) >= 100


def test_recipe_fields():
    for recipe in RECIPES:
        assert set(recipe) == {"name", "meal_types", "diets", "ingredients"}, recipe["name"]
        assert recipe["name"].strip(), recipe
        assert recipe["meal_types"], recipe["name"]
        assert recipe["ingredients"], recipe["name"]
        for ingredient in recipe["ingredients"]:
            assert ingredient == ingredient.strip().lower() and ingredient, (recipe["name"], ingredient)


def test_names_are_unique():
    names = [recipe["name"].lower() for recipe in RECIPES]
    assert len(names) == len(set(names))


def test_meal_types_are_known():
    for recipe in RECIPES:
        unknown = set(recipe["meal_types"]) - set(MEAL_TYPES)
        assert not unknown, (recipe["name"], unknown)


def test_diets_are_known():
    for recipe in RECIPES:
        unknown = set(recipe["diets"]) - DIETS
        assert not unknown, (recipe["name"], unknown)


def test_implied_tags_are_present():
    for recipe in RECIPES:
        tags = set(recipe["diets"])
        for tag, implied in IMPLIED_TAGS.items():
            if tag in tags:
                assert implied <= tags, (recipe["name"], f"{tag} needs {implied - tags}")


@pytest.mark.parametrize("diet", sorted(DIETS))
def test_tagged_recipes_have_no_forbidden_ingredients(diet):
    mistakes = []
    for recipe in RECIPES:
        if diet not in recipe["diets"]:
            continue
        for ingredient in recipe["ingredients"]:
            words = forbidden_words_in(ingredient, diet)
            if words:
                mistakes.append(f"{recipe['name']}: {ingredient} ({', '.join(words)})")
    assert not mistakes, f"tagged {diet} but contains:\n" + "\n".join(mistakes)


@pytest.mark.parametrize("ingredient, diet, expected", [
    ("chicken breast", "vegetarian", ["chicken"]),
    ("eggplant", "vegan", []),          # "egg" is a whole word only
    ("butternut squash", "dairy-free", []),
    ("coconut milk", "dairy-free", []),
    ("soy sauce", "gluten-free", ["soy sauce"]),
    ("corn tortillas", "gluten-free", []),
    ("nutmeg", "nut-free", []),
    ("peanut butter", "nut-free", ["peanut"]),
])
def test_forbidden_words_check(ingredient, diet, expected):
    """The check itself, so a passing tagging test means something."""
    assert forbidden_words_in(ingredient, diet) == expected


@pytest.mark.parametrize("meal_type", ["breakfast", "lunch", "dinner", "snack", "dessert"])
@pytest.mark.parametrize("diets", [{"vegetarian"}, {"vegan", "gluten-free"}, {"pescatarian"}, {"nut-free"}])
def test_every_common_diet_has_choices(meal_type, diets):
    """Enough recipes for each meal type and diet that retrieval has something to offer."""
    matching = []
    for recipe in RECIPES:
        if meal_type in recipe["meal_types"] and diets <= set(recipe["diets"]):
            matching.append(recipe["name"])
    assert len(matching) >= 2, (meal_type, sorted(diets), matching)
