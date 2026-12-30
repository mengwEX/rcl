# RUA language experiment

The operator should decide what to do. The robot owns local interpolation and feedback. We test whether changing the language improves the operator's ability to generate usable programs and recover from errors. The baseline uses RCL `dual_arm/0.3` with optional Core `reach` and `move`. We will keep the separate [imitation-learning experiment](../robodojo/PROTOCOL.md) as a low-level reference.

## Boundary

Use an independent, randomly generated MuJoCo inspection bench. It uses X5 robot geometry and fixed bases, with no RoboDojo tasks, layouts, prompts, checker, trajectories or official score. No results or traces from a RoboDojo layout may guide any change to the system. This experiment does not establish a leaderboard ranking or official eligibility.

One frozen [Qwen3-VL-4B-Instruct checkpoint](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct/tree/ebb281ec70b05090aa6165b016eac8ec08e71b17) sees a current RGB image, an instruction, the public affordances and measured state, plus earlier responses and receipts from this episode. Draw opaque IDs on calibrated markers. Only the image associates a color with an ID. Publish the world coordinates of the corresponding inspection points in the capability tree. Do not give the model the answer, seed, evaluator or a library of task solutions. Use greedy generation. Start with empty memory each time.

## Improvement cycle

1. Run the baseline on development seeds **0–23**. Save raw generations, errors, measurements, token counts and timing. Classify failures by syntax, addressing, geometry, execution and goal completion. Distinguish a successful motion towards a wrong goal from a successful task.
2. Propose general changes to grammar, validation, capabilities or diagnostics. Add tests covering the concrete failures, rejected ambiguities and backwards compatibility. Re-run on development cases. Keep a record of revisions, costs and failures, including regressions. Freeze the operator, interfaces and candidate before running the comparison on new cases.
3. Run paired comparisons on withheld seeds **100–179**. Reuse identical initial states, goals, image production, controller settings, clock, model weights, decoding and interaction budget. Change only the interface under test and its usage instructions. Never pick a version from that set. A further design round needs fresh cases.

## Cases and measurements

Four equally frequent families exercise one arm, two arms, offsets from named targets, and a changed target. Each episode has up to three generations. A target change occurs once after the first dispatched program in that family, before the next observation and success test. The agent gets no post-hoc hints from the checker. Evaluate tool positions and specified closure fractions from the final measured robot state, including unchanged parts. Require each relevant position error ≤ 15 mm and each closure error ≤ 8 percentage points. Score at the end of a dispatch and end the episode on success. A parse rejection consumes a generation and advances no physics.

Report first-generation acceptance, success after one generation, eventual task success, additional generations, tokens, and wall time separately. Pair by seed and include every trial. This checks visually grounded code generation and physical pointing in a calibrated, unloaded workspace. Contact, grasp, general household manipulation and hardware safety require separate evidence.

An independent calibration check uses commanded and measured travel for a full gripper sweep. Keep the original [tracking results](../../results/robodojo/isaac/summary.json) on their published command scale. Do not re-score those trials with the new convention.

## Freeze after development

- The initial grammar prompt in commit `2f2590a` led to 72 rejections on 24 cases. The operator copied a literal placeholder into the path and frequently omitted units. Giving the **same** canonical syntax complete examples yielded 18/24 successes. Use this stronger prompt as the comparator.
- In commit `b2d52a5`, a first compact implementation required dots between all actions. It yielded 13/24 without the offset signature and 10/24 with it. Many valid action pairs were separated by a newline. Accept a newline as a sequential separator at *complete outer group* boundaries. Keep simultaneous dispatch explicit.
- The revised developer comparison yielded 19/24 and 24/24 respectively. Freeze the newline-aware parser, usage cards and operator before scoring seeds 100–179. Use the same X5 controller, 800 ms examples and calibrated physical scale in every condition. Three generations maximum, 144 output tokens per generation including EOS. The instruction and camera are identical at the start. Later inputs reflect each run's physical state and replies.
- Compare the usage cards `examples` (canonical), `short` (compact without advertising the offset call), and `offset` (compact with the offset signature and example). Keep the full compiler in both compact conditions. Check whether a short-card trial spontaneously uses the unadvertised operator. The comparison includes the syntax shown to the model, signature list and associated examples. It cannot isolate the parser alone. Rotate the order per seed.
- Primary comparison: eventual completion and generated tokens per episode for `offset` vs `examples`. Include the intermediate variant to separate the cost of shorthand from the ability to express relative targets. Report the four families independently, original first-run failures, all three attempts when necessary, and paired changes. A shifted target requires at least two dispatches by construction. End-to-end generation times include warm-up and local device load. Results apply to one checkpoint and the specified tasks.

## Independent humanoid portability check

Test a different question with new HumanoidBench Stand seeds 1200–1231. Can the operator write a gesture once on H1Hand and reuse it on a position-controlled and a torque-controlled robot? Alternate English and Simplified Chinese instructions. Require stabilization for 2 seconds, a measured lift of a specified hand, and a specified index or middle finger closure on that hand. Compare the requested actions and values to the actual reports. Require every action to succeed and standing to pass through the end of the upstream episode. Count syntax errors, missing actions, wrong intent and control failures.

Use the same frozen model with one generation per instruction, the initial H1Hand camera and available actions. Use the unchanged source on H1Hand, G1 and H1. Also try fixing the canonical timings from H1Hand on G1. As a separate, deliberately portable control, set the canonical closure time explicitly to 2000 ms on H1Hand and G1. The two robots have different physical timing limits. H1 lacks individual finger control. A missing capability should reject the entire program before motion. Do not infer a generic advantage over a hand-authored common timing when both succeed. Keep these trials separate from the 2,900 historical HumanoidBench episodes and from the 80-scene operator comparison.

## Does a preview improve intent review?

This is an independent controlled test of **reviewing drafts**, separate from generation. Use 48 new HumanoidBench H1Hand Stand starts, seeds 1400–1447. Balance six movement directions, English and Simplified Chinese. For each of the twelve pairs, construct four valid compact drafts. One matches the instruction, one reverses the direction, one names the wrong finger and one changes the lift or translation distance. These are deliberately injected faults. Their rate is not an estimate of an operator's error rate.

The frozen model may reply KEEP or replace the whole program once. It sees the instruction, draft, compact signatures and ordinary check reply including canonical expansion. Compare with the same inputs and a structured schedule of effects appended to the check reply. Do not show the fault type, seed, expected answer or benchmark scoring logic. Use text only, rotate condition order by seed and use no cross-turn memory. Count a final answer as correct only if all action types, body parts, direction, magnitude, order, initial stabilization time and closure agree, and the whole program passes preflight. Report resolutions, regressions on clean drafts and token cost separately. Also run the reviewed programs on the real simulator, scoring intent, receipts and continued standing separately. Never describe these synthetic edits as natural agent errors.

## Can independent transcription catch misleading drafts?

The optional schedule in the preceding 48-pair study reduced intent matches from 28 to 22. Both prompts kept every wrong-finger draft. Keep the display opt-in. Test an alternative with **new** synthetic drafts from seeds 1600–1791. Cover six directions, two languages and two phrasings. For each combination, four drafts are correct and four contain one error each in direction, finger, distance or closure.

1. Repeat the plain KEEP-or-edit reviewer with the proposed program and its ordinary check result. Count a literal KEEP as accepting this draft.
2. Give the same frozen model only the original instruction and generic syntax card. Generate a fresh program without the proposed source or its expansion. Count only structural agreement in the checked IR via `rcl_compare` as accepting the draft. A difference, absent capability or parse failure blocks acceptance. Independent here means separate input, not independent weights or uncorrelated errors.
3. Report **wrongly accepted flawed drafts** and **blocked clean drafts** separately. Measure token costs. As a separate simulation-only counterfactual, execute the two reviewers' resulting programs (including rewrites, even when the comparison differs) on fresh resets. Apply the same goal, motion and standing tests as before. These rollouts evaluate the replacements. Automatic substitution is not part of the agreement check. Neither method authorizes dispatch or establishes safety.

## Do whole call signatures and timing instructions generalize?

The first eight independent XPolicyLab development cases showed six missing paths. Full signatures and examples fixed the addresses, yet two programs reached the right endpoints in the wrong order. Add an explicit rule for grouping. Keep the endpoints-only development logs and add a strict comparison with an evaluator-side reference that also checks ordering, action types, arguments and default times.

Freeze the bridge, prompts, order and cases before seeds 2000–2095. Run the same model on 96 fresh relative commands in English and Simplified Chinese covering six directions, two sides and four action patterns. Use the independent, unloaded MuJoCo cell with a head image and calibrated gripper travel. No benchmark task, layout or example enters this study.

- Compare the original bare method descriptions and the revised catalog with fully qualified signatures, full path examples and explicit timing semantics. The intervention includes the instruction card. It does not isolate the catalog field alone.
- Generate a separate compact reference using the same weights with the original instruction and a text-only generic usage card. Do not show the issued plan, image, draft check or result. Measure actual operator errors, wrongful agreements and blocked correct programs. Compare against exact normalized reference actions and groups for this diagnostic. A different valid implementation could be rejected.
- Use one generation per plan. Rotate order by pair and reset model history. Run three physical conditions in the actual bridge with slots 2 and 5, observed in reverse order. Score both final physical errors (15 mm, 8 percentage points), last-group and prior feedback, and the stricter requirement of structural match. Include the results of every case. When ordering is unspecified it must not be inferred by an implementation in general. These fixtures prescribe the order explicitly.
