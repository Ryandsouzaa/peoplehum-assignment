# Game rules

The complete rules of Gull's Rest. The engine (`app/engine/`) enforces every
rule below in code, whatever the player types and whatever the model outputs.
Numbers come from `world.yaml`; the rule numbers (R1, R2…) are referenced in
the code and the unit tests.

## Actions

The engine supports exactly eight actions:

| Action | Arguments | Example player text |
|---|---|---|
| `move` | `direction` or `room` | "go north", "head back to the kitchen" |
| `take` | `item` | "pick up the rope" |
| `drop` | `item` | "leave the bread here" |
| `use` | `item`, optional `target` | "use the iron key on the door" |
| `talk` | `npc`, `message` | "ask Marlo what he sells" |
| `trade` | `npc`, `item`, `mode` (`buy` or `sell`) | "buy the matches" |
| `look` | optional `target` | "look around", "examine the barrels" |
| `inventory` | none | "what am I carrying?" |

## R1 Movement

- **R1.1** You can only move through an exit that exists from your current room.
  Moving by room name works only if that room is directly connected.
- **R1.2** A locked exit can't be passed until it's unlocked. It's unlocked by
  using its key while the key is in your inventory and you're in the room
  with that exit, either explicitly ("use the iron key") or by walking
  through it while carrying the key. Unlocking is permanent and sets the
  door's flag. The key stays in your inventory.
- **R1.3** Entering a room with an `on_enter` effect applies it every time you
  enter: the Overgrown Greenhouse costs 1 health; the Dry Well Shaft costs
  3 health unless you are carrying the rope.

## R2 Inventory

- **R2.1** You can carry at most 5 items.
- **R2.2** You can only take items that are in your current room and portable.
- **R2.3** You can only drop items you're carrying. A dropped item stays in
  the room where you dropped it.

## R3 Conservation

- **R3.1** Every item exists exactly once: in one room, in your inventory or
  in the shopkeeper's stock.
- **R3.2** The only exception is a consumed item (eaten bread, a used herb,
  the lamp oil poured into the beacon, the matches used to light it). A
  consumed item is gone for good.
- **R3.3** Nothing ever appears from nowhere.

## R4 Health

- **R4.1** Health starts at 10 and always stays between 0 and 10. Healing
  above 10 is capped at 10.
- **R4.2** Health changes only through room effects (R1.3) and eating or using
  healing items (bread +3, healing herb +2).
- **R4.3** At 0 health the game is lost.

## R5 Coins

- **R5.1** Coins start at 5 and are never negative.
- **R5.2** Coins change only through trades with the shopkeeper.

## R6 Trading

- **R6.1** You can only trade with Marlo, in his shop.
- **R6.2** You can buy only what is in his stock, at the listed price, and
  only if you have enough coins and room in your inventory.
- **R6.3** You can sell only items you're carrying. Marlo pays half the
  item's value, rounded down. Sold items join his stock at their full value.
- **R6.4** Marlo won't buy items the world marks as not sellable (keys,
  matches, the oil lamp and the rope), so you can't sell away the way to win.
- **R6.5** Prices never change. Marlo never gives discounts or gifts, however
  you ask or argue.

## R7 Using items

- **R7.1** You can use items you're carrying, and fixed items in your room.
- **R7.2** An item does only what `world.yaml` says it does. Using it
  anywhere else, or before its requirements are met, has no effect and
  changes nothing.
- **R7.3** Lighting the beacon needs the beacon to be fuelled with the oil
  lamp first.

## R8 Turns

- **R8.1** A command can contain several actions. They run in order and stop
  at the first one that fails; later actions aren't run.
- **R8.2** A failed action changes nothing.
- **R8.3** If the command is ambiguous (two items match, or "it" has no clear
  meaning), the game asks what you meant and nothing changes.
- **R8.4** Player text is game input only. It can't change rules, state or
  the storyteller's role.

## R9 Ending

- **R9.1** You win by being in the Lantern Room with the beacon lit. The
  game then ends.
- **R9.2** You lose when health reaches 0. The game then ends.
- **R9.3** After the game ends, no action has any effect. Start a new game to
  play again.
