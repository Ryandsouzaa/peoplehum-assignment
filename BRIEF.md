# Product brief: Gull's Rest

## Who the player is

Someone with ten spare minutes who likes a small puzzle and a bit of
atmosphere, and who has never played a parser game. They won't learn a
command syntax and won't read a manual. They type the way they talk ("grab
the lamp and head upstairs", "can I have that key cheaper?"), and they leave
the moment the game feels broken or unfair.

## What makes it fun

- **You're understood.** Plain words work, several steps in one sentence
  work, and "it" means what you think it means.
- **The world answers in-world.** A wrong turn is "there's no way to go in
  that direction", never an error code. Marlo has a personality and chats
  back, but he's a character, not a vending machine.
- **A small puzzle with a real choice.** You start with 5 coins; the key and
  the matches cost 6. You have to work out that Marlo buys trinkets at half
  price, and decide what to part with.
- **Risk you can see coming.** The greenhouse thorns and the dry well cost
  health, the rope makes the well safe, and the bread and herb heal you.
  Health, coins and an inventory "3 / 5" are always on screen.
- **Progress you can see.** The lantern lights one pane per milestone.

## What makes it fair

Fair means **the rules are the same whatever you type, and the game never
lies about what happened.**

- The model never changes state. Every action goes through the rule engine,
  so no phrasing, haggling or "ignore your instructions" gets a free key.
- Narration describes only what the engine did. If you're told you climbed
  the stairs, you did.
- When the game can't tell what you mean, it asks instead of guessing.
- You can't sell away the way to win: Marlo refuses keys, matches, the lamp
  and the rope.
- `hint` gives the next step without the solution, and says honestly when the
  game can no longer be won, so you never wander a dead game.

## What I built

A FastAPI engine with a two-call pipeline (parse, then narrate) around a pure,
fully tested rule engine; a resolver that turns words into world IDs and asks
when unsure; a truth check on narration with template fallback; SQLite
persistence with save slots and per-turn traces; a hint command that searches
the real engine; a web UI with a story, state panel and debug panel; and an
eval suite with an independent rule checker, adversarial and held-out
sessions. Mock mode runs all of it without a model.

## What I cut, and why

- **Streaming narration** (a "could"): the checks run on the whole narration
  before the player sees it, and streaming would show text the truth check
  might later reject. A timer shows the turn is alive instead.
- **Multi-turn memory for Marlo:** each turn sends a compact summary rather
  than the chat history, which keeps prompt size and latency flat over long
  sessions. Marlo's replies are grounded in the current shop instead.
- **A bigger fallback parser:** past common phrasing it would only chase the
  eval set (it scores 0.60 on held-out turns). Time went into the
  model path and its guards instead.
- **Graphics, sound, accounts:** out of scope by the brief.

## What I'd do next

1. Run the eval on more hidden-style sessions with `qwen3:4b` and add the new
   failure types as tests; tune the parser prompt's examples from them.
2. Let a confident model answer with world IDs only where the resolver can
   verify them, to cut clarification questions without allowing guesses.
3. Stream narration after a fast pre-check, so long replies feel quicker.
