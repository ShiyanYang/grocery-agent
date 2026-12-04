# 🛒 Grocery Agent

A local AI agent that chats with you to build a multi-day meal plan, then turns it into a shopping list
that skips what's already in your pantry. It runs Llama 3 8B on-device with [MLX](https://github.com/ml-explore/mlx).

> 📚 Personal project in building, testing and evaluating an LLM agent.

## How it works

1. **Chat.** The agent asks how many days to plan for, then about your preferences and dietary needs.
   The system prompt lists what's in your pantry, so the model can plan meals that use it.
2. **Check the plan.** When the model replies with a meal plan (JSON), the code checks it:
   - it must match the schema: one entry per meal with day, meal type, meal name and ingredients;
   - it must not add meals you didn't ask for. The meals you ask for or refuse ("dinner only", "no lunch")
     are read from your own messages.
3. **Repair.** A plan that breaks a rule is sent back to the model with feedback such as
   "Remove lunch; I asked only for breakfast and dinner", up to `MAX_REPAIR_ATTEMPTS` (2) times.
4. **Shopping list.** All ingredients from the plan, minus what's already in the pantry (plurals and words
   like "boneless" are handled; see [Known limitations](#known-limitations)).

**In progress: recipe retrieval.** The goal is to give the model a short list of real recipes to plan from,
filtered by your diet and ranked by how much of your pantry they use. So far the diet detection
(`agent/diets.py`) and 143 tagged recipes (`data/recipes.jsonl`) are in; nothing uses them yet.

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

Settings (model path, temperature, file locations) live in `agent/config.py` and can be overridden with
environment variables or a `.env` file (see `.env.example`).

## Usage

```bash
python main.py      # chat to create a meal plan, then print the shopping list
python run_gui.py   # same meal planner in a desktop window, with pantry editing and a meal-plan table
python app.py       # manage the pantry: list, add <item>, remove <item>, help, quit
```

## Project structure

```
agent/
  core.py           # LLM agent: system prompt, meal-plan conversation and self-repair loop
  meal_types.py     # which meals the user asked for or refused, from their messages
  meal_plan.py      # find a meal plan in a model reply and check it (schema, extra meals)
  shopping_list.py  # turn a meal plan into what to buy, leaving out pantry items
  ingredient_match.py  # pantry matching rules shared by the shopping list and the eval
  diets.py          # which diets the user stated and which foods they refused (for recipe retrieval, not used yet)
  pantry.py         # pantry storage (data/pantry.json)
  memory.py         # conversation history (memory/conversation.json)
  config.py         # settings with env-var overrides
data/
  pantry.json       # your pantry
  recipes.jsonl     # 143 recipes with meal types and diet tags (for recipe retrieval, not used yet)
gui/chat_gui.py     # Tkinter GUI for the meal planner (run via run_gui.py)
evals/
  eval.py           # evaluation harness
  data/             # golden eval cases (JSONL), each tagged with failure categories
  results/          # eval run outputs (only eval_results.json is committed)
main.py, app.py     # CLI entry points (meal planner, pantry manager)
run_gui.py          # GUI entry point
FAILURE_TAXONOMY.md # failure categories the eval cases target, and grader errors
test/               # unit tests (pytest): agent, eval, diets, recipe data
```

## Testing & evaluation

```bash
pip install -r requirements-dev.txt   # once, adds pytest, ruff, ty and pre-commit
pytest                            # unit tests (no model needed), with a live progress bar
pytest -v                         # same, listing each test by name
ruff check .                      # lint
ty check                          # type check
python -m evals.eval              # run the agent on evals/data/meal_plan_cases.jsonl, graded by rules + LLM judge
python -m evals.eval --no-judge   # rule checks only (faster)
python -m evals.eval --category conversation   # only the cases tagged with one failure category
```

The judge is Gemma 4 E4B (`models/gemma-4-e4b-it-4bit`, set by `JUDGE_MODEL_PATH`). Download it with
`hf download mlx-community/gemma-4-e4b-it-4bit --local-dir models/gemma-4-e4b-it-4bit`. On 37 hand-labeled
plans it agreed with the human verdict 35 times (Llama 3 8B: 29), but it takes ~55 s per plan.

Each eval case runs several times and is scored with rule checks: day count, meal types,
forbidden ingredients, and pantry items leaking into the shopping list. Shopping items that might be pantry
items (e.g. `brown rice` vs pantry `rice`) don't fail the run; they're listed under `possible_pantry_items`
for review. Words that never change an item are in `SAME_ITEM_QUALIFIERS` in `agent/ingredient_match.py`. The LLM judge additionally
grades diet compliance (including implied ingredients), whether the plan matches the request, and whether
the meals make sense. Each run saves its results to `evals/results/latest.json` (not committed). To update
the results below, copy a full run (all cases, with the judge) to `evals/results/eval_results.json`.

The judge prompt (`JUDGE_SYSTEM` in `evals/eval.py`) follows the
[Hugging Face LLM-as-a-judge guide](https://huggingface.co/learn/cookbook/llm_judge):
- It uses a small 1–5 score with a description for every level, not a wide or unexplained scale.
- The judge lists `issues` before giving its verdict and score, so it looks for problems before it decides.
- Its answer is JSON, which `parse_judge_reply` checks, and it runs at temperature 0 so repeated grading is stable.

### Latest results

Agent: Llama 3 8B (MLX), temperature 0.7. Judge: Gemma 4 E4B. 19 cases × 3 runs (`evals/results/eval_results.json`).
This run is from before the agent's meal-type fixes; a new full run is still to do.

| Category | Cases | Rule checks passed | Judge passed |
|---|:-:|:-:|:-:|
| `shopping_list` | 7 | 100% | 100% |
| `coherence` | 4 | 92% | 92% |
| `plan_shape` | 4 | 75% | 90% |
| `conversation` | 5 | 73% | 93% |
| `constraint` | 11 | 73% | 82% |
| `implied_ingredient` | 5 | 60% | 60% |
| **Overall** | **19** | **77% (44/57)** | **85% (47/55)**¹ |

¹ 2 runs timed out without a plan, so the judge graded 55.

Categories are explained in [FAILURE_TAXONOMY.md](FAILURE_TAXONOMY.md). A run counts as failed in a category if *any*
of its checks fails, so a case can fail `constraint` for a reason other than its diet.

What reading all 57 plans by hand showed:
- **No plan broke a diet**, and all 13 rule-check failures were real.
- **The main failure was extra meals**: 9 runs added breakfast or lunch the user didn't ask for. The meal-type
  fixes since target this.
- **A full week is too long for one reply**: 3 runs timed out or were cut off.
- **The judge missed 4 real problems** that the rule checks caught.

## Known limitations

- Pantry matching works on free-text ingredient names (`agent/ingredient_match.py`). Entries like `brown rice` vs pantry
  `rice` stay on the shopping list, because they may be a different item.
- Meal plans are extracted from the model's reply with a regex, then schema-validated and sent back for repair if invalid.
- The meals the user asked for are read from their words with keyword rules (`agent/meal_types.py`). When the request
  is unclear ("Everything except lunch" with nothing named before), extra meals are not checked.
- A full week of three meals can be too long for one reply at `LLM_MAX_TOKENS` = 1024, and the plan gets cut off.
- Single-user: pantry and memory are plain JSON files with no concurrent-access handling.

See [PRODUCTION_IMPROVEMENTS.md](PRODUCTION_IMPROVEMENTS.md) for planned work.

## License

MIT, see [LICENSE](LICENSE).
