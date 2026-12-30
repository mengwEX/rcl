# Two-cube manipulation with RUA

This independent simulation uses the Fetch arm and box geometry from the local Gymnasium-Robotics installation. It is a custom benchmark. Results do not count towards Gymnasium or RoboDojo rankings. No RoboDojo scene, action or feedback is involved.

## Robot and tasks

[World](world.py) compiles one additional free 50 mm, 2 kg box into an in-memory copy of the installed model. Both boxes have identical physical properties. Pads are non-colliding sites. We reuse the Fetch control mapping, 20 MuJoCo steps per action, the existing RCL tool driver and its 40 ms clock. The 210 actions take 8.4 simulated seconds. Only reset assigns object poses. The operator never sees the scorer, route, seed, contact flags or speed.

- **Match** asks for both cubes on their own colored pads, starting with a specified color.
- **Stack** asks for a tower on a white pad. The first cube goes underneath. Registered `top_a` and `top_b` denote points one edge length above the measured cube centers.
- **Swap** asks to exchange the two positions. RUA must free the first position by placing the requested cube on the spare pad and letting go. This requires at least three transports.

[Scoring](tasks.py) requires both fingers contacting the lifted cube in the same sample, with the center more than 40 mm above its starting height. Every transport must then end with support at its destination and both fingers clear, gap greater than 90 mm. Require the requested order, including intermediate placement. A table placement needs actual table contact and less than 25 mm center error. Stacking needs cube contact, less than 17.5 mm XY error and 50 ± 4 mm relative height. For all ten final samples both cubes must be in place, moving under 50 mm/s, and the fully open gripper center over 65 mm from each center. Any cube center falling more than 50 mm below the initial height disqualifies the trial. Log placement stability independently of final gripper clearance. All contacts are sampled every 40 ms.

## Mechanical checks

[Calibration](calibration.py) uses 12000–12031 per task. A known route goes through the same adapter. This is a device check only. Direct reaches with 100 mm retreat passed 48/96. Vertical approaches with a 50 mm retreat delivered both cubes to stable final poses in 96/96 but failed clearance in all 96. Vertical approaches with a 100 mm retreat passed 96/96. We report every variant. Operator input omits these routes.

## Live trials

Use the pinned local Qwen3-VL-4B-Instruct worker, greedy BF16, 144 generated tokens per decision. Each call gets an instruction and view of measured RCL state, the offered signatures, recent programs and receipts, and a 480 × 480 MuJoCo frame with neutral ID labels. Red and blue are visible only in the image. No answer repair. Check, preview and dispatch the raw compact source. The budget is 18 decisions including rejections. Stop after two identical rejected calls, budget exhaustion or the physical deadline. The unused physical clock is filled with zero translation while maintaining the previous jaw command. Log every control, including this hold. A fixed-RCL run or an action replay never adds a live success.

[Development](trials.py) uses 12800–12895, 32 cases per task. A balanced block crosses first color, cube assignment, pad assignment where relevant, language and side of the table. Coordinates and relative order vary. We can use development failures to propose new compact syntax, feedback or a different presentation of measured state. Keep the base, candidate and rejected results. Freeze the algorithm and any selected policy before confirmation.

The reserved confirmation split is 14080–14271, 64 cases per task on fresh coordinates. Compare the original vocabulary and any retained candidate in paired scenes. Also test the selected interface with red and blue replaced by the same gray on both objects and pads, without changing any instruction, coordinates, names or physics. A positive camera result needs at least 12 additional correct first physical lifts and 12 additional strict passes overall. Require at least 12 additional strict passes with no additional drops or per-task decline to recommend a candidate. Report paired gains and losses explicitly. No selection, calibration or reruns to improve scores on this split.

### Guarded sequences and self-review

The original development runs routinely clamped without a cube in the jaws. `sequence` adds opt-in quoted names and calibrated `tool.pick(id)` and `tool.place(id)` to the same presentation. Compare the canonical expansions and every control and measurement against the known long-form mechanical probes with `python -m integrations.rua.tabletop.calibration sequence`. There is still a new observation between every pickup and delivery.

The `menu` condition also changes the prompt. It offers complete, individually preflighted calls. It lists all eligible object and target IDs in sorted order. It omits numeric movements and multistep examples. RUA receives the same camera view and writes the entire call. We check exactly what the model generates, even if that valid compact source is absent from the menu. This measures a presentation change, with no constrained decoding.

[Study code](study.py) runs a [bounded reviewer](../contact/review.py) with the same frozen model. The reviewer sees a development failure histogram, one failed case's instruction, initial image and up to four attempted programs with status. It proposes exactly one enabled hint key. The static list includes a reminder about reading colors, more visible attempt history, a narrower list of high-level choices and measured object proximity. It cannot request an arbitrary program or change the success metric. An invalid or repeated choice uses a review round and has no effect. The entire 96-case development block runs under each valid edit. Require no losses or new drops, and a new win or at least 5% fewer output tokens without increasing rejected requests. Input and output must each stay within twice the incumbent for a gain or 110% otherwise. Stop after four proposals or no eligible failures. Each raw proposal, prompt digest, acceptance decision and trial is retained. No gradients or model updates.

The confirmation arms are `base`, `sequence`, `menu`, `reviewed` if different and `gray` on the selected menu. Use the original adoption rule above, counting a new drop on any seed as a failure of that gate. Preserve both gains and losses per task. The 96 fixed sequence equivalence probes remain separate from all live comparisons.
