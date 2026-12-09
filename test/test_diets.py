import pytest

from agent.diets import find_diets, find_refused_ingredients
from agent.meal_types import is_negated


@pytest.mark.parametrize("text, expected", [
    ("I'm vegetarian. No nuts please.", {"vegetarian", "nut-free"}),
    ("I'm vegan", {"vegan"}),
    ("Pescatarian, thanks", {"pescatarian"}),
    ("I have coeliac disease", {"gluten-free"}),
    ("Celiac here", {"gluten-free"}),
    ("Everything must be gluten free", {"gluten-free"}),
    ("gluten-free and dairy-free please", {"gluten-free", "dairy-free"}),
    ("Cook without dairy", {"dairy-free"}),
    ("I'm lactose intolerant", {"dairy-free"}),
    ("I'm allergic to peanuts", {"nut-free"}),
    ("My son has a nut allergy", {"nut-free"}),
    ("No meat", {"vegetarian"}),
    ("No dairy or gluten", {"dairy-free", "gluten-free"}),
    ("I don't eat meat", {"vegetarian"}),
    ("I dont eat meat", {"vegetarian"}),
    ("I can't have gluten", {"gluten-free"}),
    ("I cannot have dairy", {"dairy-free"}),
    ("She never eats nuts", {"nut-free"}),
    ("Non-dairy milk only", {"dairy-free"}),
    ("No eggs, dairy or gluten", {"dairy-free", "gluten-free"}),
    ("I am allergic to shellfish and nuts", {"nut-free"}),
    ("I'm allergic to shellfish, eggs, sesame and peanuts", {"nut-free"}),
    ("We avoid pork, beef and meat in general", {"vegetarian"}),
])
def test_find_diets(text, expected):
    assert find_diets(text) == expected


@pytest.mark.parametrize("text", [
    "Nuts are fine",
    "I'm not vegetarian",
    "No dietary restrictions",
    "3 days",
    "I love milk in my coffee",
    "Add nutmeg to the oats",
    "I'm non-vegetarian",
    "I eat veggie burgers sometimes",
    "No onions, milk is fine",
    "No onions, but I love milk",
    "No mushrooms. Nuts are great",
])
def test_find_diets_finds_nothing(text):
    assert find_diets(text) == set()


def test_negation_is_per_clause():
    # "No" belongs to the first sentence, so the vegan in the second one counts.
    assert find_diets("No problem. I'm vegan.") == {"vegan"}


@pytest.mark.parametrize("text, expected", [
    ("No mushrooms", {"mushroom"}),
    ("No mushrooms or olives.", {"mushroom", "olive"}),
    ("Dinner without tomatoes", {"tomato"}),
    ("Skip the berries", {"berry"}),
    ("No red peppers", {"red pepper"}),
    ("No red peppers or olives please", {"red pepper", "olive"}),
    ("No mushrooms and olives", {"mushroom", "olive"}),
    ("No mushrooms, olives or onions", {"mushroom", "olive", "onion"}),
    ("No onions in the salad", {"onion"}),
    ("No mushrooms, dinner only", {"mushroom"}),
    ("No red meat", set()),  # a diet (vegetarian), not a refused ingredient
    ("No more mushrooms", {"mushroom"}),
    ("No pies or cookies", {"pie", "cookie"}),
    ("No hummus or couscous", {"hummus", "couscous"}),
    ("No asparagus", {"asparagus"}),
    ("no berries", {"berry"}),
    ("no peaches", {"peach"}),
    ("No nuts or mushrooms", {"mushroom"}),  # nuts is a diet (nut-free), not a refused ingredient
    ("No lunch", set()),
    ("No snacks or desserts", set()),
    ("No dietary restrictions", set()),
    ("No thanks", set()),
    ("No, that's fine", set()),
    ("Not sure yet", set()),
])
def test_find_refused_ingredients(text, expected):
    assert find_refused_ingredients(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("I'm allergic to eggs. Breakfast only.", {"egg"}),
    ("I'm allergic to eggs, soy, and shrimp", {"egg", "soy", "shrimp"}),
    ("I don't eat shellfish", {"shellfish"}),
    ("We do not eat pork", {"pork"}),
    ("I can't have soy", {"soy"}),
    ("I can't eat eggs anymore", {"egg"}),
    ("She can't have anything with eggs", {"egg"}),
    ("We avoid pork and beef", {"pork", "beef"}),
    ("I hate olives", {"olive"}),
    ("I don't like mushrooms", {"mushroom"}),
    ("My son has an egg allergy", {"egg"}),
    ("Egg and soy allergies", {"egg", "soy"}),
    ("Egg-free and soy free please", {"egg", "soy"}),
    ("No dairy, and I'm allergic to eggs", {"egg"}),
    ("I'm allergic to eggs and can't have soy", {"egg", "soy"}),
    ("I'm allergic to eggs but I love chicken, rice and beans", {"egg"}),
    ("I don't eat eggs, chicken is fine", {"egg"}),
])
def test_find_refused_ingredients_without_the_word_no(text, expected):
    assert find_refused_ingredients(text) == expected


@pytest.mark.parametrize("text", [
    "I'm not allergic to eggs",
    "No egg allergy",
    "No food allergies",
    "I don't have eggs at home",
    "I'm cooking for a kid with allergies",
    "I'm allergic to peanuts",
    "I don't eat breakfast",
    "Don't skip the eggs",
    "Chicken, free range if possible",
])
def test_no_refused_ingredients(text):
    assert find_refused_ingredients(text) == set()


def test_is_negated_with_extra_words():
    text = "allergic to nuts"
    position = text.index("nuts")
    assert not is_negated(text, position)
    assert is_negated(text, position, ["allergic"])
