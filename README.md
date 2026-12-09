# 🛒 Grocery Agent

A local AI agent that chats with you to build a multi-day meal plan, then turns it into a shopping list
that skips what's already in your pantry. It runs Llama 3 8B on-device with [MLX](https://github.com/ml-explore/mlx).

> 📚 Personal project in building, testing and evaluating an LLM agent.

## How it works

1. **Chat.** The agent asks how many days to plan for, then about your preferences and dietary needs.
   The system prompt lists what's in your pantry, so the model can plan meals that use it.
2. **Recipe retrieval.** After each of your messages, the agent adds up to 4 real recipes per meal you asked for
   to the system prompt (from `data/recipes.jsonl`). It keeps only recipes safe for every diet you stated
   ("I'm vegetarian", "no nuts") and without foods you refused ("no mushrooms"), and ranks first the ones that
   use your pantry. Turn it off with `USE_RECIPE_RETRIEVAL=false`.
3. **Check the plan.** When the model replies with a meal plan (JSON), the code checks that it matches the schema
   and doesn't add meals you didn't ask for ("dinner only", "no lunch").
4. **Repair.** A plan that breaks a rule goes back to the model with feedback, such as
   "Remove lunch; I asked only for breakfast and dinner", up to 2 times.
5. **Shopping list.** Every ingredient in the plan, minus what's already in your pantry.

## Setup

Requires an **Apple Silicon Mac** (MLX) and ~10 GB free disk space.

```bash
git clone https://github.com/ShiyanYang/grocery-agent.git grocery_agent
cd grocery_agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Put an MLX model in `models/llama-3-8b-instruct-mlx/`, for example by converting from Hugging Face:

```bash
mlx_lm.convert --hf-path meta-llama/Meta-Llama-3-8B-Instruct \
  --mlx-path models/llama-3-8b-instruct-mlx -q --q-bits 8
```

Settings (model path, temperature, file locations, recipe retrieval) are in `agent/config.py`. Override them with
environment variables or a `.env` file (see `.env.example`).

## Usage

```bash
python main.py      # chat to create a meal plan, then print the shopping list
python run_gui.py   # the same in a desktop window, with pantry editing and the meal plan as a table
python app.py       # manage the pantry: list, add <item>, remove <item>, help, quit
```

## Project structure

```
agent/
  core.py              # the agent: system prompt, chat loop and self-repair
  meal_types.py        # which meals the user asked for or refused
  diets.py             # which diets the user stated and which foods they refused
  recipes.py           # pick recipes that fit the user's diet and pantry
  meal_plan.py         # find a meal plan in a model reply and check it
  shopping_list.py     # what to buy, leaving out pantry items
  ingredient_match.py  # pantry matching rules, shared with the eval
  pantry.py, memory.py # pantry and conversation storage (JSON files)
  config.py            # settings with env-var overrides
data/
  pantry.json          # your pantry
  recipes.jsonl        # 143 recipes with meal types and diet tags
gui/chat_gui.py        # desktop GUI (Tkinter)
evals/
  eval.py              # evaluation harness
  data/                # eval cases (JSONL), each tagged with failure categories
  results/             # eval results (only eval_results.json is kept up to date)
test/                  # unit tests (pytest)
FAILURE_TAXONOMY.md    # the ways the agent fails, which the eval cases target
```

## Tests

```bash
pip install -r requirements-dev.txt   # once: pytest, ruff, ty, pre-commit
pytest                                # unit tests, no model needed
ruff check .                          # lint
ty check                              # type check
```

## Evaluation

```bash
python -m evals.eval                            # all cases, graded by rule checks and an LLM judge
python -m evals.eval --no-judge                 # rule checks only (much faster)
python -m evals.eval --category conversation    # only cases tagged with one failure category
python -m evals.eval --no-recipes               # with recipe retrieval off, to compare
```

Each case is a scripted conversation, run 3 times:

- **Rule checks:** the number of days, meal types, forbidden ingredients, and pantry items on the shopping list.
  Items that may or may not be pantry items (`brown rice` vs `rice`) don't fail a run; they're listed under
  `possible_pantry_items` for review.
- **LLM judge:** Gemma 4 E4B grades diet compliance (including hidden ingredients like gluten in soy sauce),
  whether the plan matches the request, and whether the meals make sense. Its prompt follows the
  [Hugging Face LLM-as-a-judge guide](https://huggingface.co/learn/cookbook/llm_judge). It takes ~55 s per plan.
  Download it with `hf download mlx-community/gemma-4-e4b-it-4bit --local-dir models/gemma-4-e4b-it-4bit`.

Results go to `evals/results/latest.json`. Copy a full run (all cases, with the judge) to
`evals/results/eval_results.json` to update the table below.

### Latest results

Llama 3 8B, temperature 0.7, judged by Gemma 4 E4B. 19 cases × 3 runs, once with recipe retrieval on (the default)
and once with `--no-recipes`, on the same code.

| Category | Cases | Rule checks: recipes on | Rule checks: off | Judge: recipes on | Judge: off |
|---|:-:|:-:|:-:|:-:|:-:|
| `constraint` | 11 | **97%** | 85% | **94%** | 85% |
| `implied_ingredient` | 5 | **100%** | 87% | **93%** | 80% |
| `conversation` | 5 | **80%** | 73% | **100%** | 80% |
| `plan_shape` | 4 | **67%** | 50% | **89%** | 67% |
| `shopping_list` | 7 | 90% | 90% | 81% | **86%** |
| `coherence` | 4 | 75% | **100%** | 78% | **92%** |
| **Overall** | **19** | **86% (49/57)** | 81% (46/57) | **90% (46/51)**¹ | 83% (45/54)¹ |

¹ The judge only grades runs that finished: 6 runs timed out with recipes on, 3 with them off.

Categories are explained in [FAILURE_TAXONOMY.md](FAILURE_TAXONOMY.md). A run fails a category if *any* of its
checks fails, so a case can fail `constraint` for a reason other than its diet.

Looking at the failures in both runs:

- **The model uses the recipes**: 152 of 175 meals were named after a listed recipe (18 of 179 with recipes off).
- **No plan broke a diet** in either run. The one `forbidden_ingredients` failure (recipes off) is a false alarm:
  "flax eggs" in a vegan plan matched the word "eggs".
- **Fewer runs ended without a plan**: with recipes off, 5 runs ended with the model still asking questions after
  "Please give me the meal plan now" (1 with recipes on).
- **Long plans get cut off**: all 6 timeouts with recipes on are plans longer than one reply allows (see Known
  limitations). `vague_request` timed out 3 of 3 times with recipes on, and 0 of 3 with them off, which is why
  `coherence` is lower. `full_week_three_meals` timed out every time either way.
- **The judge is strict about halal**: it failed halal plans for not saying the chicken was halal.

The gaps are small (3 runs in rule checks), but every category except `coherence` stayed level or improved, so
recipe retrieval stays on by default.

## Known limitations

- **Keyword rules.** Meals, diets and refused foods are read from your messages with keyword rules, so unusual
  phrasings can be missed. Diets only add up: saying you're vegan, then that you eat everything, stays vegan.
- **Pantry matching** works on free-text names. `brown rice` vs pantry `rice` stays on the shopping list, because
  it may be a different item.
- **Long plans.** A full week of three meals can be too long for one reply (`LLM_MAX_TOKENS` = 1024) and gets cut off.
- **The judge isn't validated.** It was compared with human verdicts once, but those labels weren't saved, so the
  check can't be repeated.
- **Single user.** The pantry and memory are plain JSON files with no locking.

See [PRODUCTION_IMPROVEMENTS.md](PRODUCTION_IMPROVEMENTS.md) for planned work.

## License

MIT, see [LICENSE](LICENSE).
