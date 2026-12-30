# Spring lever

These are custom instrument tasks in the standard actuator version of HumanoidBench Door on H1 and H1Hand. The original return is logged. The goal here is to keep the door shut and operate its spring lever. Do not report a Door completion.

## Mechanical trials

- Apply one RCL command at a time on a 20 ms clock. Enumerate all 16 four-press patterns, 400 and 1000 ms. One press takes 2700 ms plus the requested hold. Use the remaining time to observe release through tick 1000. Include every episode.
- [Servo](calibration.py) compares a fixed release time with three sensor-triggered release leads (5, 7 and 9 ticks) on 40192–40207. Rank feedback variants by instability, strict passes, timing and error. Use 40256–40287 to compare the winner with fixed release. Require at least three extra passes, no new instability and no decrease in contact or timing.
- [Posture](posture.py) tests 18 H1 poses on 40320–40335. Rank by instability, strict passes, contact, timing and error. Compare the winner with the prior pose on 40384–40415. Require at least four extra passes without new instability or lower contact, timing or receipt counts.
- [Measures](signals.py) use joint angles and contacts, independently of RCL receipts. Record a high interval from at least 0.75 rad to at most 0.35 rad. Require each measured hold within 180 ms, contact around its onset, release through 200 ms, at least 1.55 m head height, less than 0.1 rad of door motion, all 1000 ticks without early termination and a final 400 ms within 0.25 rad of rest. H1 uses its distal forearm collider. H1Hand requires wrist or hand contact. A 50 Hz trace can miss contacts between samples.
- The operator sees the selected settings through the same public [press](../../../docs/CONTACT.md#measure-a-press-and-release) capability. Require aligned contact measurements. On posture violations stop at the end of the active command group. Never continue a failed physical batch.

## Live panel

A virtual two-lamp panel appears on MuJoCo RGB. The bilingual request maps red and blue to hold times. At 6000 ms a second panel replaces the first. At 12000 ms the panel goes dark. The fourth activation can occur after lights-out because the arm takes time to approach. Require the first two rising edges before 6000 ms and the next two after the change, with the last edge before 14100 ms. Each press must match the actual sequence. Only RUA can advance the clock, including the final wait. RCL keeps its 10000 ms per-request limit.

Every reset has two branches with identical initial pixels, robot state and operator instruction. They require opposite second-panel answers. A complete pair needs strict physical success on **both** branches. Each block of 16 resets crosses first-panel colors, mapping direction and language. All 16 possible four-hold sequences have the same frequency. Group by reset when comparing methods. Call the model at most seven times, stopping on a failed physical action, two identical consecutive rejections or time exhaustion. Preserve raw output. No unrequested corrections, hidden final holds or task state in the action catalog.

- Development uses H1Hand 40448–40463. Compare `plain` with `lines`, which adds two-press grouping guidance to the same calls and input. Prefer fewer unstable episodes, more complete pairs, more strict episodes, fewer calls and fewer output tokens, in that order.
- Confirm independently on both devices at 40608–40639. Repeat the selected method with stale lights and with both lights grayed. Keep the same physical devices, clocks and score. For each comparison require at least six net new complete pairs, no new reset with instability and no lower strict count. Report two-sided paired sign statistics as descriptive measures. Multiple comparisons and repeated gestures limit generalization.
- Audit records and recompute switch reports with `python3 -m integrations.rua.switch.study audit`. Replay in the simulation environment with `.venv/bin/python -m integrations.rua.switch.study replay --pixels`. Pixel replay checks the operator input. It does not regenerate a response.
