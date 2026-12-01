# AI usage log


## Tools used

| Tool | What for |
|---|---|
| Claude (Anthropic), in the claude.ai app with code tools | Most of the code, tests, eval sessions and first drafts of the docs, working in a cloud workspace from my instructions. It ran the tests, the mock eval and a headless browser itself. |
| Ollama with `qwen3:4b` | The game's runtime model. I first ran it on my laptop (Windows, 16 GB RAM, CPU only), where it ran at ~4 tokens/s, which was enough to diagnose problems but not to run the eval. `make eval` ran on a Google Colab T4 GPU. |
| Google Colab | A free GPU for the eval runs and for recording the demo. |

How I worked with it- I gave it the brief and my constraints (Python and
FastAPI, a good UI, clean commits, PR-sized chunks), and we agreed the plan:
rule engine before UI, no agent framework, the model only suggests actions.

How I checked the work- I didn't take the AI's word that things worked; I
ran them. I ran `make test` on my own laptop, played the game in the
browser with the real model, and ran the AI's diagnostic script on my machine
and on Colab, sending back the real output each time. That's how the
"thinking" problem (item 7) and the slow-laptop problem were found. I ran
`make eval` on a Colab T4 GPU twice and read the failures with the AI,
grouped by cause, before agreeing on fixes; the second run went from 0.84 to
1.00. I then had it read every narration in `logs/turns.jsonl`, because the
metrics don't score prose, which found narration lies (item 10). I asked for
all game text to come out of the code, and for every commit to be one
reviewable step with its own tests. The engine, the resolver and the eval
checker are the parts I went through most closely, since they decide the
rules.

## Example prompts

1.  "This is an assessment… we have to write clean, understandable code that
   is easily understood to the AI or human assessing it with good commit
   messages. Multiple clean commits and PRs need to be there but not
   unnecessary ones."  (the opening brief, with the PDF attached)
2.  "The PDF and instructions are the only thing given… we gotta assume with
   the things given to us and make the project."  This led to writing
   `world.yaml` and `RULES.md` ourselves, recorded in DECISIONS.md §10.
3.  "I feel we can use agent frameworks as that will make our project
   better."  Claude argued against it for a fixed two-call pipeline and
   suggested Pydantic plus a thin client instead; I agreed. See DECISIONS.md §2.
4.  "This project should be the best, it should work perfectly and no
   hardcoded things."  Led to moving every piece of game text (title, setting,
   the shopkeeper's lines, verbs that imply items) out of the code into
   world.yaml, with a test that plays a renamed world with no code changes.
   That test found a parsing bug ("buy the key from the shopkeeper").

## Where the AI was wrong, and how it was caught

1.  A commit that couldn't pass its own tests.  The shared test setup
   (`tests/conftest.py`), which imports the rule engine, went into the
   world-loader commit, one commit before the engine existed. Caught by
   checking `git show --stat` on each commit; the two commits were rebuilt so
   each is self-contained.
2.  A hint that gave hope where there was none.  The first hint search went
   all the way to the win and took ~8 s. The faster rewrite searched only to
   the next milestone, and told a player with 1 health in the greenhouse to
   "head east" when the game could no longer be won. Caught by a test written
   for exactly that case. Fixed by chaining one short search per milestone
   up to the win (worst case ~0.1 s).
3.  "Take the oil lamp and the rope" only took the lamp.  The rule parser
   dropped objects that followed "and". Found by play-testing through the API
   in mock mode.
4.  "Pick up the herb and eat it" asked what "it" meant.  The resolver
   looked up "it" before the take had run. Found while hand-writing the eval
   sessions.
5.  The debug panel was always open and covered the page.  A CSS rule
   (`.debug { display: grid }`) overrode the `hidden` attribute. Caught by a
   headless-browser test whose click on the toggle failed.
6.  The eval numbers were too good to be true.  After the parser was tuned
   on the sample sessions it scored 1.00 there. Rather than report that, we
   wrote 20 held-out turns and didn't tune on them: 0.60. Both numbers are in
   the README.
7.  "Thinking off" wasn't off.  The first version relied on Qwen3's
   `/no_think` switch, tested only against a fake model server. On my laptop
   the real `qwen3:4b` ignored it and thought for ~400 tokens before every
   answer, so the first real turn timed out after 120 s. A diagnostic script
   (`scripts/check_model.py`) tried each known switch: only
   `reasoning_effort: "none"` worked, and even then the model reasoned in plain
   text, so narration is now schema-constrained too. See DECISIONS.md §7.
8.  A schema that made every trade lose its item.  The first real eval
   scored 0.84 and lost the walkthrough: 14 failures were trades with no item.
   The AI had listed `item` before `npc` in the JSON schema, while its own
   prompt example wrote `npc` first; constrained decoding enforces the schema's
   order, so the model could never add the item. Found by grouping the eval
   failures by cause. After the fix and recall checks: 1.00 on the sample and
   held-out sessions, and the walkthrough won.
9.  The first real turn failed in the UI.  Playing with the real model on
   my laptop, "look around" came back with the error message after 120 s. I
   sent the server log, which started the thinking investigation in item 7.
   Running the AI's diagnostic script on my machine and on Colab is how we
   found which switch worked.
10. Narration that lied, which no metric caught. All eval metrics passed
    (1.00), so we read every model narration in `logs/turns.jsonl`. Many
    described things that didn't happen, often copying the prompt's own style
    example, "You lift the lamp..."; 58 of the 156 would now be replaced by
    engine text. Failed actions now use the engine's
    text, the truth check covers item aliases, and the example is gone.

## Hours spent

About 7.5–8 hours in total: roughly 1 planning and reading the brief, 2-2.5 on the
engine, tests and model pipeline, 2.5 on testing with the real model (laptop
diagnostics, two Colab eval runs, fixing what they found), 1 on the UI and
docs, and 1 on publishing and the demo video.
