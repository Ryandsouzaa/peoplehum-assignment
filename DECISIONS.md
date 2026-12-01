# Key decisions

Each decision lists the choice, the alternatives considered, and why.

## 1. The model suggests, code decides

**Choice.** The model only produces two things: a list of proposed actions,
and prose. A pure rule engine (`app/engine/rules.py`) validates and applies
every action, and an invariant check (`app/engine/invariants.py`) re-checks
every rule on the result before anything is saved.

**Alternatives.** Let the model return the new state and correct it
afterwards; or one large prompt that parses, judges and narrates.

**Why.** Rules holding in hidden sessions is the most important goal (25%).
With code deciding, no player text and no model mistake can break a rule; the
worst a bad parse can do is run the wrong *legal* action. It also makes the
engine testable without a model: 200+ tests, including a property test of
12,000 random actions that checks every invariant after each one.

## 2. No agent framework; a ~100-line httpx client

**Choice.** Plain `httpx` against the OpenAI-compatible
`/chat/completions` endpoint (`app/llm/client.py`), plus Pydantic for
schemas. No LangChain, LlamaIndex or OpenAI SDK.

**Alternatives.** LangChain or LangGraph for the pipeline; Pydantic AI for
structured output; the OpenAI SDK.

**Why.** Each turn is a fixed sequence (parse, resolve, apply, narrate), not
an agent loop where the model picks tools, so a framework's main features
would go unused. What I need is a timeout on every call, a clear split
between "model unavailable" (503, state unchanged) and "model answered
badly" (retry or fall back), and visible requests. That's easier to see,
test and change live in 100 lines than inside a framework's abstractions.
The cost is writing JSON extraction and retry logic myself; that's ~40 lines
in `app/llm/parser.py`, all tested.

## 3. Prompting the parser: a flat schema, the player's own words, a compact state

**Choice.** The parser fills a deliberately flat schema: each action is an
object with `type` plus optional string fields (`item`, `direction`, `npc`…).
For things, the model copies the player's words ("lamp", "it") rather than
choosing IDs. The prompt lists the eight actions, eight rules and nine short
examples, followed by a compact state summary and the previous turn.

**Alternatives.** The API's nested `{type, args}` shape; asking the model for
world IDs directly; zero-shot.

**Why.** Small models get flat JSON right far more often than nested or tagged
unions. The field order matters too: servers that constrain output to a schema
force its property order, and the first real eval lost the item from every
trade because the schema listed `item` before `npc` while the examples wrote
`npc` first. The order now matches how each action reads, and a test checks
every example against it.

Each call gets a compact summary of the current state (room, exits marked
locked, items here, inventory, health, coins, Marlo's stock if present) and
one line about the previous turn, never the chat history. That keeps prompt
size and latency flat over long sessions (NFR-3; the eval's 60-turn session
measures it), and a summary of the real state is more accurate than the
model's memory of a conversation. The cost is that Marlo doesn't remember
earlier small talk. Copying words keeps the decision of *which* lamp in code, where it
can be checked against what's in the room (decision 5). Few-shot examples
cover the cases a 4B model gets wrong most: "use" for eat/light/unlock,
haggling as talk rather than trade, and injection as no action.

## 4. Validating model output: schema-constrained, then Pydantic, one retry, then fall back

**Choice.** The request includes a JSON Schema as `response_format`, so
Ollama and llama.cpp constrain decoding to it; servers that reject that get
plain JSON mode. Every reply is still parsed and validated with Pydantic
after cheap repairs (code fences, chatter before the JSON, a bare action
object, a nested `args` object). An invalid reply is retried once with the
validation error in the conversation; if that fails, the deterministic rule
parser handles the turn. Actions per turn are capped at 6.

**Alternatives.** Trust constrained decoding alone; retry until valid; ask
the player to rephrase.

**Why.** Constrained decoding makes invalid JSON rare but not impossible, and
it can't stop a valid-looking action with nonsense in it, so validation stays.
One retry fits inside the 30-second turn budget (two calls plus one retry);
more would not. Falling back to the rule parser is better for the player than
an error, and the debug panel shows when it happened.

## 5. Resolving names in code, and asking when unsure

**Choice.** `app/resolver.py` maps the player's words to world IDs using
what's in scope for the action (room items for take, inventory for drop, the
shop for buy). Two matches produce a question ("Which do you mean: the brass
lamp or the oil lamp?"), and the answer ("the brass one") is matched in code
and replays the *whole* original command. "It" means the last item handled,
including earlier in the same command. If the model returns an ID anyway, a
safety net checks that the player's words actually pinned it down.

**Alternatives.** Let the model resolve references and flag ambiguity itself.

**Why.** "Unclear commands lead to a question rather than a guess" is scored,
and a model's ambiguity judgement is neither reliable nor testable. Scope
rules also settle cases that only look ambiguous: "unlock the door" carrying
two keys uses the only key that fits a lock in this room.

## 6. Keeping narration truthful

**Choice.** The narrator never sees the parse. It gets the engine's results,
each marked DONE or FAILED with a true sentence from the engine, plus the
scene and status, plus what changed hands and the route walked. A code check
then rejects narration that names an item not present or involved, says an
uninvolved item was taken, bought or eaten, claims a win that didn't happen,
reasons out loud, or leaks JSON or prompt text; the turn then uses template
narration built from the engine's sentences. If narration leaves out an item
that changed hands, the engine's sentence for it is appended. The debug panel
records when each of these happened and why.

**Alternatives.** Narrate first and validate later; trust the prompt alone;
template narration only.

**Why.** Narrating from validated results makes the common failure (saying a
rejected action worked) structurally impossible. The truth check covers the
next most common one, inventing objects. Templates alone would be truthful
but flat; the model makes the world feel alive, and the fallback keeps it
honest.

## 7. Qwen3 thinking: switched off two ways, constrained by schema, stripped anyway

**Choice.** Every request appends Qwen3's `/no_think` switch to the user
message and sends `reasoning_effort: "none"`; both parser and narrator replies
are constrained by a JSON schema; any `<think>…</think>` block in a reply is
stripped, and thinking returned in a separate field is ignored and counted.
`LLM_DISABLE_THINKING=0` turns the switches off.

**What testing showed.** I first relied on `/no_think` alone. On a real
machine (Ollama, `qwen3:4b`), the model ignored it and thought for ~400
tokens before a one-sentence answer, which is minutes per call on a CPU.
`think: false` and `chat_template_kwargs.enable_thinking: false` were ignored
too. Only `reasoning_effort: "none"` stopped the thinking, but the model then
reasoned in plain text instead ("We are to name one colour…"). Constraining
the reply to a JSON schema removes that room: the first token must be `{`.

**Alternatives.** Let it think and strip the result; rely on `/no_think`.

**Why.** Thinking roughly multiplies latency for no gain on such a short,
structured task, and the turn budget is 30 seconds. The narrator's truth
check also rejects narration that reasons out loud ("the user…", "we are
to…"), falling back to the template. Servers that reject `reasoning_effort`
or `json_schema` with a 400 get a retry without it, remembered for the rest
of the run, so the same code works on Ollama, llama.cpp and vLLM. The debug
panel and `eval_results.json` show how often the model still thought.

## 8. State in SQLite, one transaction per turn, saved last

**Choice.** SQLite (Python's built-in `sqlite3`) with three tables: current
state per session, turn history with full traces, and named save slots. A
turn is computed entirely in memory and written in one transaction only after
narration succeeds.

**Alternatives.** A JSON file per session; saving after the engine step.

**Why.** It survives restarts (FR-2), needs no server, and a transaction means
state and history can never disagree. Saving last is what makes "model timed
out → 503, state unchanged" true at every step. Loading a save also rolls the
story history back, so the UI and the state always match.

## 9. The rule parser as a recall check on the model

**Choice.** After the model parses a command, the rule-based parser parses it
too (instantly, no model call). If the model found no action but the rule
parser did, or the rule parser found the same actions plus more, its parse is
used. On any disagreement about *what* an action is, the model wins. Separately,
a take, drop, use or trade the model left without an item is filled from items
the player actually named, and a direction the player never said becomes a
question.

**Alternatives.** Trust the model alone; let the rule parser overrule the
model whenever they disagree; ask the model again.

**Why.** The first real eval showed the 4B model's mistakes were mostly
omissions (no action for "walk east", only the first step of "go up, north
and east"), and the rule parser is reliable on plain commands like those. It is
less reliable on unusual phrasing (0.60 on held-out turns), so it only adds
what the model missed and never replaces what the model understood. A second
model call would have cost latency for the same gain. Every rescue is recorded
in the turn trace (`parse_source: rules_recovered` or `rules_extended`).

## 10. Assumptions about the missing starter kit

**Choice.** Only the brief PDF was provided, and no starter kit followed, so I
wrote `world.yaml` and `RULES.md` myself, extending the brief's section 5
excerpt to the stated sizes (8 rooms, 12 items, 2 locked doors, 1 shopkeeper),
and wrote the eval sessions and walkthrough. Rules the brief leaves open were
decided as follows:

- **Locked doors** unlock either with `use <key>` or by walking through while
  carrying the key; both count as using it once. The key is kept.
- **Health** changes only on entering the greenhouse (−1) and the well (−3
  unless carrying the rope), and by eating the bread (+3) or the herb (+2),
  capped at 10.
- **Consumed items** are the bread, the herb, the lamp oil (the oil lamp is
  used up when poured into the beacon) and the matches.
- **Selling** pays half the item's value, rounded down; sold items rejoin
  Marlo's stock at full value. He won't buy keys, the matches, the oil lamp
  or the rope, so the game can't become unwinnable by selling.
- **Empty or non-game input** returns 200 with no actions, not an error.

The engine reads all of it from `world.yaml`, so a different world needs no
code changes.
