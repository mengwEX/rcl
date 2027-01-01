# Which robot tasks survive a change of instruction?

[简体中文](RESULTS.zh-CN.md) · [Interactive trial explorer](../results/rua/inspector.html) · [Comparison rules](../integrations/rua/contact/PROTOCOL.md#reading-paired-changes)

RUA is the operator. It reads the instruction, a camera view and the actions the robot offers. It proposes RCL source. The host checks that source and the simulator measures the result. The language, the operator and the motion controller can each fail separately.

## Six questions, ten paired comparisons

We fixed [these questions](../integrations/rua/contact/PROTOCOL.md#reading-paired-changes) after the four earlier comparisons below, before collecting these results. Each row counts **complete starts**. Starting at the same layout, can the robot follow every change of goal, sign or lamp? For the last four studies it must also succeed when the same choices are offered in reverse. A gain is a start that passed only with the new interface. A loss passed only with the old one.

| Change | Robot | Trials per start and interface | Before | After | Gained | Lost |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [Changed signs](../results/rua/contact/selectors.csv) | H1 | 3 | 0/24 | 0/24 | 0 | 0 |
| [Changed signs](../results/rua/contact/selectors.csv) | H1Hand | 3 | 0/24 | 0/24 | 0 | 0 |
| [Lamp goes dark](../results/rua/contact/delayed.csv) | H1 | 3 | 0/24 | 13/24 | 13 | 0 |
| [Lamp goes dark](../results/rua/contact/delayed.csv) | H1Hand | 3 | 0/24 | 12/24 | 12 | 0 |
| [Read the second panel](../results/rua/contact/signatures.csv) | H1 | 4 | 3/16 | 6/16 | 5 | 2 |
| [Read the second panel](../results/rua/contact/signatures.csv) | H1Hand | 4 | 3/16 | 7/16 | 6 | 2 |
| [Read two frames](../results/rua/contact/frames.csv) | H1 | 8 | 0/16 | 2/16 | 2 | 0 |
| [Read two frames](../results/rua/contact/frames.csv) | H1Hand | 8 | 0/16 | 2/16 | 2 | 0 |
| [Revise the action menu](../results/rua/tabletop/prefixes.csv) | Modified Fetch | 6 | 13/64 | 22/64 | 13 | 4 |
| [New goal on release](../results/rua/tabletop/updates.csv) | Modified Fetch | 6 | 2/64 | 32/64 | 31 | 1 |

[Start IDs and exact criteria](../results/rua/representative.csv) · [Individual trials grouped by guide](../results/rua/scorecard.csv) · [Menu order](../results/rua/orders.csv)

The two navigation tests require all three routes without contact or falls. The lever rule test requires exact reconstruction of the requested rule even if a different rule happens to give the same durations. The second lever test checks physical effects across four continuations. On the tabletop a pass also requires an explicit wait through the deadline without a refused request. The tasks and units differ. Adding the rows would give a misleading score. These are local simulations, independent of RoboDojo.

**A stop request needs its own check.** In the last row the second instruction came after the first release and retreat. Each of the 64 starts had three continuations (stop, stack or exchange) in each of two menu orders. The revised guide gained 31 starts and lost start 46235. On the 128 stop trials a new motion still followed the request **12 times**, down from 38. Explicit [withdrawal](ADAPTER.md#withdrawing-control) must remain available independently of what the operator understands.

## What was actually tested?

One frozen Qwen3-VL-4B-Instruct model made **94,119 calls** in [44 local comparisons](../results/rua/inventory.csv). They cover 3,432 distinct confirmation seeds, 35,040 episodes, 61,402,412 input tokens and 1,413,290 output tokens. One episode is one attempt under one condition. Different devices, menus, languages and continuations can reuse a scene. Counts measure workload. They exclude development, calibration, reviewers, replay and unscored MCP demonstrations.

[The input audit](../results/rua/inputs.csv) found only 185 distinct instruction strings. In 31,188 episodes that string also appeared in development. No opening pair of user message and RGB digests reappeared from development. Even one changed pixel can change that result. Complete system, user and camera digests exist for 66,278 of the 94,119 calls. Those contained 40,274 distinct input triples. None had differing raw replies. This does not establish generalization to novel requests.

To examine a failure, open [the explorer](../results/rua/inspector.html) in a local browser after cloning or downloading the page. It works offline. Select an experiment and two interfaces, then choose a start to see the instruction, actions, measurements and replay commands. The address preserves the selection, including language. Try [a stop after release](../results/rua/inspector.html#study=updates&context=stop&a=tail&b=resume&seed=46208&ui=en).

## Four earlier comparisons

These results were already available when we chose the six questions above. Each row uses a separate comparison and its own success condition.

| Task | Starting point | With the change | What mattered |
| --- | --- | --- | --- |
| [H1Hand Push](../results/rua/contact/push.csv) | 4/64 | 23/64 | Offer `sweep` and its guide with nominal settings. Drops fell from 53 to 3. |
| [H1 Push](../results/rua/contact/push.csv) | 8/64 | 19/64 | Same change. Drops fell from 39 to 4. |
| [H1Hand Maze](../results/rua/contact/finish.csv) | 0/72 | 56/72 | Refresh the action list as the time budget shrinks. 15 episodes still had wall contact. |
| [H1 Maze](../results/rua/contact/finish.csv) | 0/72 | 52/72 | Same refresh. 19 episodes still had wall contact. |
| [Fetch Push](../results/rua/contact/fetch.csv) | 29/61 | 60/61 | Use the guide selected in development. No earlier pass was lost. |
| [Fetch Slide](../results/rua/contact/fetch.csv) | 12/64 | 33/64 | Input grew to 2.13 times the original cost, over the 1.75 limit. |
| [Fetch Pick](../results/rua/contact/fetch.csv) | 0/62 | 0/62 | Output fell from 20,149 to 7,194 tokens. Meeting a cost criterion here says nothing about grasping ability. |
| [Fetch with English instructions](../results/rua/contact/refined.csv) | 32/72 | 56/72 | The later menu study selected `reviewed` for Pick, `menu` for Push and `shortlist` for Slide. |
| [Same Fetch scenes in Chinese](../results/rua/contact/refined.csv) | 23/72 | 56/72 | Both languages ended with 24 Pick, 21 Push and 11 Slide passes out of 24 each. |

The Push comparison starts with a typed example and direction advice (`typed`). [Device settings and guide changes](../results/rua/contact/push.json) reached 36/64 on H1Hand and 20/64 on H1. On H1, comparing the nominal and calibrated interfaces across matched starts gives 15 gains and **14 losses**. Keeping one more success overall hides those regressions. In the Maze both robots crossed all markers in 69/72 episodes even before the refresh. Both later completed the clock on 71/72. Neither met the [wall-contact requirement](../results/rua/contact/finish.json).

The first Fetch comparison uses `contact` and `learned`. It excludes starts already at the target from both pass denominators and includes them in token totals. The later [review](../results/rua/contact/refined-policy.json) used new scenes. We kept the original Push menu, even though another candidate later scored 22/24. The task-specific choices were fixed before the test, and English and Chinese reuse the same 72 starts.

The earlier [client route trial](../results/rua/contact/route.csv) used a different set of 72 starts per robot. On H1, the number reaching all checkpoints rose from 3 with individual calls to 30 with routes. On H1Hand it rose from 2 to 28. All 58 arrivals in the route condition stopped at tick 900 of 1,000. With 2 seconds left, the final response repeated a previously executed 18-second route. The dispatcher rejected all 58 for exceeding the budget. Two H1 and four H1Hand arrivals had wall contact as well. No strict pass in either condition. [Raw replies and results](../results/rua/contact/route.jsonl.gz).

## Where a menu helped and where it failed

The [paired Fetch study](../results/rua/contact/interaction.csv) changed the available calls while keeping each initial scene and camera view fixed across languages. `quote` accepts quoted identifiers. `menu` shows concrete choices that passed preflight. Count each language separately on the same layouts, excluding resets that already satisfied the goal.

| Task | Language | Strict with `quote` | Strict with `menu` | Gained / lost | Drops with `menu` |
| --- | --- | ---: | ---: | ---: | ---: |
| Pick | English | 0/28 | 0/28 | 0 / 0 | 0 |
| Pick | Chinese | 0/28 | 0/28 | 0 / 0 | 0 |
| Push | English | 25/28 | 27/28 | 2 / 0 | 0 |
| Push | Chinese | 1/28 | 27/28 | 26 / 0 | 0 |
| Slide | English | 16/32 | 14/32 | 0 / 2 | 3 |
| Slide | Chinese | 12/32 | 0/32 | 0 / 12 | 13 |

The model issued **128 valid calls** in Chinese Slide with the menu. It touched the object on all 32 starts and finished none of them. On Pick the menu led to contact on all 28 eligible starts in each language, with no lifts. Inspect [the calls and receipts](../results/rua/contact/interaction.jsonl.gz) before reusing a menu on a different task.

### Did offering both hands change which one moved?

In the [humanoid Push study](../results/rua/contact/hands.csv), the dual-hand controller with a fixed resting position for the idle hand (`parked`) started on the left in every trial on both robots. Reversing the order produced 28 right-hand starts on H1Hand and 30 on H1, with no first dispatch on the remaining starts. Compared with the single-hand controller, `parked` gained 12 and lost one on H1 (18 to 29 successes out of 48). H1Hand gained eight and lost eleven (27 to 24 out of 48). This comparison changes the controller as well as the offer.

On [fresh push scenes](../results/rua/contact/layout.csv), `paths` displayed the distance to approach each stroke. Reversing the options alone changed H1Hand from 11/31 to 16/31 (9 gains, 4 losses), and H1 from 18/31 to 9/31 (3 gains, 12 losses). Both used the right hand first in all 31 reversed trials. On each robot one of 32 starts was already at the goal.

### A correct first choice can still miss the deadline

The [exact route condition](../results/rua/contact/hold.csv) chose the right first destination on all 72 starts for each robot. Each reached the last checkpoint on 70 starts. Neither finished the required 1,000 ticks on any start. Showing a route with a final hold also scored zero strict completions. The separate [refresh study](../results/rua/contact/finish.csv) kept the terminal offer and replaced the system instruction with a wait-only prompt once no leg could fit. Its own controls used the same new starts.

## Following a sign when a route changes

### Changing a selector and changing the controller

In the [moving sign study](../results/rua/contact/selectors.csv), both robots rejected all 144 original requests. The model put landmark IDs in the slots for tags. Offering just the tag vocabulary removed every rejection. Each robot then completed 34 of 72 individual trials strictly, yet neither completed all three alternatives on any start. For each robot there were 38 trials with wall contact and two falls.

The [separate heading correction](../results/rua/contact/selectors.json) used the same guide. It gained 17 strict completions on H1 and 13 on H1Hand without losing any. All three continuations passed at 15 and 13 starts out of 24, respectively. No falls remained. Wall contact still affected 21 and 25 trials. Credit this gain to the controller. The change in visible syntax alone failed the contact requirements.

### Which color did the robot see?

In the [first test](../results/rua/contact/cue.csv), putting the original lamp in a journal gave different prompts at the fork. The model still returned the same fork answer for each triplet. Neither robot completed a strict trial with the journal.

On [new starts](../results/rua/contact/delayed.csv), separating past readings from current destinations and offering literal IDs yielded 2/24 complete triplets for H1 and 5/24 for H1Hand. Using `body.visit(@tag)` in the same rows raised those counts to 13 and 12. Both reached the correct exit in 71 of 72 trials. Avoiding wall contact brought the strict counts down to 44 and 54. Relative to the journal, wall-contact totals fell from 72 to 27 on H1 and 66 to 17 on H1Hand. That last reduction includes one newly affected trial. Masking the original color in the image and measurements left no complete triplets on either robot.

### What changed at the wall?

A [separate H1 controller comparison](../results/rua/contact/approach.csv) changed the approach to the exit. It adds a lateral offset of up to 18 cm as the robot nears the destination from one direction. The first images, instructions and replies matched for every pair. With moving signs the number of starts passing all three routes rose from 17/32 to 29/32. With delayed cues it rose from 16/32 to 28/32. In each test wall contact fell from 39 to 7 of 96 routes, without a new collision or fall. [Both comparisons passed their criteria](../results/rua/contact/approach.json). This change applies to H1 alone.

## Reading a panel and timing the next movement

### Why did the lever stop working after the fourth correct press?

On [H1 start 40800/0](../results/rua/contact/timers.csv) the measured holds were 400, 1,020, 1,040 and 400 ms. RUA still failed the task. Twice it prefixed the final `wait_ms(6400)` with the heading `RCL`. Neither answer advanced the clock.

In this experiment each robot read two lights per panel, with color measurements from registered image patches. We changed only how the client asked for the final wait. The responses before that turn matched across all three conditions. A reset counts only if both continuations work.

| Device | Heading and wait | Copy only the wait | Copy `wait_remaining()` | Stale image | Gray panel |
| --- | ---: | ---: | ---: | ---: | ---: |
| H1 | 12/32 | 30/32 | 30/32 | 0/32 | 0/32 |
| H1Hand | 25/32 | 30/32 | 30/32 | 0/32 | 0/32 |

H1 cleared the [six additional starts](../results/rua/contact/timers.json) requirement. H1Hand gained five. The shorter spelling saved 320 output tokens per device across 64 trials versus copying the literal duration. It added no passes. Both robots missed the final 400 ms target at 40807/1 and 40811/0, where RUA asked for 1,000 ms.

An [earlier guide](../results/rua/contact/pressure.csv) failed to start moving in any of 512 episodes including visual controls. The first answer copied a heading, two menu lines and a wait verbatim 496 times. The later experiments separated the signature, allowed durations and timer. These distinct experiments use different resets. Only comparisons within a study are paired.

In the [separate two-press experiment](../results/rua/contact/panels.csv), one line with two durations cut output from 3,879 to 2,972 tokens on H1Hand, with 5/32 starts complete in either format. Two passed starts were lost and two were gained. Adding the two measured lamp readings to that one-line prompt raised H1Hand from 5 to 17 complete starts and H1 from 3 to 6. This was a fixed instrument with known patch locations. It does not test general visual recognition.

### Do the answers survive a change in menu order?

In the [sensor map trial](../results/rua/contact/rows.csv), the model could copy an entire row for each field. H1 completed all four lamp variants from 7 of 16 starts, H1Hand from 5. Reversing the choices **within** each row lost all seven and all five of those starts. One different H1Hand start passed. A well-formed answer can still name the wrong lamp.

On [other starts](../results/rua/contact/remap.csv), a second offer after a rejected program increased the number of correct single trials from 21 to 29 of 64 on H1 and from 23 to 32 on H1Hand. Across all four variants the counts went from 1 to 1 and 0 to 1 of 16. One useful correction on one image gives little assurance about a changed reading.

### Does a physical pass prove the rule was understood?

In the [two-panel lever study](../results/rua/contact/signatures.csv), each interface offered exactly 16 programs. Printing the four choices as fields took 26,368 input tokens per robot and order across 32 trials, down from 34,176 for complete calls. With the order reversed, H1 reproduced the rule and passed both continuations on 10/16 starts, up from 3/16. H1Hand went from 4/16 to 10/16.

Across both orders the fields produced eight physically complete starts per robot. Only six on H1 and seven on H1Hand also had the right rule. One incorrect mapping can still produce the requested hold on the lamp that appeared. Two previously complete starts on each robot were lost with fields. Keep the rule check alongside the sensor check.

### Did it use both panels?

On [two observations per request](../results/rua/contact/echo.csv), the initial two presses always required 400 and 1000 ms. Both robots stopped before movement in every one of the 640 trials. Of 1,280 proposed programs, 1,264 supplied two numbered durations without the required operation name. The other 16 just supplied two numbers. The parser rejected them all. This experiment cannot tell us which representation best preserves the earlier observation.

In the [next test](../results/rua/contact/recall.csv) we offered all four executable calls. With named channels and the ordinary menu, the model completed no four-way set and passed no strict trial on either robot. Reversing the menu raised strict passes from 0/64 to 15/64 on H1 and from 0/64 to 14/64 on H1Hand. Yet no eligible set produced four different second replies. Hiding the first panel still gave 12/64 and 14/64. Those individual passes provide little evidence that the operator used both observations.

### Why does one fewer call still miss the signal?

[Each new observation](../results/rua/contact/paced.csv) cost 600 ms of simulated posture control per model decision. Moving actuation 300 ms earlier eliminated every late second start in the four real-image comparisons on both robots. Reusing one rule for both panels still required a fresh reading after release. With that earlier schedule and the forward menu, RUA used 64 model calls instead of 96 across 32 runs per robot. An identical rule and first action led to different second actions and two successes on 6/16 H1 starts and 5/16 H1Hand starts. Reversing the menu left 1/16 and 2/16. Neither change passed its [full test](../integrations/rua/switch/PROTOCOL.md). The clock paused during inference, so this gives no real-time guarantee.

## When the same object has two roles

On [the reference test](../results/rua/tabletop/references.csv) adding attributes to the object list raised complete color matches from 43/64 to 60/64 with no losses. The same interface scored 0/64 for both stacking and swapping. In **all 64** first stack replies the upper cube appeared as its own support, for example `tool.transfer(b,base,a,on(a))`. The runtime refused 61 with `SELF_REFERENCE` and the other three exceeded the reply budget. The next attempt produced the same counts. On swapping, 59 of the 60 accepted first plans sent the second cube to **its own** starting point. Those motions were legal but didn't exchange the cubes. See the [replies and observations](../results/rua/tabletop/references.jsonl.gz).

### Can examples hide a regression?

On [task-specific tables](../results/rua/tabletop/lessons.csv), adding placeholder examples to a checked script raised total clean results from 62/192 to 63/192. That one extra pass conceals two large changes. Stack gained 59 starts with no loss. Matching fell from 60/64 to 2/64, gaining one and losing 59. Neither method solved the exchange. A larger total is an inadequate reason to change the default.

Filtering the examples by the available placements [on new starts](../results/rua/tabletop/filtering.csv) restored 53 clean matching starts without a loss but dropped stacking from 61/64 to 44/64, gaining 3 and losing 20. Filtering examples of reusable orders instead raised exchanges from 0/64 to 32/64 and reduced stacking from 41/64 to 14/64. These gains are task dependent.

### Where did the exchange stop?

In [960 trials on the same table](../results/rua/tabletop/shared.csv), separating the example calls onto individual lines and requesting one transfer per line raised clean completions from 42/192 to 87/192. This method matched colors in 37 trials and stacked in 50. It exchanged the cubes in **0/64**. No start passed all three requests.

For a closer look, compare the first proposed program with the requested exchange, in order. In 2 of 64 trials the first transfer was wrong. In 5 more the second was wrong. In the remaining 57 the operator sent the first cube to the temporary pad, moved the other cube to the vacated place and then waited. It omitted the third transfer back from the pad. No additional motor precision can execute a missing call. The [successful three-way video](../media/shared-table.mp4) uses a different interface on a selected development start.

### What happens when RUA gives a pattern a name?

On the [shared table](../results/rua/tabletop/patterns.csv), adding learned titles to worked examples raised strict finishes from 87 to 106 of 192. Neither guide finished a swap. Letting RUA call the names with arguments yielded 51 finishes. Simply reversing that list produced 150. Matching stayed at 27/64, stacking went from 3 to 63 and swapping from 21 to 60. Rejections fell from 295 to 115. The reversed list passed all three requests on 24 starts, including 12 with clean waits. The original order had zero. The [paired gain](../results/rua/tabletop/patterns.json) survives the hazard and task checks for that order change. It does not establish a benefit from naming alone.

### Does supplying all arguments remove the ordering effect?

No. With [complete rows](../results/rua/tabletop/bindings.csv), the model had every legal substitution, including wrong destinations. Numbers without explanations led to 3/192 strict finishes, 348 rejected replies and no complete start. Describing each expansion produced 112 finishes and just nine rejections. All three instructions ended cleanly on 22/64 starts, with no losses against the numbered menu. Reversing and renumbering those same rows lost every one of those starts. It still produced just 15 rejections. Matching improved from 25 to 32, but stacking fell from 55 to four and swapping from 32 to zero. Well-formed replies can still select the wrong program.

### Does shorter notation still work with a reversed menu?

In [three tabletop tasks](../results/rua/tabletop/prefixes.csv), shortening the original choice without other changes raised complete starts from 26 to 28 out of 64 in the original order. Reverse the same menus and the count fell from 27 to 5. Only 3 of 64 passed with the shorter form in both orders. For the revised guide those three counts were 40, 22 and 22. Against the original guide, start 44929 joined the set that passed both orders. Start 44934 left it. Every complete start requires a final explicit wait without a refusal on any of its six trials.

After a [new instruction on release](../results/rua/tabletop/updates.csv), `resume` improved the number of starts that passed every request in both orders from 2 to 32. Orders matter for stops as well. The original guide issued another movement after 29 stops in forward order and 9 in reverse. The new guide still did so 10 and 2 times. A requester who needs to withdraw permission must have a [control](ADAPTER.md#withdrawing-control) independent of the model's language interpretation.

## Reproduce a comparison

With a full Git checkout and standard Python, check the frozen revisions, the [inputs](../results/rua/inputs.csv), the table at the top, the explorer and the release experiment. Omit `--git` in a shallow checkout.

```bash
python3 -m integrations.rua.inventory --git --check
python3 -m integrations.rua.inputs --check
python3 -m integrations.rua.representative --check
python3 -m integrations.rua.inspector --check
bash scripts/verify-contact.sh audit updates
```

Run `bash scripts/verify-contact.sh audit` to check all archived reports. After [installing the simulators](RSI.md#reproduce-or-extend), use `bash scripts/verify-contact.sh replay updates` to regenerate this comparison from the recorded model responses. It rechecks measurements and camera data. A new inference run is a separate experiment. Use the [raw scores and pairing rules](../integrations/rua/contact/PROTOCOL.md#reading-paired-changes) to interpret a change. Each decision still depends on its original threshold, including regressions and costs.
