"""
core.py - the meal-planning chat with the model, and the shopping list that follows it.

The text rules live in their own modules:
    meal_types.py     which meals the user asked for
    diets.py          which diets the user stated and which foods they refused
    recipes.py        real recipes that fit, shown to the model to plan from
    meal_plan.py      finding and checking a plan in a model reply
    shopping_list.py  what to buy once there is a plan
"""
import logging
from collections.abc import Callable
from typing import Any

from mlx_lm import generate, load
from mlx_lm.sample_utils import make_sampler

from agent.config import config
from agent.diets import find_diets, find_refused_ingredients
from agent.meal_plan import MealPlan, check_meal_plan
from agent.meal_types import update_requested_meal_types
from agent.memory import Memory
from agent.pantry import list_items
from agent.recipes import Recipe, find_recipes, format_recipes, load_recipes
from agent.shopping_list import build_shopping_list

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """Your role is to assist the user with meal planning.

CRITICAL INSTRUCTIONS:
1. The first question is always about the number of days for meal planning.
2. You need to understand the user's preferences and dietary restrictions.
3. Plan only the meals the user asks for (breakfast, lunch, dinner) and do not add extra meals.
4. After each question, your next response is either a follow-up question or the meal plan.
5. The meal plan response must be in JSON format only. It must follow this schema:
'''
[
  {"day": "Day 1", "meal_type": "<a meal the user asked for>", "meal_name": "...", "ingredients": ["...", "..."]},
  {"day": "Day 1", "meal_type": "<a meal the user asked for>", "meal_name": "...", "ingredients": ["...", "..."]}
]
'''
"""

EMPTY_PANTRY_RULE = "6. The user's pantry is empty, so every ingredient will need to be bought."

PANTRY_RULE = """6. The user's pantry already has: {items}.
   Where they fit what the user asked for, build meals that include these items so less needs to be bought.
   You do not need to use every item, and never break the user's wishes or dietary needs to use one.
   Buying ingredients is expected. Each meal must list every ingredient the dish needs, including ones that are not in the pantry, and the ingredients must match the meal name (for example, Lentil Soup needs lentils). Never leave out an ingredient because it is not in the pantry."""

RECIPE_RULE = """7. Here are real recipes that fit what the user has said so far:
{recipes}
   Build the meal plan from these recipes where they fit what the user asked for. You may adapt them, or use other
   dishes if none fit. Each meal must still list every ingredient it needs."""

EXIT_WORDS = ("exit", "quit", "bye")


def build_system_prompt(pantry_list: list[str], recipes: list[Recipe] | None = None) -> str:
    """The system prompt, with a rule that tells the model what is in the pantry.

    If recipes are given, a last rule lists them for the model to plan from.
    """
    pantry_items = []
    for item in pantry_list:
        if isinstance(item, str) and item.strip():
            pantry_items.append(item.strip())

    if pantry_items:
        pantry_rule = PANTRY_RULE.format(items=", ".join(pantry_items))
    else:
        pantry_rule = EMPTY_PANTRY_RULE
    prompt = SYSTEM_PROMPT + pantry_rule + "\n"
    if recipes:
        prompt += RECIPE_RULE.format(recipes=format_recipes(recipes)) + "\n"
    return prompt


class Agent:
    """Chats with the user to make a meal plan, then works out the shopping list."""

    _model_cache: dict[str, tuple[Any, Any]] = {}

    @classmethod
    def get_model(cls, model_path: str) -> Any:
        """Load a model once per path and reuse it across agent instances."""
        if model_path not in cls._model_cache:
            # mlx_lm's load() is typed to return (model, tokenizer) or (model, tokenizer, config).
            # Without return_config it is always the first, so keep the first two items.
            loaded = load(model_path)
            model = loaded[0]
            tokenizer = loaded[1]
            cls._model_cache[model_path] = (model, tokenizer)
        return cls._model_cache[model_path]

    def __init__(self, model_path: str):
        self.llm, self.tokenizer = self.get_model(model_path)
        self.memory = Memory()
        # Recipes shown to the model; an empty list turns recipe retrieval off.
        self.recipes: list[Recipe] = []
        if config.USE_RECIPE_RETRIEVAL:
            self.recipes = load_recipes(config.RECIPES_FILE)

    def generate_text(self, messages: list[dict[str, str]], temperature: float | None = None,
                      max_tokens: int | None = None) -> str:
        """Generate a response from chat messages using the MLX model."""
        prompt = self.tokenizer.apply_chat_template(
            messages,
            tokenize=False,
            add_generation_prompt=True,
        )
        if temperature is None:
            temperature = config.LLM_TEMPERATURE
        return generate(
            self.llm,
            self.tokenizer,
            prompt=prompt,
            max_tokens=max_tokens or config.LLM_MAX_TOKENS,
            sampler=make_sampler(temp=temperature),
        ).strip()

    def get_pantry_items(self) -> list[str]:
        """The pantry items on disk, or an empty list if they can't be read."""
        try:
            return list_items() or []
        except Exception as e:
            logger.error(f"Failed to read pantry: {e}")
            return []

    def generate_meal_plan(self, input_fn: Callable[[str], str] | None = None,
                           output_fn: Callable[[str], None] | None = None,
                           pantry_list: list[str] | None = None) -> MealPlan | None:
        """Chat with the user until the model produces a valid meal plan, or the user exits.

        input_fn / output_fn default to the terminal (input / print); the eval
        harness passes scripted versions so a conversation can run without stdin.
        The pantry is shown to the model so it can plan meals that use it.
        If pantry_list is None, the pantry is read from disk.
        """
        input_fn = input_fn or input
        output_fn = output_fn or print
        if pantry_list is None:
            pantry_list = self.get_pantry_items()

        messages = [{"role": "system", "content": build_system_prompt(pantry_list)}]
        # Meal types the user has named so far. Built from the user's own messages only: repair
        # feedback is also sent as a user message and names the extra meal ("Remove lunch ..."),
        # so reading it would make that meal look requested.
        requested_meal_types: set[str] = set()
        # For picking recipes, also from the user's own messages only.
        diets: set[str] = set()
        refused_foods: set[str] = set()
        user_messages: list[str] = []

        output_fn("Hi I am your meal planning assistant. How many days do you want to prepare for meals?")
        while True:
            try:
                user_input = input_fn("You: ")
            except EOFError:
                user_input = "exit"
            if user_input.strip().lower() in EXIT_WORDS:
                output_fn("See you next time : )")
                return None

            messages.append({"role": "user", "content": user_input})
            self.memory.add(f"User: {user_input}")
            requested_meal_types = update_requested_meal_types(requested_meal_types, user_input)

            # The model can send the plan after any message, so the recipes it sees must be up to date.
            user_messages.append(user_input)
            diets |= find_diets(user_input)
            refused_foods |= find_refused_ingredients(user_input)
            recipes = self._pick_recipes(diets, requested_meal_types, refused_foods, pantry_list,
                                         " ".join(user_messages))
            messages[0] = {"role": "system", "content": build_system_prompt(pantry_list, recipes)}

            plan = self._reply_with_repairs(messages, requested_meal_types, output_fn)
            if plan is not None:
                output_fn("Meal plan generated.")
                return plan

    def _pick_recipes(self, diets: set[str], meal_types: set[str], refused_foods: set[str],
                      pantry_list: list[str], user_text: str) -> list[Recipe]:
        """The recipes to show the model for what the user has said so far; [] if retrieval is off."""
        if not self.recipes:
            return []
        recipes = find_recipes(
            self.recipes,
            diets=diets,
            meal_types=meal_types,
            refused=refused_foods,
            pantry=pantry_list,
            user_text=user_text,
            per_meal_type=config.RECIPES_PER_MEAL_TYPE,
        )
        names = []
        for recipe in recipes:
            names.append(recipe["name"])
        logger.debug(f"Recipes for diets={sorted(diets)} meal_types={sorted(meal_types)} "
                     f"refused={sorted(refused_foods)}: {names}")
        return recipes

    def _reply_with_repairs(self, messages: list[dict[str, str]], requested_meal_types: set[str],
                            output_fn: Callable[[str], None]) -> MealPlan | None:
        """Get the model's next reply; if it is a plan that breaks a rule, ask the model to fix it.

        Returns the valid plan, or None if the reply was not a plan (e.g. a follow-up question)
        or the plan was still broken after config.MAX_REPAIR_ATTEMPTS fixes.
        """
        content = self._reply(messages, output_fn)
        plan, feedback = check_meal_plan(content, requested_meal_types)

        attempts = 0
        while feedback and attempts < config.MAX_REPAIR_ATTEMPTS:
            attempts += 1
            output_fn(f"Meal plan rejected, asking for a fix "
                      f"(attempt {attempts}/{config.MAX_REPAIR_ATTEMPTS}): {feedback}")
            messages.append({"role": "user", "content": feedback})
            content = self._reply(messages, output_fn)
            plan, feedback = check_meal_plan(content, requested_meal_types)

        if feedback:
            output_fn(f"Could not get a valid meal plan after {attempts} correction attempt(s): {feedback}")
        return plan

    def _reply(self, messages: list[dict[str, str]], output_fn: Callable[[str], None]) -> str:
        """Generate the assistant's next reply, show it, and record it in history and memory."""
        try:
            content = self.generate_text(messages)
        except (KeyError, IndexError, AttributeError):
            output_fn("MLX model generation is not available")
            raise
        output_fn(f"Answer:{content}")
        messages.append({"role": "assistant", "content": content})
        self.memory.add(f"Assistant: {content}")
        return content

    def generate_shopping_list(self, meal_plan: MealPlan | None,
                               pantry_list: list[str] | None = None) -> list[str]:
        """What to buy for the meal plan, leaving out what is already in the pantry.

        If pantry_list is None, the pantry is read from disk.
        """
        if meal_plan is None:
            logger.warning("No meal plan provided")
            return []
        if pantry_list is None:
            pantry_list = self.get_pantry_items()

        shopping_list = build_shopping_list(meal_plan, pantry_list)
        if shopping_list:
            logger.info(f"Generated shopping list with {len(shopping_list)} items")
        else:
            logger.info("All ingredients available in pantry")
        return shopping_list
