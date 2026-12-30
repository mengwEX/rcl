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
