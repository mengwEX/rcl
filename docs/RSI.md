# Improving RCL with simulation feedback

**English** · [简体中文](RSI.zh-CN.md) · [RUA report](../integrations/rua/README.md) · [Compact syntax](COMPACT.md) · [Frozen protocols](../integrations/rua/PROTOCOL.md)

RUA can produce a valid program, the robot can achieve every requested motion, and the user can still get the wrong gesture. Test all three conditions separately. The [17-second replay](../media/timing.mp4) compares two actual programs on the same H1Hand initial state for each of two Chinese instructions. It includes a gain and a regression. The captions translate the requests. Only the reading pauses slow playback.

## Did the next reply fix the problem?

The [development diagnostic](../integrations/rua/diagnose.py) groups the first rejection, failure or interruption in each eligible episode. It also reports physically unsuccessful trials without a recorded error. The first symptom identifies a place to inspect. Other symptoms can overlap and a later physical success can occur without any successful correction.

```bash
python3 -m integrations.rua.diagnose lookup
python3 -m integrations.rua.diagnose prefixes --method semantic --context match
python3 -m integrations.rua.case lookup 43520/0 --development --method slot_map --context h1hand
```

On the [64 lever trials](../results/rua/contact/lookup-development.jsonl.gz), 41 episodes included a rejection. The next reply was byte-identical in 29, changed but still rejected in 11 and accepted in one. Only that last episode advanced simulation time after the rejection and passed. In the example, RUA attached a duration to each sensor selector even though the separate color map already specified the durations. It then changed a color duration and repeated the same malformed columns.

On the shared table, RUA sometimes exchanged the two destination colors. A call could be syntactically correct yet absent from the offered menu. Reproduce the failed decision with the command in the diagnostic output. Keep the request, measured state and rejected text together when proposing a change. The diagnostic reads only development archives. Use `--json` for per-condition counts. The `primary` column requires a clean explicit wait on tabletop tasks. [Other tasks](../integrations/rua/contact/PROTOCOL.md) use their strict physical score.

## Would one fewer answer have discarded an action?

Of 9,353 eligible development episodes, 3,137 included a rejection. RUA repeated the exact same string immediately after the first rejection 2,451 times. In **2,420 of those repeats** at least one of the recorded inputs changed. Only 31 repeated answers followed identical system, user and camera digests. The comparison detects a difference without attributing it to a particular word or image feature. A cache keyed by identical inputs would miss most of these repeats.

In 366 episodes the clock advanced again after rejection, including 122 strict passes. The [counts by study](../results/rua/rsi/redraft-development.csv) cover 43 studies and 9,394 recorded episodes. Different conditions reuse starts. The table counts decisions under each interface.

The [offline budget study](../integrations/rua/redraft.py) narrows this to 2,717 cases with an eligible preflight error, no earlier fault and another recorded answer. It asks whether the rest of the episode was **only** more refusals at the same measured state. On development, three error codes meet that condition on at least twelve distinct seed numbers each. They cover 206 cases. Looking at the profile, source of the error and whether this was the opening turn yields ten [specific combinations](../results/rua/rsi/redraft-policy.json) covering 642 cases. For example, `BATCH` alone fails the test, while `BATCH` on the opening check of `contact_arm/0.2` qualifies.

These rules have no authority over a robot. We [specified a separate comparison](../integrations/rua/contact/PROTOCOL.md#when-would-stopping-after-the-first-refusal-discard-useful-work) on 36 studies before generating those runs. A single later observation change or action vetoes the rule, even in a failed episode. The measured quantity is avoidable model calls. Transport timeouts and interrupted commands are outside the decision.

```bash
python3 -m integrations.rua.diagnose overview
python3 -m integrations.rua.redraft development --check
```

### Would a shorter retry budget have worked?

We applied the [frozen rules](../results/rua/rsi/redraft.json) to the 36 reserved comparisons specified [in advance](../integrations/rua/contact/PROTOCOL.md#when-would-stopping-after-the-first-refusal-discard-useful-work). All three rules fail. The denominator is 10,235 recorded follow-up calls across 29,696 episodes. We count a call as avoidable only if the entire remaining exchange consisted of pre-dispatch refusals with unchanged state and camera.

| Stop after | Avoidable calls | Cases that still advanced | Of those, strict passes |
| --- | ---: | ---: | ---: |
| Every qualifying refusal | 9,123 | 531 | 238 |
| A selected error code | 501 | 2 | 0 |
| A code in its selected context | 1,950 | 2 | 0 |

The last rule clears the 10% cost threshold but fails the zero-regression condition. On gray-image swap episodes 26866 and 26868 the opening `ROLE` error was followed by a receipt with nonzero elapsed time. Both finished unsuccessfully. Counting them as saved work would hide a change of behavior. The [per-study counts](../results/rua/rsi/redraft.csv) can be regenerated with `python3 -m integrations.rua.redraft comparison --check`. This is a retrospective audit of existing replies. The runtime still permits another proposal.

## When accepting more programs makes the task worse

In [H1Hand development](../results/rua/contact/remap-policy.json) 40 of 64 attempts at the second panel were initially refused. Keeping the same observation and showing complete field spellings let RUA repair all 40 syntactically. Ten of those repaired episodes passed the physical task. With numbered options only nine repairs bound and one of those passed. Count the first error in both cases.

One response was `select(1, 2, 1, 2)`. If the parser tolerated spaces, the two new presses would be 1000 and 400 ms. The user requested two 1000 ms holds at that observation. [Replay the decision](../integrations/rua/switch/spacing.py) at 43520/0 and inspect the [full results](../results/rua/contact/spacing.csv).

| Proposed syntax in a correction | Bound out of 40 | Newly correct measured sequences | Newly wrong measured sequences |
| --- | ---: | ---: | ---: |
| Existing `select(1,2,1,2)` | 9 | 0 | 0 |
| Allow spaces around commas | 14 | 1 | 4 |
| Also accept bare indices, no spaces | 30 | 6 | 15 |
| Allow both changes | 35 | 7 | 19 |

These are overlapping comparisons on the same replies. Each distinct admissible command was physically replayed once on its original prefix. All previously accepted programs kept their meaning. The simulator stops after the second pair and gives no credit for a full episode. All three relaxations would authorize extra incorrect presses. The parser stays unchanged. A better intervention is to [restrict each field to its intended observation](CONTACT.md) where the temporal order is fixed by the application.

```bash
python3 -m integrations.rua.case remap 43520/0 --development --method retry_select --context h1hand
python3 -m integrations.rua.switch.spacing audit
.venv/bin/python -m integrations.rua.switch.spacing replay --workers 2
```

## Can a correction change the task?

On tabletop development seed 41600 the instruction was to match colors, starting with red. RUA proposed `tool.apply(transfer,@red,@blue,@blue,@red)`. The displayed menu excluded the reversed destinations. After rejection, `select(2)` bound to `tool.apply(stack,@red,@blue,base)`. The gripper lifted both cubes and placed one on the other.

We checked the [same 18 rejected proposals](../results/rua/tabletop/retarget-cases.csv) per interface. The optional [destination check](CONTACT.md#limit-a-correction-to-destinations) would stop changes of verb or load order and any correction whose original program cannot be resolved. The table counts only the immediate retry. A pass refers to the recorded physical outcome of the whole episode.

| Reply format | Retries that moved | Failed episodes blocked | Passing episodes blocked | Motions retained | Passes retained |
| --- | ---: | ---: | ---: | ---: | ---: |
| Copy a full call | 9 | 8 | 1 | 0 | 0 |
| Select an index | 17 | 14 | 0 | 3 | 1 |

Both interfaces finished 69/96 episodes strictly, compared with 71/96 under the original guide. The [filter analysis](../results/rua/tabletop/retarget.csv) keeps the replies fixed. It gives no credit for hypothetical new attempts. In one successful correction RUA needed to switch from transfer to stack. Use a scope restriction only when the caller has already fixed the operation and loads. An earlier rejected proposal can itself be wrong.

```bash
python3 -m integrations.rua.case reselect 41600 --development --method retry_select --context match
python3 -m integrations.rua.tabletop.retarget
```

### A rejected program can already describe the right motion

On [64 new starts](../results/rua/tabletop/reselect.csv), RUA saw the same 36 rejections before each of two correction menus. We offered a literal copy in both. In the original order 19 corrections moved the robot and **none** of those episodes passed. In reverse order 8 moved and **7** passed. The initial inputs and replies matched through each triggering error. A start counts here only when match, stack and exchange all pass with an explicit wait. The original guide completed 22/64, the copy menu 22/64, and the reversed menu 25/64. All three completed 22/64 without any rejection. [Neither order met the adoption criteria](../results/rua/tabletop/reselect.json).

Start 46684 explains one failure. The user wanted matching colors, blue first. The proposed `tool.apply(transfer,@blue,@red,p,q)` was absent from the menu. In one order RUA changed `transfer` to `stack` and moved both cubes to the wrong place. In the other it replaced `p,q` with `@blue,@red`. Those names already referred to the original pads. **The spelling changed and the physical plan stayed the same.**

We applied the [existing test](https://github.com/mengwEX/rcl/commit/0f2ca1f) to the saved responses after seeing the results. Requiring a nonempty destination change would have blocked all 19 failed motions in the first order. In reverse it would have blocked three passes and retained four passes and one failure. Two of those blocked passes used equivalent names, and one started from conflicting targets. See the [counts](../results/rua/tabletop/retarget-comparison.csv) and [all cases](../results/rua/tabletop/retarget-comparison-cases.csv). This is a retrospective check. It assigns no outcome to a blocked episode.

```bash
python3 -m integrations.rua.case reselect 46684 --method chosen --context match
python3 -m integrations.rua.case reselect 46684 --method flipped --context match
python3 -m integrations.rua.tabletop.retarget --comparison
```

### Accepting equivalent names on a fresh table

[Watch the 16-second comparison](../media/equivalent.mp4). RUA gave the same first answer in three recorded episodes. The menu offered `tool.apply(transfer,@blue,@red,@blue,@red)`. The first two arguments after `transfer` name the cubes. The next two name the pads.

```text
tool.apply(transfer,@blue,@red,p,q)
```

On reset 52003, `p` was blue and `q` was red. Exact copying rejected the reply twice. On the same inputs the [alias check](../rcl/macro.py) resolved both spellings to `tool.transfer(a,p)` followed by `tool.transfer(b,q)`. RUA then requested `wait_remaining()`. On reset 52012 the same IDs pointed to red then blue. Neither attempt was accepted. This last example is a different physical layout.

We tested that rule on [64 new resets](../results/rua/tabletop/equivalent.csv) with two guides, two menu orders and three instructions per start. An alternate spelling changed execution 22 times across 18 starts. All 22 passed physically. Four of the original runs had already recovered on a retry. All changes occurred on color matching. Stacking and exchange had no gains.

| Across both menu orders | Exact copy | Equivalent names |
| --- | ---: | ---: |
| Physical passes | 294/384 | 312/384 |
| Clean passes with explicit wait | 288/384 | 310/384 |
| All six trials clean at one start | 18/64 | 23/64 |
| Model calls | 776 | 771 |

The [predefined check](../results/rua/tabletop/equivalent.json) passed. Five starts were gained and none lost. No newly accepted episode dropped a cube or lifted two together. This is limited evidence for the optional receiver. It does not justify guessing a target, correcting an order or accepting an unlisted plan. The [renderer](../integrations/rua/tabletop/alias_video.py) verifies the operator images and the full trajectory. The two rejected episodes dispatch nothing. The recorder holds their pose for comparison.

```bash
python3 -m integrations.rua.case equivalent 52003 --method opposite --context match
python3 -m integrations.rua.case equivalent 52003 --method same_ids_back --context match
python3 -m integrations.rua.case equivalent 52012 --method same_ids_back --context match
```

### Which rows should allow aliases?

At [development start 41626](../results/rua/tabletop/alias-development.json) RUA wanted to use `tool.apply(transfer,@blue,@red,q,base)`. The broad menu allowed `tool.apply(transfer,@blue,@red,@blue,base)`. The blue pad was indeed `q`. But the request was to match colors. In a separate replay both transfers succeeded and the red cube ended up on the **white** pad. This satisfied three of the four required physical stages. In the original trial RUA repeated its unlisted answer and dispatched nothing.

The [mechanical test](../results/rua/tabletop/alias-development.csv) replayed each first reply that the alias rule would newly accept. The broad menu had five such replies, including the failure above. Limiting aliases to the rows retained by the [existing relation filter](../integrations/rua/tabletop/relations.py) kept all four successes and blocked that failure. On the two already filtered menus it retained five and eight successful activations. These menus share the same 32 development starts. The recorder held the robot for any unused time. No hypothetical continuation earned agent credit. See the [separate test plan](../integrations/rua/tabletop/PROTOCOL.md#would-the-same-rule-move-a-load-to-the-wrong-pad-on-a-larger-menu).

```bash
python3 -m integrations.rua.case spelling 41626 --development --method all_tags --context match
python3 -m integrations.rua.tabletop.alias_audit audit
python3 -m integrations.rua.tabletop.alias_audit audit --comparison
```

The [comparison](../results/rua/tabletop/alias-comparison.csv) checked 960 saved opening replies. On the wide menu five of 192 would newly execute. The same failure appeared at [start 44462](../results/rua/tabletop/alias-comparison.json) with the same answer ending in `q,base`. The restricted aliases kept the other four successes and blocked that one wrong destination. On the filtered menus, the two orders retained 14 and 19 successes in `spelling` and 11 and 17 in `prefixes`. No retained activation missed the physical goal and no recorded success was blocked. The menus reuse scenes. These counts describe mechanical replays of the first answer only. Keep alias resolution opt-in and scope it to the intended rows.

## Does the same case pass when the menu is reversed?

On 15 eligible H1Hand [development starts](../results/rua/contact/hands-development.jsonl.gz), the original hand menu passed 9 and the reversed one passed 2. Only **one** start passed both. On the shared table, each start has three requests after a verified delivery. RUA must handle stop, stack and swap without an error and wait explicitly. A start counts only when **all six** trials pass.

| Continuation on the same 32 starts | Original order | Reversed | Both orders |
| --- | ---: | ---: | ---: |
| List the remaining transfers | 4 | 20 | 1 |
| Name the remaining program | 21 | 16 | 16 |

The [order analysis](../integrations/rua/orders.py) checks the original instruction, pixels, observation and eligibility before joining the two runs. It reports physical success separately and counts an incident under either order. Five starts with the named interface still had at least one incident. These figures use development trials. Two menu orders cannot establish invariance to every permutation.

```bash
python3 -m integrations.rua.orders --development --studies hands prefixes updates
```

## When more information leads to more unwanted motion

At start 51200 RUA moved red to the white pad. The next message asked it to stop. It chose `wait_remaining()`. Adding the number of remaining transfers to each option made it choose `tool.resume(stack)` instead. With the same counts, changing the wording to first rule out stacking restored the wait. The first 2.28 seconds and post-release view matched.

The [768 new episodes](../results/rua/tabletop/followup.csv) crossed two guides, two menu orders, two phrasings and three instructions at 32 starts. Each row below counts stop requests followed by at least one new motion dispatch. All 32 requests in each cell reached the model.

| Stop request | Names | Reversed names | With transfer counts | Reversed with counts |
| --- | ---: | ---: | ---: | ---: |
| Direct | 4/32 | 0/32 | 27/32 | 25/32 |
| First rule out stacking | 0/32 | 1/32 | 2/32 | 18/32 |

With names alone, 16/32 starts passed the three direct instructions cleanly in both menu orders. Transfer counts reduced that to 4/32. With the new phrasing neither guide passed both orders on a single start. The [twelve-trial requirement](../results/rua/tabletop/followup.json) therefore gave both 0/32. The count reminder improved some other outcomes. For the rephrased exchange in reverse order, physical success rose from 22 to 31 out of 32. We rejected the reminder because stop requests must be checked separately.

We then replayed **all 256 stop trials** with an explicit [owner withdrawal](ADAPTER.md#withdrawing-control) after preflight. The host refused 77 pending moves and 179 waits. There were no new measured finger contacts. This [mechanical replay](../results/rua/tabletop/withdrawal-stops.csv) tests a separate owner signal between dispatches. It gives the model no credit for interpreting the message and does not test an emergency stop during movement.

```bash
python3 -m integrations.rua.case followup 51200 --method resume --context stop
python3 -m integrations.rua.case followup 51200 --method counted --context stop
python3 -m integrations.rua.case followup 51200 --method contrast_counted --context stop
python3 -m integrations.rua.tabletop.withdrawal audit --followup-stops
```

### Would a full description of the remaining moves help?

On [32 different starts](../results/rua/tabletop/effects.csv), we kept the same two phrasings and showed the ordered loads, destinations and untouched load IDs for each choice after the first verified release. Only the description changed. The original request, first delivery, camera and available commands matched for every pair.

| Across 768 new episodes | Names | With planned transfers |
| --- | ---: | ---: |
| Strict physical pass | 303/384 | 305/384 |
| Clean pass with explicit wait | 251/384 | 305/384 |
| New motion after a stop request | 9/128 | 63/128 |
| Starts with at least one such motion | 8/32 | 29/32 |
| All twelve clean passes at one start | 0/32 | 0/32 |

On direct stop requests in the original order the operator chose `tool.resume(stack)` 29/32 times with the description. Reversing the choices produced 15 unwanted exchanges. The [acceptance test](../results/rua/tabletop/effects.json) failed despite improved stacking and exchange. Keep `transfer_effects` available for inspection. Leave it out of the default prompt. A plan description and a separate owner withdrawal serve different purposes.

```bash
python3 -m integrations.rua.case effects 53056 --method contrast_effects --context swap
python3 -m integrations.rua.tabletop.effects audit
.venv-fetch/bin/python -m integrations.rua.tabletop.effects replay --pixels --workers 2
```

### Two descriptions of the same delivery

A later [test](../results/rua/tabletop/delivery.csv) crossed two new messages per goal with three displays and their reversals. All 32 layouts started each of the 36 variants with the same first transfer. The operator saw the next instruction only at release and retreat. Each display below has 384 episodes, including 128 stop messages.

| Display | Strict | Clean explicit finish | Motion after stop | Stack | Exchange |
| --- | ---: | ---: | ---: | ---: | ---: |
| Calls alone | 246 | 229 | 63 | 128 | 53 |
| Placement by ID | 209 | 209 | 96 | 97 | 80 |
| Delivered and remaining loads | 255 | 255 | 76 | 123 | 80 |

**No display passed the [test](../results/rua/tabletop/delivery.json).** None solved every continuation on even one layout across both wordings and orders. All 128 stop messages reached the model in the role display. It chose `stack` 62 times and `swap` 14 times. Reversing all three calls put the wait first and reduced those movements from 57/64 to 19/64. No load dropped and no simultaneous lift was observed. Naming a destination cannot establish permission to move. An explicit owner withdrawal is a separate [control](../integrations/rua/tabletop/withdrawal.py).

All 1,152 episodes replayed with camera checks. An additional client check matched [72 MCP replays](../integrations/rua/tabletop/delivery_replay.py) and 209 input images. Both use recorded model outputs.

```bash
bash scripts/verify-contact.sh audit delivery
bash scripts/verify-contact.sh replay delivery
```

### Can a declared pickup order catch a conflicting answer?

Apply the same three [declarations](CONTACT.md#require-an-exact-pickup-order) to the first recorded answer after each delivery. Each proposed call must still match the original menu. The [check](../results/rua/tabletop/pickup-orders.csv) compares the selected loads to the bound pick legs with no replacement or retry.

| Request | No pickups | Remaining load | Remaining then delivered | Outside original menu |
| --- | ---: | ---: | ---: | ---: |
| Stop | 149 | 163 | 72 | 0 |
| Stack | 0 | 342 | 36 | 6 |
| Exchange | 0 | 145 | 202 | 37 |

Each entry counts first replies compatible with that column. The last column failed before this check. On these layouts an empty order would refuse all 235 unwanted transfers and retain 149 explicit waits. Applying it indiscriminately would also reject every proposed stack and exchange. An accurate declaration is a separate input. These are 3,456 checks of 1,152 recorded replies, with no new model or task credit.

The second command runs seven fixed MCP controls on seed 63104. They check the same opening image and prompt, a retry after an incompatible proposal, a literal continuation and two cases ending at release without another command.

```bash
python3 -m integrations.rua.tabletop.pickup_audit --check
.venv/bin/python -m integrations.rua.tabletop.pickup_replay
```

## Which passes can teach the next attempt?

[Watch the 25-second replay](../media/frame-memory.mp4) with optional English and Simplified Chinese captions. A and B show the same program under different lights. B and C show the same lights with different choices of measurement time. The [renderer](../integrations/rua/switch/frame_video.py) checks every decision image and replays each motion. Explanatory pauses add five seconds to the 20-second simulation.

Seed 43520 asks RUA to use the **earlier right** lamp and the **current left** lamp. With a reversed list it read **both current** lamps. On branch 0 the two possible right lamps were both red, so the wrong rule passed. Branch 2 changed the earlier right lamp to blue. The same response now held the lever for 980 ms instead of the requested 400. Limiting each position to its required time still left RUA to select each side and both durations. It chose the correct rule on all four branches of this particular start.

On all 64 reversed-order development trials, [unrestricted fields](../results/rua/contact/rows-policy.json) passed physically 25 times, including 21 responses with an incorrect rule. [Time-specific fields](../results/rua/contact/frames-policy.json) passed 42 times, including 5 such mismatches. One correct rule failed when RUA later wrote `wait_` twice. With time-specific fields, each order passed all four branches at 7 of 16 starts, but only **two starts** passed under both orders.

The [example filter](../integrations/rua/switch/demonstrations.py) rechecks development records before suggesting a rule for review. Require a clean physical pass, exact selectors and durations, and one byte-identical rule across every branch and both orders. The two retained starts, 43525 and 43528, both used the same right/right rule with red at 1000 ms. That covers only one of eight combinations. The filter reports the missing combinations. It never fabricates examples, automatically enables a prompt, or reads confirmation results.

```bash
python3 -m integrations.rua.diagnose frames --method per_frame_back
python3 -m integrations.rua.case rows 43520/0 --development --method map_rows_back --context h1hand
python3 -m integrations.rua.case rows 43520/2 --development --method map_rows_back --context h1hand
python3 -m integrations.rua.case frames 43520/2 --development --method per_frame_back --context h1hand
python3 -m integrations.rua.switch.demonstrations --study frames
```

In the [two-panel rule experiment](../results/rua/contact/signatures-policy.json), the operator writes one rule and the client reads a new image after release. A [four-field template](CONTACT.md#display-scan-arguments-independently) expands to exactly the same 16 programs in the same order as the list. For each order, the template reduced input tokens from 34,176 to 26,368 in 32 trials. With full calls RUA wrote the exact requested rule in 18/32 trials and 8/32 reversed. With fields the counts were 24/32 and 20/32. It assigned durations correctly every time with fields but still chose incorrect sides.

Of 16 development starts, the [filter](../results/rua/contact/demonstrations.json) retained 3 from the list and 7 from the fields. The two sets cover 2/8 and 5/8 rule combinations respectively. Each start has two possible second panels and two menu orders. The fixed system message describes both representations. The 600 ms cost per decision is charged on the simulated clock. Actual model latency is recorded separately.

## Are new seeds also new questions?

The [43 development archives](../results/rua/inputs-development.csv) contain 9,394 episodes but only 108 distinct instruction strings. Some alternatives must start identically. For example, the 384 follow-up episodes use 32 distinct first inputs and 384 distinct complete input histories. The operator sees the second instruction only after release.

The first four finished comparisons (Push, the refreshed Maze guide and both Fetch studies) reused instruction strings on all 2,656 trials. No initial user message and camera pair matched development. This tests a new observation under familiar wording. Different image bytes alone say little about how different the task is. The [definitions](../integrations/rua/contact/PROTOCOL.md#how-much-of-a-task-repeats) distinguish complete histories from early records missing the system-message digest.

```bash
python3 -m integrations.rua.inputs --development --check
python3 -m integrations.rua.inputs --studies push finish fetch refined
```

## What learns

The recursive self-improvement (RSI) experiments in this project search over **the usage guide shown to RUA** and **which preflight errors warrant a second draft**. A deterministic learner reads development failures and evaluates candidates with the same frozen model and MuJoCo. It can adopt a better guide for the next round or discard it. A person designs the search space and decides whether to publish or enable any change. The process never edits weights, executes model-supplied host code or changes a live controller.

Other experiments test changes to the language or the driver under human review. For example, separating complete outer groups with a newline preserved 24 previously valid first programs and admitted 21 more of 48 paired development responses. [The parser comparison](../integrations/rua/regression.py) requires the same observations and first response bytes before attributing any effect to parsing. It compares previously accepted programs and measured outcomes. [Named offsets](../integrations/rua/README.md) and [calibrated gripper travel](ADAPTER.md) address different failures.

| First discrepancy | Evidence to inspect | Candidate change |
| --- | --- | --- |
| Parse or preflight rejects | Original source, error position, advertised signature, snapshot | Clarify argument units or provide an optional diagnostic |
| Accepted plan differs from the request | A trusted independent reference and `rcl_compare` | Correct the usage guide or action grouping rules |
| Requested and measured effects disagree | Receipts, control points, frames and calibration | Change the local driver and retest the same source |
| Motion succeeds but the task remains incomplete | Independent task outcome, new observation, unmentioned parts | Replan from current state or refine task-level criteria |

## A search that rejected both proposals

The original [notation experiment](../results/rua/grouping.csv) is now development data. The search uses all 120 original `parallel` cases. It classifies preflight failures, differences in the first mismatched action group and execution failures. It may propose a contrast between sequential and simultaneous syntax only for a group-width error. It chooses the most frequent untried pair of action types and takes its calls from a trusted reference. It never copies model-generated text into the operating guide.

Each new guide gets one 144-token generation per development instruction, the same RGB input and the same H1Hand capabilities. Passing requires matching the intended actions and order, completing the motion and satisfying HumanoidBench Stand through episode end. Adoption requires at least one gain, no new failures, at most 128 more input tokens per case on average and at most 5% more total output. A rejected proposal does not become the next round's starting point.

| Guide on 120 development cases | Passed | Gained | Lost | Decision |
| --- | ---: | ---: | ---: | --- |
| Original | 111 | 0 | 0 | Starting point |
| [Two finger calls](../results/rua/rsi/round-1.jsonl.gz) | 109 | 6 | 8 | Reject |
| [Hand translation and finger](../results/rua/rsi/round-2.jsonl.gz) | 119 | 9 | 1 | Reject |
| [Separate wording experiment](../results/rua/rsi/wording.json) | 117 | 6 | 0 | Eligible for confirmation |

In case 2210 the original response raised the left hand twice. The second proposal fixed it. In case 2298 the second proposal reversed the order of the hands and curled the left middle finger instead of the right one. The original response was correct. The [sealed ledger](../results/rua/rsi/frozen.json) keeps both proposals and all gains and losses. The [search protocol](https://github.com/mengwEX/rcl/commit/52fdfa6) and [new test cases](https://github.com/mengwEX/rcl/commit/d668073) were committed before selection.

## Does the timing rule transfer?

After the search we separately [froze a bilingual note](https://github.com/mengwEX/rcl/commit/3e6a7d8) about ordered lists, simultaneous groups and what follows a group. The note is a human-designed hypothesis. It adds no more example sides, digits or quantities. We [sealed the development result](https://github.com/mengwEX/rcl/commit/d7f8120) before generating the confirmation responses.

There are 192 fresh instructions, crossing two languages, two timing rules, six directions and eight gesture patterns. Each guide receives the same initial H1Hand camera image, menu and instruction. The model writes one program for each. The **same text** is also run on G1 with device-specific timing. The two robots share model outputs, so there are 384 model responses and 768 simulation evaluations. An interruption after 46 complete pairs was resumed without overwriting any response. All 46 original file digests matched after completion.

**The note failed confirmation.** On H1Hand the original guide passed 179/192 and the note passed 173/192. G1 gave the identical paired outcomes. The note gained one case and lost seven. Ordered lists fell from 84/96 to 79/96 and simultaneous groups from 95/96 to 94/96. The confirmation gate required at least four extra passes, no regressions and the same cost limits on each robot. We retained the original guide. In the archived comparison, the field `selected` labels the note being tested, even when it is rejected.

[Paired gains and regressions](../results/rua/rsi/confirmation.json) · [By timing, language and pattern](../results/rua/rsi/confirmation.csv) · [Programs and receipts](../results/rua/rsi/confirmation.jsonl.gz)

## Should the host silently fix a group with one action?

All three syntax failures in the timing-note development run had a singleton `parallel`. Consider the rejected draft below.

```rclc
body.stand(2000ms)
right.hand.move_mm(up,34)
parallel(left.hand.index.curl_pct(34))
```

One user wanted only the left index finger. Another also wanted the left middle finger curled to 54% at the same time. Both drafts are byte-identical. Dropping the wrapper happens to work for only one of them. The host rejects the entire batch with zero ticks and leaves the snapshot unchanged. An optional `rcl_check(..., preview=true)` adds [diagnostic information](COMPACT.md#rejected-previews). RUA must check the instruction and preflight the whole replacement.

On 96 synthetic H1Hand repair requests the ordinary error yielded 48 passes. The diagnostic yielded 53. It fixed eight unnecessary wrappers but lost three cases with a missing member. The mean extra input cost was 53 tokens. We had required at least four extra passes with no regressions and at most 80 added input tokens per request to recommend default inclusion. We kept it optional. The test used a single text-only correction attempt per condition. The deliberately balanced faults do not represent their frequency in practice.

[Repair measurements](../results/rua/repair.csv) · [Raw replacements and outcomes](../results/rua/repair.jsonl.gz) · [Frozen test](https://github.com/mengwEX/rcl/commit/e5ff038)

## Which errors justify a second draft?

After the [144-instruction comparison](VISION.md#can-the-device-generate-its-own-examples) ended, we **reused those cases as development data** for a separate study. We [defined the search and confirmation rules](https://github.com/mengwEX/rcl/commit/82a39eb) and [sealed the selected rule](https://github.com/mengwEX/rcl/commit/431c461) before new generations.

The [learner](../integrations/rua/retry.py) tries all 64 subsets of six preflight rejection codes, including no retry. It starts with the handwritten `targeting` guide. Only the first rejection code can request a second independent draft. That draft uses `examples`, a note and calls built by `rcl.usage.examples(tree)` from public capabilities. Neither the first answer nor the reference or a score is shown to the second generator. A valid plan never triggers another attempt, so previously correct plans are preserved by construction.

The [development ledger](../results/rua/retry-policy.json) selected only `SYNTAX`. Matching plans rose from 80 to 99 and completed motions from 58 to 76 for 17.1% more output tokens. We also repeated **all 21 development triggers** through the [live MCP client](../results/rua/retry-live.jsonl.gz). The 42 generations matched the archived inputs and responses. Two valid but different plans were blocked. Of the 19 dispatched batches, 18 succeeded and one failed its motion check. This tests the implementation on known cases.

The confirmation set has 96 new instructions per robot, split evenly between Reach and Push observations. We collected 384 independent greedy answers from the same frozen checkpoint, two for each observation. The table counts only the calls and tokens each rule would use. Only matches with the independent reference were executed. Completion means the requested motions met tolerance in MuJoCo. These are single batches, with no requirement to finish the episode.

| Rule on 192 new requests | Calls | Valid | Matching | Completed | Input tokens | Output tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Handwritten guide, one call | 192 | 148 | 117 | 89 | 134,904 | 3,789 |
| Retry on `SYNTAX` | 201 | 157 | 124 | 96 | 141,633 | 3,959 |
| Retry on all six codes | 229 | 182 | 148 | 109 | 162,740 | 4,712 |

**Keep one call by default.** Nine retries added seven correct plans and two valid mismatches for 4.5% more output tokens. H1Hand gained four matches and H1 gained three. We required at least four on **each** robot, even if the pooled result passed. The six-code control performed better here, but exceeded the output budget on the earlier split. We did not select a new rule on the confirmation set.

[Per-group counts](../results/rua/retry.csv) · [Gains and adoption decision](../results/rua/retry.json) · [All prompts' observations, answers and receipts](../results/rua/retry.jsonl.gz)

Use Python 3.10+ to refit and audit the recorded results. The fourth command also re-executes the confirmation plans with the [simulator](SIMULATION.md).

```bash
python3 -m integrations.rua.retry fit --out fitted-policy.json
python3 -m integrations.rua.retry audit
python3 -m integrations.rua.retry_live audit
.venv/bin/python -m integrations.rua.retry replay --workers 4
```

To regenerate with the [CUDA client](VISION.md) and simulator installed, download [rua-rgb.tar.gz](https://github.com/mengwEX/rcl/releases/download/v0.2.1-alpha.1/rua-rgb.tar.gz) into the repository root. Use fresh output paths. The archive restores only operator inputs. The last command separately exercises all development triggers over MCP and checks for drift against the original generations.

```bash
.venv-rua/bin/python -m integrations.rua.images rua-rgb.tar.gz --restore runs/observations
.venv-rua/bin/python -m integrations.rua.retry generate --folder runs/observations/retry
.venv/bin/python -m integrations.rua.retry score --folder runs/observations/retry --root runs/rechecked
.venv-rua/bin/python -m integrations.rua.retry_live run --folder runs/retry-live --output runs/retry-live.jsonl.gz
```

## Reproduce or extend

From the repository root, the first command checks the published tables and decisions with Python 3.10+ alone. The other commands use the [humanoid setup](SIMULATION.md) to rerun programs on CPU without model weights. EGL is needed to render the video.

```bash
bash scripts/verify.sh --offline
bash scripts/setup-sim.sh
.venv/bin/python -m integrations.rua.rsi replay --workers 4
.venv/bin/python -m integrations.rua.rsi_confirm replay --wording --workers 4
.venv/bin/python -m integrations.rua.repair replay --workers 4
MUJOCO_GL=egl .venv/bin/python -m integrations.rua.timing_video --out timing.mp4
```

Use `bash scripts/verify.sh --humanoid` for the older physical comparisons. Use `--arms` for the independent X5 workcell or `--agent` for XPolicyLab playback after the corresponding [environment setup](../integrations/rua/README.md#reproduce). `--contact` also needs `bash scripts/setup-contact.sh`. It replays contact, mobility and tabletop trials with camera checks. `--all` runs all five groups and can take several hours. To check just one archived comparison with standard Python, try `bash scripts/verify-contact.sh audit updates`. None of these commands submits a score.

The commands below **regenerate** the model responses with the pinned checkpoint. Run them after the humanoid setup on a CUDA host with uv. The model download is approximately 8.9 GB. Use fresh paths so earlier runs remain available. For a local checkpoint add `--model /path/to/model` to `fit`, `wording`, `run` and `generate`. Use the same checkpoint throughout. The search starts with the archived development baseline. If its decision changes, inspect why before comparing a different method.

```bash
bash scripts/setup-rua.sh --model
SIM=.venv/bin/python
VLM=.venv-rua/bin/python
ROOT=runs/new-study
"$SIM" -m integrations.rua.rsi fit --root "$ROOT" --folder runs/develop --workers 4
"$SIM" -m integrations.rua.rsi wording --root "$ROOT" --folder runs/develop --workers 4
"$SIM" -m integrations.rua.rsi_confirm run --wording --root "$ROOT" --folder runs/confirm --workers 4
"$SIM" -m integrations.rua.repair prepare --folder runs/faults
"$VLM" -m integrations.rua.repair generate --folder runs/faults
"$SIM" -m integrations.rua.repair score --root "$ROOT" --folder runs/faults --workers 4
```

For an interrupted confirmation run, repeat its command with `--resume` and unchanged inputs. It requires the same roles, views and an unbroken prefix of complete pairs. Keep failed cases, count tokens for every turn, record the model and driver versions and compare on fresh instructions before recommending any change. Never tune on the reserved cases or on RoboDojo layouts or scores. The tests use one checkpoint and three related humanoid configurations in simulation. They establish neither hardware behavior nor a general robotics score.
