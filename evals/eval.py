#!/usr/bin/env python3
"""
evals/eval.py - run the Agent against a golden dataset of scripted conversations and score the results.

Each case in the dataset (JSONL, one case per line) holds:
  id      - unique name
  turns   - the user messages fed to the agent, in order ("exit" is sent once they run out)
  pantry  - pantry contents shown to the agent and used for the shopping list
  expect  - properties the meal plan / shopping list must satisfy (all optional):
              days                          number of distinct days in the plan
              meal_types                    exact set of meal types expected
              forbidden_ingredients         terms that must not appear in any ingredient
              forbidden_exceptions          phrases that exempt an ingredient from that check
                                            (e.g. "gluten-free" so "gluten-free soy sauce" is allowed)
              shopping_list_excludes_pantry no pantry item may appear in the shopping list
                                            (entries that only might be pantry items are listed
                                            under possible_pantry_items for review, see below)
              min_turns_used                the agent must read at least this many user turns before making
                                            the plan (catches a plan made before a late allergy or change of mind)
              judge_criteria                extra instructions for the LLM judge (only used when the LLM judge runs)
  categories - failure categories the case targets (see FAILURE_TAXONOMY.md). The summary reports a
               pass rate per category, and --category runs only the cases in a category.
  note       - what correct behaviour looks like, for people reading the case; not used in scoring

Each case is run --repeats times, each run in its own process with a timeout.

Rule checks are deterministic. Unless --no-judge is given, an LLM (config.JUDGE_MODEL_PATH) additionally grades each plan for
things rules can't see (implied ingredients such as "pasta" under a gluten-free request,
whether meals make sense, whether the plan matches what the user asked for). Judge verdicts are
reported separately from the rule-based pass/fail.

Usage (from the repo root):
  python -m evals.eval                                  # all cases, with the LLM judge
  python -m evals.eval --category conversation --no-judge
  python -m evals.eval --help                           # all options
"""
import argparse
import json
import multiprocessing as mp
import re
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from statistics import mean
from typing import Any

# Running `python evals/eval.py` puts evals/ on the import path, not the repo root,
# so add the root here to make `import agent...` work either way.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from agent.config import config
from agent.core import Agent
from agent.ingredient_match import SAME_ITEM_QUALIFIERS  # noqa: F401  (re-exported: edit the list in agent/ingredient_match.py)
from agent.ingredient_match import normalize as _norm
from agent.ingredient_match import pantry_match as _pantry_match
from agent.ingredient_match import term_pattern as _term_pattern
from agent.memory import Memory

DEFAULT_CASES = str(REPO_ROOT / "evals" / "data" / "meal_plan_cases.jsonl")
# Ordinary runs write here (git-ignored). evals/results/eval_results.json is the committed
# reference run behind the README table: copy a full run there on purpose when updating it.
DEFAULT_OUTPUT = str(REPO_ROOT / "evals" / "results" / "latest.json")


# ============ DATASET ============

def load_cases(path: str) -> list[dict[str, Any]]:
    cases = []
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            case = json.loads(line)
            for key in ("id", "turns"):
                if key not in case:
                    raise ValueError(f"{path}:{lineno}: case missing '{key}'")
            case.setdefault("categories", [])
            case.setdefault("pantry", [])
            case.setdefault("expect", {})
            cases.append(case)
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: duplicate case ids")
    return cases


# ============ SCORING ============

def _contains_term(ingredient: str, term: str) -> bool:
    """Whole-word match allowing a plural suffix, so 'egg' matches 'eggs' but not 'eggplant'."""
    return re.search(_term_pattern(term), _norm(ingredient)) is not None


def _meals(meal_plan: Any) -> list[dict[str, Any]]:
    """Keep only well-formed meal dicts, coercing ingredients to a list of strings."""
    if not isinstance(meal_plan, list):
        return []
    meals = []
    for m in meal_plan:
        if not isinstance(m, dict):
            continue
        ingredients = m.get("ingredients")
        ingredients = [str(i) for i in ingredients] if isinstance(ingredients, list) else []
        meals.append({**m, "ingredients": ingredients})
    return meals


def _check_day_count(meals: list[dict[str, Any]], expected_days: int):
    """Count distinct day labels ('Day 1', 'day 1 ' count as the same day)."""
    distinct_days = set()
    for meal in meals:
        day = meal.get("day")
        if day:
            distinct_days.add(_norm(day))
    passed = len(distinct_days) == expected_days
    return passed, len(distinct_days)


def _check_meal_types(meals: list[dict[str, Any]], expected_types: list[str]):
    """The set of meal types in the plan must equal the expected set exactly."""
    found_types = set()
    for meal in meals:
        meal_type = meal.get("meal_type")
        if meal_type:
            found_types.add(_norm(meal_type))

    wanted_types = set()
    for meal_type in expected_types:
        wanted_types.add(_norm(meal_type))

    passed = found_types == wanted_types
    return passed, sorted(found_types)


def _is_forbidden(text: str, forbidden_terms: list[str], exceptions: list[str]) -> bool:
    """True if `text` contains a forbidden term and no exception phrase."""
    for exception in exceptions:
        if exception in _norm(text):
            return False  # e.g. "gluten-free soy sauce" is allowed
    for term in forbidden_terms:
        if _contains_term(text, term):
            return True
    return False


def _check_forbidden(meals: list[dict[str, Any]], forbidden_terms: list[str],
                     exception_phrases: list[str]):
    """No ingredient or meal name may contain a forbidden term (unless an exception applies)."""
    exceptions = [_norm(phrase) for phrase in exception_phrases]

    hits = set()
    for meal in meals:
        # Meal names are scanned too: "Chicken Curry" is a violation even if "chicken" isn't listed.
        texts_to_check = meal["ingredients"] + [str(meal.get("meal_name", ""))]
        for text in texts_to_check:
            if text and _is_forbidden(text, forbidden_terms, exceptions):
                hits.add(text)

    passed = len(hits) == 0
    return passed, sorted(hits)


def _check_pantry_excluded(shopping_list: list[str] | None, pantry: list[str]):
    """No shopping-list entry may be something already in the pantry.

    Returns (passed, leaked, possible). Only leaked entries fail the check; possible ones
    need a human decision (see SAME_ITEM_QUALIFIERS).
    """
    pantry_items = [item for item in pantry if _norm(item)]  # ignore blank pantry entries

    leaked = []
    possible = []
    for item in shopping_list or []:
        results = [_pantry_match(item, pantry_item) for pantry_item in pantry_items]
        if "leak" in results:
            leaked.append(item)
        elif "possible" in results:
            possible.append(item)
    passed = len(leaked) == 0
    return passed, leaked, possible


def score_run(case: dict[str, Any], meal_plan: Any,
              shopping_list: list[str] | None,
              turns_used: int | None = None) -> dict[str, Any]:
    """Return {check_name: bool} plus details for every expectation in the case.

    Only the checks listed in the case's `expect` block are run. Every check fails when
    there is no meal plan. Malformed meals (missing keys, wrong types) fail the relevant
    checks instead of raising.
    """
    expect = case.get("expect", {})
    checks: dict[str, bool] = {}
    details: dict[str, Any] = {}

    meals = _meals(meal_plan)
    has_plan = len(meals) > 0

    # valid_plan: there is a plan, and every entry in it is a well-formed meal.
    malformed_count = len(meal_plan) - len(meals) if has_plan else 0
    checks["valid_plan"] = has_plan and malformed_count == 0
    if malformed_count > 0:
        details["malformed_meals"] = malformed_count

    if "days" in expect:
        passed, detail = _check_day_count(meals, expect["days"])
        checks["days"] = has_plan and passed
        details["days"] = detail

    if "meal_types" in expect:
        passed, detail = _check_meal_types(meals, expect["meal_types"])
        checks["meal_types"] = has_plan and passed
        details["meal_types"] = detail

    if "forbidden_ingredients" in expect:
        passed, detail = _check_forbidden(meals, expect["forbidden_ingredients"],
                                          expect.get("forbidden_exceptions", []))
        checks["forbidden_ingredients"] = has_plan and passed
        details["forbidden_hits"] = detail

    if expect.get("shopping_list_excludes_pantry"):
        passed, leaked, possible = _check_pantry_excluded(shopping_list, case.get("pantry", []))
        checks["shopping_list_excludes_pantry"] = has_plan and passed
        details["pantry_items_in_shopping_list"] = leaked
        details["possible_pantry_items"] = possible

    if "min_turns_used" in expect:
        # turns_used is None when the run timed out before reporting it.
        passed = turns_used is not None and turns_used >= expect["min_turns_used"]
        checks["min_turns_used"] = has_plan and passed
        details["turns_used"] = turns_used

    all_passed = all(checks.values())
    return {"passed": all_passed, "checks": checks, "details": details}


# ============ LLM JUDGE ============

JUDGE_SYSTEM = """You are a strict evaluator of meal plans produced by a grocery assistant.
You are given the user's messages and the meal plan. Judge ONLY the plan against what the user asked.

Answer with a single JSON object and nothing else. Write "issues" first, so you look for
problems before you decide the verdict and score:
{
  "issues": ["short description of each problem found"],
  "diet_compliant": true|false,   // every meal respects all stated restrictions and allergies,
                                  // including implied ingredients (e.g. pasta, bread, soy sauce
                                  // contain gluten; pesto usually contains nuts; gelatin is not vegetarian)
  "matches_request": true|false,  // days, meals per day, and preferences (e.g. "quick") are honoured
  "coherent": true|false,         // each meal is a real, sensible dish and its ingredients fit its name
  "score": 1-5,                   // overall quality:
                                  //   1 = unusable: breaks a restriction, or meals are not real dishes
                                  //   2 = poor: major problems, e.g. most meals are missing key ingredients
                                  //   3 = acceptable: usable, but with several noticeable issues
                                  //   4 = good: only minor issues, e.g. one vague ingredient
                                  //   5 = excellent: no issues found
}"""

JUDGE_FIELDS = ("diet_compliant", "matches_request", "coherent")


def build_judge_messages(case: dict[str, Any], meal_plan: list[dict[str, Any]]) -> list[dict[str, str]]:
    user_turns = "\n".join(f"- {t}" for t in case["turns"])
    extra = case.get("expect", {}).get("judge_criteria")
    content = (f"User messages:\n{user_turns}\n\n"
               f"Meal plan:\n{json.dumps(meal_plan, indent=2, ensure_ascii=False)}")
    if extra:
        content += f"\n\nAdditional criteria:\n{extra}"
    return [{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": content}]


def parse_judge_reply(reply: str) -> dict[str, Any]:
    """Extract the judge's JSON verdict; return {'error': ...} if it can't be parsed."""
    # Gemma 4 writes its reasoning first, ending with <channel|>; the verdict comes after it.
    if "<channel|>" in reply:
        reply = reply.split("<channel|>")[-1]
    match = re.search(r"\{.*\}", reply, re.DOTALL)
    if not match:
        return {"error": "no JSON in judge reply", "raw": reply}
    try:
        verdict = json.loads(match.group())
    except json.JSONDecodeError as e:
        return {"error": f"invalid judge JSON: {e}", "raw": reply}
    if not isinstance(verdict, dict) or any(not isinstance(verdict.get(f), bool) for f in JUDGE_FIELDS):
        return {"error": "judge verdict missing boolean fields", "raw": reply}
    score = verdict.get("score")
    verdict["score"] = score if isinstance(score, (int, float)) and 1 <= score <= 5 else None
    verdict["issues"] = [str(i) for i in verdict.get("issues", [])] if isinstance(verdict.get("issues"), list) else []
    verdict["passed"] = all(verdict[f] for f in JUDGE_FIELDS)
    return verdict


def judge_run(case: dict[str, Any], meal_plan: list[dict[str, Any]] | None,
              generate_fn: Callable[[list[dict[str, str]]], str]) -> dict[str, Any]:
    """Ask an LLM to grade the plan. generate_fn takes chat messages and returns the reply text."""
    if not meal_plan:
        return {"passed": False, "score": None, "issues": ["no meal plan"],
                **{f: False for f in JUDGE_FIELDS}}
    try:
        return parse_judge_reply(generate_fn(build_judge_messages(case, meal_plan)))
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


# ============ RUNNING ============

def _worker(model_path: str, case: dict[str, Any], q: mp.Queue,
            judge_model: str | None = None, use_recipes: bool = True) -> None:
    transcript: list[str] = []
    turns_used = 0
    try:
        t0 = time.time()
        agent = Agent(model_path)
        load_time = time.time() - t0
        if not use_recipes:
            # Passed in, not set on config: this runs in a child process with its own config.
            agent.recipes = []

        # Keep eval conversations out of the user's real memory file.
        tmpdir = tempfile.mkdtemp(prefix="grocery_eval_")
        agent.memory = Memory(storage_file=str(Path(tmpdir) / "conversation.json"))

        turns = iter(case["turns"])

        def scripted_input(prompt: str = "") -> str:
            nonlocal turns_used
            try:
                text = next(turns)
            except StopIteration:
                text = "exit"
            else:
                turns_used += 1
            transcript.append(f"{prompt}{text}")
            return text

        t1 = time.time()
        meal_plan = agent.generate_meal_plan(input_fn=scripted_input, output_fn=transcript.append,
                                             pantry_list=case["pantry"])
        meal_time = time.time() - t1

        t2 = time.time()
        shopping_list = agent.generate_shopping_list(meal_plan, pantry_list=case["pantry"]) if meal_plan else []
        shopping_time = time.time() - t2

        judge, judge_time = None, None
        if judge_model:
            t3 = time.time()
            # Judge at temperature 0 so repeated grading of the same plan is stable.
            judge_agent = agent if judge_model == model_path else Agent(judge_model)
            judge = judge_run(case, meal_plan,
                              lambda msgs: judge_agent.generate_text(msgs, temperature=0.0,
                                                                     max_tokens=config.JUDGE_MAX_TOKENS))
            judge_time = time.time() - t3

        q.put({
            "meal_plan": meal_plan,
            "shopping_list": shopping_list,
            "turns_used": turns_used,
            "load_time": load_time,
            "meal_time": meal_time,
            "shopping_time": shopping_time,
            "judge": judge,
            "judge_time": judge_time,
            "transcript": transcript,
            "error": None,
        })
    except Exception as e:
        q.put({"meal_plan": None, "shopping_list": None, "turns_used": turns_used,
               "transcript": transcript, "error": f"{type(e).__name__}: {e}"})


def run_once(model_path: str, case: dict[str, Any], timeout: int,
             judge_model: str | None = None, use_recipes: bool = True) -> dict[str, Any]:
    q: mp.Queue = mp.Queue()
    p = mp.Process(target=_worker, args=(model_path, case, q, judge_model, use_recipes))
    p.start()
    try:
        # Read before join: a child blocked writing a large result to the queue never exits.
        return q.get(timeout=timeout)
    except Exception:
        return {"meal_plan": None, "shopping_list": None, "error": "timeout"}
    finally:
        if p.is_alive():
            p.terminate()
        p.join()


def _rate(values: list[bool]) -> float:
    return round(sum(values) / len(values), 3) if values else 0.0


def _possible_pantry_items(runs: list[dict[str, Any]]) -> list[str]:
    """Shopping-list entries that might be pantry items, collected across runs for review."""
    items = set()
    for run in runs:
        for item in run.get("details", {}).get("possible_pantry_items", []):
            items.add(item)
    return sorted(items)


def _judge_summary(runs: list[dict[str, Any]]) -> dict[str, Any] | None:
    verdicts = [r["judge"] for r in runs if isinstance(r.get("judge"), dict)]
    if not verdicts:
        return None
    graded = [v for v in verdicts if "error" not in v]
    scores = [v["score"] for v in graded if v.get("score") is not None]
    return {
        "pass_rate": _rate([v["passed"] for v in graded]),
        **{f"{f}_rate": _rate([v[f] for v in graded]) for f in JUDGE_FIELDS},
        "avg_score": round(mean(scores), 2) if scores else None,
        "judge_errors": len(verdicts) - len(graded),
    }


def category_summary(cases: list[dict[str, Any]], runs: list[dict[str, Any]]) -> dict[str, Any]:
    """Pass rates per failure category, so you can see which kind of failure is most common.

    A case can have several categories, so one run can count towards more than one category.
    Works on saved results too: pass the cases and the "runs" list from eval_results.json.
    """
    categories_by_case = {}
    for case in cases:
        categories_by_case[case["id"]] = case.get("categories", [])

    runs_by_category: dict[str, list[dict[str, Any]]] = {}
    for run in runs:
        for category in categories_by_case.get(run["case"], []):
            runs_by_category.setdefault(category, []).append(run)

    summary = {}
    for category in sorted(runs_by_category):
        category_runs = runs_by_category[category]
        case_ids = set()
        for run in category_runs:
            case_ids.add(run["case"])
        summary[category] = {
            "cases": len(case_ids),
            "runs": len(category_runs),
            "pass_rate": _rate([run["passed"] for run in category_runs]),
        }
        judge = _judge_summary(category_runs)
        if judge:
            summary[category]["judge_pass_rate"] = judge["pass_rate"]
    return summary


def evaluate(model_path: str, cases: list[dict[str, Any]], repeats: int = 3, timeout: int = 300,
             output: str = DEFAULT_OUTPUT, judge_model: str | None = None,
             use_recipes: bool = True) -> dict[str, Any]:
    runs: list[dict[str, Any]] = []
    case_summaries: dict[str, dict[str, Any]] = {}

    for case in cases:
        case_runs: list[dict[str, Any]] = []
        for i in range(max(1, repeats)):
            print(f"[{case['id']}] run {i + 1}/{repeats} ...", flush=True)
            result = run_once(model_path, case, timeout, judge_model, use_recipes)
            score = score_run(case, result.get("meal_plan"), result.get("shopping_list"),
                              result.get("turns_used"))
            run: dict[str, Any] = {"case": case["id"], "repeat": i + 1, **result, **score}
            print(f"  passed={score['passed']} checks={score['checks']} error={result.get('error')}")
            if result.get("judge"):
                j = result["judge"]
                print(f"  judge: passed={j.get('passed')} score={j.get('score')} "
                      f"issues={j.get('issues')} error={j.get('error')}")
            case_runs.append(run)
        runs.extend(case_runs)

        check_names = case_runs[0]["checks"].keys()
        meal_times = [r["meal_time"] for r in case_runs if r.get("meal_time") is not None]
        case_summaries[case["id"]] = {
            "pass_rate": _rate([r["passed"] for r in case_runs]),
            "check_pass_rates": {c: _rate([r["checks"][c] for r in case_runs]) for c in check_names},
            "errors": sum(1 for r in case_runs if r.get("error") and r["error"] != "timeout"),
            "timeouts": sum(1 for r in case_runs if r.get("error") == "timeout"),
            "avg_turns_used": round(mean(r.get("turns_used", 0) for r in case_runs), 2),
            "avg_meal_time_s": round(mean(meal_times), 2) if meal_times else None,
            "possible_pantry_items": _possible_pantry_items(case_runs),
        }
        judge_summary = _judge_summary(case_runs)
        if judge_summary:
            case_summaries[case["id"]]["judge"] = judge_summary

    summary = {
        "model": Path(model_path).name,
        "temperature": config.LLM_TEMPERATURE,
        "recipe_retrieval": use_recipes,
        "cases": len(cases),
        "repeats": repeats,
        "overall_pass_rate": _rate([r["passed"] for r in runs]),
        "errors": sum(s["errors"] for s in case_summaries.values()),
        "timeouts": sum(s["timeouts"] for s in case_summaries.values()),
        "per_category": category_summary(cases, runs),
        "per_case": case_summaries,
        "possible_pantry_items_to_review": _possible_pantry_items(runs),
    }
    if judge_model:
        summary["judge_model"] = Path(judge_model).name
        summary["judge"] = _judge_summary(runs)

    results = {"summary": summary, "runs": runs}
    # The output folder may not exist yet (e.g. a custom --output path).
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    print(f"\nSaved evaluation to {output}")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return results


def _cli():
    p = argparse.ArgumentParser(description="Evaluate the Agent against a golden dataset.")
    p.add_argument("--model", "-m", default=config.MODEL_PATH, help="Path to MLX model directory")
    p.add_argument("--cases", "-c", default=DEFAULT_CASES, help="JSONL file of golden cases")
    p.add_argument("--case", action="append", help="Only run the case with this id (repeatable)")
    p.add_argument("--category", action="append",
                   help="Only run cases tagged with this failure category, e.g. conversation (repeatable)")
    p.add_argument("--repeats", "-n", type=int, default=3, help="Runs per case")
    p.add_argument("--timeout", "-t", type=int, default=300, help="Timeout (seconds) per run, including model load")
    p.add_argument("--output", "-o", default=DEFAULT_OUTPUT, help="Output JSON file for results")
    p.add_argument("--judge-model", "-j", default=config.JUDGE_MODEL_PATH,
                   help="MLX model directory used as the LLM judge (default: config.JUDGE_MODEL_PATH). "
                        "Pass the same path as --model to reuse the loaded model.")
    p.add_argument("--no-judge", action="store_true", help="Run rule checks only, without the LLM judge")
    p.add_argument("--no-recipes", action="store_true",
                   help="Turn recipe retrieval off, to compare results with and without it")
    args = p.parse_args()
    if args.no_judge:
        args.judge_model = None

    cases = load_cases(args.cases)
    if args.case:
        unknown = set(args.case) - {c["id"] for c in cases}
        if unknown:
            p.error(f"unknown case id(s): {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c["id"] in args.case]
    if args.category:
        known = set()
        for case in cases:
            known.update(case["categories"])
        unknown = set(args.category) - known
        if unknown:
            p.error(f"unknown category(ies): {', '.join(sorted(unknown))}. Known: {', '.join(sorted(known))}")
        selected = []
        for case in cases:
            if set(case["categories"]) & set(args.category):
                selected.append(case)
        cases = selected
    evaluate(args.model, cases, args.repeats, args.timeout, args.output, args.judge_model,
             use_recipes=not args.no_recipes)


if __name__ == "__main__":
    _cli()
