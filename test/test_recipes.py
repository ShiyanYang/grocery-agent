import json

from agent.recipes import find_recipes, format_recipes, load_recipes


def recipe(name, meal_types=("dinner",), diets=(), ingredients=("salt",)):
    return {"name": name, "meal_types": list(meal_types), "diets": list(diets), "ingredients": list(ingredients)}


LENTIL_SOUP = recipe("Lentil Soup", ["lunch", "dinner"], ["vegan", "vegetarian", "nut-free"], ["lentils", "carrot", "onion"])
BEEF_CHILI = recipe("Beef Chili", ["dinner"], ["nut-free"], ["ground beef", "kidney beans", "onion"])
MUSHROOM_RISOTTO = recipe("Mushroom Risotto", ["dinner"], ["vegetarian", "nut-free"], ["rice", "mushrooms", "parmesan cheese"])
PESTO_PASTA = recipe("Pesto Pasta", ["dinner"], ["vegetarian"], ["pasta", "basil pesto"])
OATMEAL = recipe("Oatmeal", ["breakfast"], ["vegetarian", "nut-free"], ["oats", "milk"])
SALMON_BOWL = recipe("Salmon Bowl", ["lunch", "dinner"], ["nut-free"], ["salmon", "rice"])
ALL = [LENTIL_SOUP, BEEF_CHILI, MUSHROOM_RISOTTO, PESTO_PASTA, OATMEAL, SALMON_BOWL]


def names(recipes):
    return [r["name"] for r in recipes]


def test_keeps_only_recipes_safe_for_every_diet():
    found = find_recipes(ALL, diets={"vegetarian", "nut-free"}, meal_types={"dinner"})
    assert names(found) == ["Lentil Soup", "Mushroom Risotto"]


def test_no_diets_keeps_everything():
    found = find_recipes(ALL, meal_types={"dinner"}, per_meal_type=10)
    assert set(names(found)) == {"Lentil Soup", "Beef Chili", "Mushroom Risotto", "Pesto Pasta", "Salmon Bowl"}


def test_leaves_out_refused_foods_in_ingredients_and_names():
    found = find_recipes(ALL, diets={"vegetarian"}, meal_types={"dinner"}, refused={"mushroom"})
    assert "Mushroom Risotto" not in names(found)
    found = find_recipes(ALL, meal_types={"dinner"}, refused={"chili"}, per_meal_type=10)
    assert "Beef Chili" not in names(found)


def test_more_pantry_items_rank_higher():
    found = find_recipes(ALL, meal_types={"dinner"}, pantry=["rice", "parmesan cheese"], per_meal_type=2)
    assert names(found) == ["Mushroom Risotto", "Salmon Bowl"]


def test_pantry_matching_allows_plurals_and_qualifiers():
    found = find_recipes(ALL, meal_types={"dinner"}, pantry=["mushroom"], per_meal_type=1)
    assert names(found) == ["Mushroom Risotto"]


def test_words_the_user_said_rank_higher():
    found = find_recipes(ALL, meal_types={"dinner"}, user_text="I love salmon", per_meal_type=1)
    assert names(found) == ["Salmon Bowl"]


def test_words_the_user_avoids_do_not_rank_higher():
    # "salmon" follows "no", so it must not pull Salmon Bowl to the top; ties are sorted by name.
    found = find_recipes(ALL, meal_types={"dinner"}, user_text="no salmon please", per_meal_type=1)
    assert names(found) == ["Beef Chili"]


def test_picks_per_meal_type_without_repeats():
    # Lentil Soup fits lunch and dinner, but is listed once.
    found = find_recipes(ALL, diets={"vegetarian", "nut-free"}, meal_types={"lunch", "dinner"})
    assert names(found).count("Lentil Soup") == 1
    assert set(names(found)) == {"Lentil Soup", "Mushroom Risotto"}


def test_per_meal_type_limits_each_meal_type():
    found = find_recipes(ALL, meal_types={"dinner"}, per_meal_type=2)
    assert len(found) == 2


def test_no_meal_types_means_breakfast_lunch_and_dinner():
    found = find_recipes(ALL, per_meal_type=1)
    assert names(found) == ["Oatmeal", "Lentil Soup", "Beef Chili"]


def test_same_request_gives_same_order():
    first = find_recipes(ALL, meal_types={"dinner"}, user_text="something warm")
    second = find_recipes(list(reversed(ALL)), meal_types={"dinner"}, user_text="something warm")
    assert names(first) == names(second)


def test_no_matching_recipes_gives_empty_list():
    assert find_recipes(ALL, diets={"vegan"}, meal_types={"breakfast"}) == []
    assert find_recipes([], meal_types={"dinner"}) == []


def test_format_recipes():
    assert format_recipes([LENTIL_SOUP, OATMEAL]) == (
        "- Lentil Soup (lunch, dinner): lentils, carrot, onion\n"
        "- Oatmeal (breakfast): oats, milk"
    )
    assert format_recipes([]) == ""


def test_load_recipes(tmp_path):
    path = tmp_path / "recipes.jsonl"
    path.write_text(json.dumps(LENTIL_SOUP) + "\n\n" + json.dumps(OATMEAL) + "\n")
    assert names(load_recipes(path)) == ["Lentil Soup", "Oatmeal"]


def test_load_recipes_missing_file_gives_empty_list(tmp_path):
    assert load_recipes(tmp_path / "missing.jsonl") == []


def test_real_recipe_file_loads_and_finds_vegetarian_dinners():
    recipes = load_recipes("data/recipes.jsonl")
    found = find_recipes(recipes, diets={"vegetarian"}, meal_types={"dinner"}, pantry=["rice", "onion"])
    assert len(found) == 4
    for r in found:
        assert "vegetarian" in r["diets"]
