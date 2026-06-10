# Harness V2 — Three-Agent Autonomous Development System

## Context

Based on Anthropic's [harness design for long-running apps](https://www.anthropic.com/engineering/harness-design-long-running-apps), this project implements a **three-agent architecture** (Planner → Generator → Evaluator) in Python, powered by Qwen models. The harness autonomously builds general-purpose applications through iterative generation and evaluation cycles, with file-based inter-agent communication and crash recovery.

---

## Project Structure

```
harness_v2/
├── .env                          # DASHSCOPE_API_KEY
├── config.yaml                   # Primary config
├── requirements.txt              # openai, pyyaml, rich
├── run.py                        # CLI entry point
├── core/                         # Shared infrastructure
│   ├── __init__.py
│   ├── config.py                 # YAML config loader
│   ├── logger.py                 # Structured dual-output logger
│   ├── guard.py                  # Input safety + PII redaction
│   ├── llm_client.py            # OpenAI-compatible client + token tracking
│   ├── memory.py                 # JSON-backed key-value memory
│   ├── session.py                # Conversation session management
│   └── tools.py                  # Tool registry + sandbox execution
├── agents/                       # Three agent personas
│   ├── __init__.py
│   ├── base_agent.py             # Abstract base: LLM calls, tool loop, JSON parsing
│   ├── planner.py                # Expands prompt → spec + sprint plan
│   ├── generator.py              # Implements features sprint-by-sprint
│   └── evaluator.py              # Grades work against acceptance criteria
├── orchestrator/                 # Coordination layer
│   ├── __init__.py
│   ├── state_machine.py          # States: INIT→PLANNING→GENERATING↔EVALUATING→DONE
│   ├── runner.py                 # Top-level run loop + iteration management
│   ├── workspace.py              # File-based inter-agent communication
│   └── context.py                # Builds per-agent context from workspace files
├── prompts/                      # Externalized prompt templates
│   ├── __init__.py
│   ├── planner_prompt.md
│   ├── generator_prompt.md
│   ├── evaluator_prompt.md
│   ├── spec_template.md
│   ├── feedback_template.md
│   └── handoff_template.md
└── output/                       # Generated apps (created at runtime)
```

---

## Task 1: Core Infrastructure (`core/`)

**Files:** `config.py`, `logger.py`, `guard.py`, `llm_client.py`, `memory.py`, `session.py`, `tools.py`

- **`config.py`** — `HarnessConfig` dataclass loaded from `config.yaml`. Nested dataclasses for model/orchestration/cost config. Merges env vars.
- **`llm_client.py`** — `LLMClient` wrapping OpenAI-compatible DashScope API. Retry with exponential backoff. `TokenTracker` for cost monitoring. Model fallback.
- **`logger.py`** — Dual console (`rich`) + JSON file logging.
- **`guard.py`** — Input safety filters, block dangerous commands.
- **`memory.py`** — JSON-backed key-value store with auto-trim.
- **`session.py`** — Message history management with save/load.
- **`tools.py`** — Tool registry: `write_file`, `read_file`, `run_python`, `run_shell`, `list_files`. Sandbox enforcement.

## Task 2: Agent Base Class (`agents/base_agent.py`)

- `BaseAgent(ABC)` with `LLMClient`, `Session`, `Workspace`
- Tool dispatch loop: LLM outputs JSON tool calls → agent dispatches
- `_extract_json_from_response()` — robust JSON extraction from LLM output
- Abstract `execute(**kwargs)` method

## Task 3: Planner Agent (`agents/planner.py`)

- User prompt → `spec.md` (features, user stories, architecture, acceptance criteria) + `sprint_plan.json`
- Self-validates completeness before writing to workspace
- Outputs `PlanResult` with `list[Sprint]`

## Task 4: Generator Agent (`agents/generator.py`)

- Reads spec + sprint + evaluator feedback from workspace
- Implements via tool loop (write_file, run_python for tests)
- Self-evaluates before handoff
- Outputs `GenerationResult` with file manifest

## Task 5: Evaluator Agent (`agents/evaluator.py`)

- Reads spec + acceptance criteria + generated source code
- Grades each criterion: PASS / FAIL / PARTIAL with file:line references
- Four weighted dimensions: Correctness (40%), Completeness (30%), Code Quality (15%), Integration (15%)
- Strict/skeptical prompt to counteract LLM self-praise

## Task 6: Orchestrator (`orchestrator/`)

- **`state_machine.py`** — FSM with `state.json` persistence for crash recovery
- **`workspace.py`** — Per-run output directory management
- **`context.py`** — Builds per-agent context from workspace files
- **`runner.py`** — Plan once → per sprint: generate → evaluate → repeat (max 5 rounds, convergence detection)

## Task 7: Prompt Templates (`prompts/`)

Six markdown templates with `{placeholders}` for planner, generator, evaluator system prompts, spec format, feedback format, and handoff format.

## Task 8: CLI Entry Point (`run.py`)

```bash
python run.py --prompt "Build a CLI task manager"
python run.py --resume <run_id>
python run.py --status <run_id>
```

## Task 9: Configuration Files

- `config.yaml` — API, models (qwen-max/planner+generator, qwen-plus/evaluator), LLM params, limits, retries, cost prices, budget limit
- `.env` — `DASHSCOPE_API_KEY`
- `requirements.txt` — `openai>=1.0.0`, `pyyaml>=6.0`, `rich>=13.0`, `python-dotenv>=1.0.0`

---

## Key Design Principles

1. **File-based communication** — Agents share nothing in-memory; all handoffs via workspace files
2. **Fresh sessions per agent** — Clean context window each time; context carried via files only
3. **Separation of doing and judging** — Evaluator is explicitly skeptical, generator can't self-praise
4. **Iterative refinement** — Generate → critique with specific findings → fix → repeat until threshold

---

## Verification

1. `python run.py --dry-run --prompt "Build a hello world CLI"` — planner produces valid spec
2. `python run.py --prompt "Build a Python calculator" --max-rounds 2` — full pipeline works
3. Kill mid-run → `python run.py --resume <run_id>` — crash recovery works
4. Verify token/cost summary printed at end of run