# Contact and mobile robots

**English** · [简体中文](CONTACT.zh-CN.md) · [Core](../SPEC.md) · [Compact RCL](COMPACT.md) · [Adapter guide](ADAPTER.md)

These are opt-in experiments on the development branch. Choose a short action that has a measurable end condition. A motion report says what the device did. The caller still needs an observation to decide whether the instruction is complete.

| Observation | Request | What the adapter verifies |
| --- | --- | --- |
| A movable box and a goal on one plane | `left.hand.sweep(box,goal)` | Three measured via points and a final tool position |
| A gripper above an object | `tool.approach(block)` | The standoff point and the observed object center |
| Open jaws aligned around an object | `tool.gripper.clamp()` | A stable, nonzero aperture during closure |
| A registered location in a corridor | `body.go(a)` | The XY position of the base origin |

## Discover and inspect

See the [operator results and replays](../integrations/rua/contact/README.md) for complete examples of these optional interfaces in use.

Read `observe` and `catalog` for the same snapshot. Omit unsupported capabilities. A caller must handle `UNSUPPORTED`, `DISABLED` and `NO_TARGET` independently. Supply the original compact source to `check` with `preview=true`. Confirm the expanded coordinates, times, locks and deadline. A stale observation invalidates all its geometry. Two identical source strings on new observations may request different points.

```rclc
left.hand.sweep(box,goal)
```

Inspect the [H1Hand calibration](../examples/sim/sweep-h1hand.json) and the [H1 calibration](../examples/sim/sweep-h1.json). They are independent experimental candidates. The normal simulator advertises no stroke until the user selects a calibration for that robot. Inspect either without moving the simulated robot.

```bash
bash scripts/setup-sim.sh
.venv/bin/python -m rcl.sim check examples/sim/sweep.rclc --task push --robot h1hand --seed 9004 --syntax compact/0.4 --preview --sweep-calibration examples/sim/sweep-h1hand.json
.venv/bin/python -m rcl.sim check examples/sim/sweep.rclc --task push --robot h1 --seed 9004 --syntax compact/0.4 --preview --sweep-calibration examples/sim/sweep-h1.json
```

## Lowering a calibrated path

Both calls below require an enabled `path` and the corresponding entry on **that** path. Their Core result is a path with world coordinates and a time per segment. Preserve the parent action's locks and workspace checks. The catalog adds `timing="fixed"` and gives the segment sum in `ms`. Omitting the duration selects this sum. An explicit mismatch is a `LIMIT` error. Count every expanded point toward the item limit. Reject the whole batch before dispatch if any point or time fails validation. Measure every attempted point. Stop the path if a via error exceeds `max_via_error_m`. Measure the final point against `tolerance_m`.

### Approach

Advertise `path.approach` with positive `clearance_m` and exactly two entries in `segments_ms`. For `tool.approach(p)`, read point `p` once from the current observation. Move to `p + [0,0,clearance_m]` and then descend to `p`. Both targets are fixed at preflight, including when the call follows another command in the same batch. Each segment starts from its measured start. The operator must choose the gripper command and check for obstructions. A standoff does not establish clearance along the entire path.

### Sweep

Use `path.sweep` and a measured `scene.sites` entry on the same part. The [reference implementation](../rcl/sweep.py) uses the following calibration, in metres and milliseconds.

```json
{
  "approach_m": 0.08,
  "stop_m": 0.05,
  "lift_m": 0.10,
  "offset_m": [0, 0, 0],
  "plane_tolerance_m": 0.012,
  "segments_ms": [160, 360, 160, 480]
}
```

This example is for the simulated Fetch pusher. The arm requests 1,160 ms. Each duration must be a positive integer on the control grid and at least `min_segment_ms`. The path must fit `max_points` and its time range. Require `approach_m > stop_m ≥ 0`, positive lift, nonnegative plane tolerance and finite numbers. The optional `route` defaults to `over`.

1. Resolve `object` and `target` IDs in that order. Reject missing references, swapped roles, height differences above `plane_tolerance_m`, or horizontal separations below one micrometre. Errors are `NO_REFERENCE`, `ROLE`, `PLANE` and `DIRECTION` respectively.
2. Let `u` be the horizontal unit vector from object to target. The behind point is object XY plus offset XY minus `approach_m × u`. The end is target XY plus offset XY minus `stop_m × u`. The working height is object Z plus offset Z.
3. Set the top height to the greater of current site Z and working height plus `lift_m`. For `over`, the first waypoint is directly above the current site. For `flank`, use the behind point plus `approach_m` along the perpendicular on the current tool's side. On the centerline choose `[-u_y,u_x]`.
4. Visit the behind point at top height, descend to working height, and translate to the end at working height. These are points two through four. Round coordinates to six fractional digits of a millimetre, ties to even.
5. Advertise `batch="alone"`. Reject a mixed or parallel stroke with `BATCH`. The operator can inspect the new object position and issue a new request with a fresh ID. A stroke contains no retry, friction estimate or success checker.

## Measure obstruction independently of closure

Choose `contact_arm/0.2` for an arm that can report the physical separation of two jaws. Keep `curl_pct` for a requested position. Closing to 100% against a block can correctly miss that position. Use `clamp()` for a different measurable effect.

```rclc
tool.gripper.curl_pct(0)
tool.approach(block)
tool.gripper.clamp()
```

This example ends after closing. Read the new image, jaw gap and object position before deciding to lift. For example, `tool.move_mm(up,100)` requests 100 mm of tool motion. Verify the object moved too. A jammed linkage can meet a gap criterion. The [Fetch study](../integrations/rua/contact/PROTOCOL.md) checks actual object contact, lift and final hold or release separately.

- Use a node with `role="gripper"` and `state.gap_m`. Advertise `clamp` with locks, duration bounds, `min_gap_m`, `max_gap_m`, `max_drift_m` and `settle_ms`. Require `0 < min_gap_m < max_gap_m` and `0 ≤ max_drift_m < max_gap_m − min_gap_m`. The settling interval must be positive, on the tick grid and no longer than `min_ms`.
- Core `tool.gripper.clamp(200ms)` commands closure in place under local device limits. Maintain the closing request until another jaw command or a local stop. The adapter owns the control loop and constraints. The action must end at the group boundary. The reference adapter never commands lift or transport on its own.
- Return one gap at onset and one at the end of every tick. All values must be finite and nonnegative. The first and last must match measured `gap_m` in the corresponding trees. The [adapter](../rcl/adapter.py) records `gap_samples_m` and computes the longest final suffix whose samples are within both gap limits and whose **entire range** is at most the drift limit. With `k` samples the duration is `max(0,k−1) × tick_ms`.
- Report `unit="ms"`, goal `settle_ms`, actual stable duration, error `max(0,goal−actual)` and zero tolerance. A short interval stops the batch with `OUT_OF_TOLERANCE`. Missing or inconsistent feedback disables the session with `FEEDBACK_LOST`.

## Measure travel at the body

Bind `mobile/0.2`. The `body` node owns the `body` lock. Expose its measured `scene.sites.body.position_m` equal to `scene.body_origin_m`. The reference is the pelvis for a humanoid. A wheeled base could use its localized chassis center. The adapter selects the local controller. The profile supplies no route planner.

```rclc
body.go(a)
```

For a named waypoint require `role="target"`. Resolve XY from the point at group start. A literal `body.go_mm(3000,0)` uses fixed world millimetres. Core forms are `body.go(a,6000ms)` and `body.go(3m,0m,world,6000ms)`. Compile to either `ref` or `xy_m` and require a `world` frame, two-element `low_xy_m` and `high_xy_m` bounds and positive `tolerance_m`. Reject any endpoint outside the advertised rectangle. Validate local feasibility separately.

Report actual world XY at group end. It must equal `scene.body_origin_m[:2]` in the refreshed tree. Use Euclidean distance in metres. This verifies position only. Heading, height, wall contact, route completion and stopping stability require separate measurements. In the [Maze driver](../integrations/rua/navigation/maze.py) the local motion policy follows a hand target adjusted using base position, velocity and measured hand offset. The caller chooses each destination.

## Run through MCP

Install the [local operator](../integrations/rua/README.md) and whichever simulator you need. Run from the repository root. The first invocation only checks a proposed batch. `--execute` allows simulated motion. Choose a new output directory per run. Add `--model /path/to/pinned/checkpoint` to use a local copy. [Model hashes](../integrations/rua/contact/operator.sha256) identify the tested files.

```bash
bash scripts/setup-sim.sh
bash scripts/setup-rua.sh --model
bash scripts/setup-contact.sh
.venv/bin/python -m examples.contact --task push --seed 9004 "Push box to goal with the left hand."
.venv/bin/python -m examples.contact --task fetch-pick --seed 9701 --execute --out runs/pick-demo "Pick up block, bring it to goal, put it down and release it."
.venv/bin/python -m examples.contact --task maze --seed 11006 --execute --out runs/maze-demo "Visit blue, red and yellow in that order. Avoid walls. Stay at the last marker until time expires."
```

The [client](../examples/contact.py) records the exact generated text, observations, camera hashes, previews and receipts. It can stop on a rejection, depleted call budget or episode boundary. Inspect the final observation for your own instruction. The separate studies run dedicated scoring and replay. For an existing MCP client, use [scripts/rcl-mcp](../scripts/rcl-mcp) with `maze --seed 11006`, `fetch-pick --seed 9701`, `fetch-push --seed 9701` or `fetch-slide --seed 9701`. The standard humanoid server supports `--task push --camera --sweep-calibration examples/sim/sweep-h1hand.json`. All examples run locally in simulation.

For large HumanoidBench replays use the [simulation pool](../integrations/rua/sim_pool.py) and open at most one environment per job. In the pinned Linux setup, repeatedly creating H1Hand environments retained native mesh file descriptors after close. The pool periodically replaces workers, with shorter lifetimes for lower file limits. This leaves the underlying simulator and physics checks unchanged.

## A route spans several observations

A RUA client can offer `body.route(b,c,a)` when the observed `mobile/0.2` device has an enabled `body.go` and the client implements [route planning](../rcl/route.py). The letters must come from the camera and the current tree. They are examples here. This standalone client form accepts two to eight unquoted target IDs in travel order. The server continues to accept ordinary compact calls. A client without route support can send the legs one at a time.

1. Call `prepare(raw, tree)`. The planner checks every ID, target role, XY limit and duration before any motion. It uses the current default `go` time for each leg. Reject the whole plan if its total exceeds the remaining clock or the client's available dispatch slots.
2. Use `plan.next_call(tree, receipts)` to obtain the next ordinary compact call. Preview, check and run each one with its current snapshot, a separate request ID and the normal batch limit. Retry a transport error only with the exact same request. Record the receipt, re-observe and check the updated snapshot before continuing.
3. Stop at the first error, change of device constraints or registered targets, stale stamp, clock mismatch or missed arrival. Completed travel remains in effect. Ask RUA to replan from the new camera and tree. The host supplies no route order, fallback movements or automatic hold.

The example below previews a local route through [MCP](../examples/route_client.py). Add `--execute` to step this simulator.

```bash
.venv/bin/python -m examples.contact --task maze --seed 11107 --route "Walk to the blue, red and yellow markers in order. Stay at the last until time expires."
```

The optional `--route-hold` client additionally offers `body.route_hold(b,c,a)`. Pass `allow_hold=True` to `prepare` only when offering this form. It requests one explicit final `wait_ms(N)` after the last **verified** arrival. `N` is the initial finite deadline minus all travel durations and must fit one ordinary batch of 1–10,000 ms on the device clock. In the 20-second Maze example the preview lists three 6-second movements and a 2-second wait. The client reserves four slots. A failed arrival prevents the wait. Its receipt verifies elapsed time only. The application still has to check whether the robot stayed within the finish radius.

## Pick and place

An optional `handling` field on a `contact_arm/0.2` tool combines existing operations. Each call occupies a separate batch. For example, after a successful `tool.pick(block)`, reobserve the block, aperture and tool center. If carrying the correct load, `tool.place(goal)` moves to a release point. Use `tool.reach(goal)` to keep holding at a raised goal.

```json
{
  "gripper": "tool.gripper",
  "lift_mm": 100,
  "delivery": "approach",
  "retreat_mm": 100,
  "capture_m": 0.022
}
```

- The adapter must provide the measured world tool center, vertical `move`, `path.approach`, a descendant gripper with a measured gap, `curl` capable of fully opening, and `clamp`. A direct delivery also needs `reach`. Only offer this option when body up is aligned with world up and all constituent actions are enabled. Calibrate lift and retreat in whole millimeters. Calibrate the distance from tool center to carried object center in meters.
- With the aperture outside the calibrated clamp interval, `pick(object)` opens fully, approaches from above, clamps and lifts. A stalled jaw without a unique nearby object disables both sequences. When the aperture lies inside the interval and exactly one object center is within `capture_m` of the tool center, `place(target)` is available. It uses the configured `reach` or `approach`, opens, and retreats up by `retreat_mm` if positive. An application must independently check load identity, support, clearance and safe release. A nearby object can slip, and an obstruction can stall the jaws.
- A catalog `sequence` entry lists Core `steps` in order, the union of locks, `batch="alone"`, `timing="fixed"` and the total duration. There is no new Core opcode. The [compiler](../rcl/handling.py) expands the operations before checking clocks, roles and workspace. A failed check dispatches nothing. A failed measurement stops before the next operation. Earlier motion remains in effect. Never infer a grasp or a completed task from motion success alone.

The short Fetch variant uses `delivery="reach"` and `retreat_mm=0`. It spends 1,240 ms picking and 680 ms delivering within a 2,000 ms episode. The [two-cube testbed](../integrations/rua/tabletop/PROTOCOL.md) uses the longer delivery above. These device timings are specific to the simulators.

## Select a hand for humanoid Push

HumanoidBench also provides a two-hand reaching policy. The optional [H1Hand](../examples/sim/hands-h1hand.json) and [H1](../examples/sim/hands-h1.json) profiles expose reach, translation and an individual sweep on each hand. Both use the `body` lock. The selected hand follows the path while the other requests a fixed world point. Its positive Y coordinate is mirrored for the right side. The same physical arm supplies each via measurement and its final report. The episode logs left and right contact counts and their union in control ticks.

```bash
.venv/bin/python -m rcl.sim check examples/sim/right-sweep.rclc --task push --robot h1hand --seed 9000 --syntax compact/0.4 --two-hands examples/sim/hands-h1hand.json --preview
scripts/rcl-mcp --task push --robot h1hand --seed 9000 --two-hands examples/sim/hands-h1hand.json --camera
```

Replace `check` by `run` and remove `--preview` to try the command locally. The single-hand and two-hand calibration files bind different controllers. The loader rejects a controller or robot mismatch. The [search](../integrations/rua/contact/hands_calibration.py) and [parking comparison](../integrations/rua/contact/parking.py) use fixed RCL programs. Their scores measure device behavior only.

## Transfer a load across observations

The experimental [transfer client](../rcl/transfer.py) lets RUA write one to three ordered pairs in a single line. For example, `tool.transfer(a,spare,b,home_a,a,home_b)` explicitly moves a to the spare pad, then b to a's old position, then a to b's old position. The device receives six ordinary compact requests. RUA chooses the IDs and order. There is no new Core instruction, automatic hand selection, loop, background move or implicit wait.

- Enable only for a calibrated handling tool on a finite clock. Use `prepare(source, tree, slots=remaining)` from `rcl.transfer`. Check every ID, role and current geometric expansion and reserve the full time and two slots per pair before any movement. Each ID is a bare name, or a double-quoted name on devices with `quoted_names`. The client rejects nested commands, incomplete pairs and additional lines. `plan.preview()` gives the ordered legs, durations and total. This static preview cannot predict subsequent observations or device preflight.
- Use `plan.next_call(tree)` to get exactly one source, then check and run it with a fresh snapshot and request ID. Reobserve and replace the cursor with `plan.advance(tree, receipt, after)`. Finish when the next call is `None`. The [MCP example](../examples/transfer_client.py) uses `dispatch`, which yields check, run and observe in this order and verifies request IDs. The application owns its connection. Stop if a reply is missing.
- At each leg, refuse a destination with another object center within `capture_m`. Resolve a stacking landmark again when its pair starts. Within a single leg, target drift beyond `capture_m` stops the plan. Require matching device capabilities, clock, snapshots, expanded actions and successful reports including path and clamp samples. After pick require the named load alone near obstructed jaws and measured rise of at least half the calibrated lift. After place require the jaws open within curl tolerance and wider than the clamp interval, and the object center within `capture_m` of the requested position. These are observation checks. They cannot certify contact, support, collision clearance or task completion.
- A later failure leaves earlier effects in place. Never infer a new destination, resume a stale plan, undo a release or dispatch a fallback. Give RUA the actual result and current view. Check the task outcome separately.

The [two-cube experiments](../integrations/rua/tabletop/PROTOCOL.md) use the same local simulator in three presentations. Choose `--transfer separate` for individual picks and releases, `--transfer pair` for one pair per decision, or `--transfer plan` for up to three. The default previews the plan and checks the first available leg. Add `--execute` to run this simulation.

```bash
.venv/bin/python -m examples.contact --task table-swap --seed 12864 --transfer plan "Swap the two cubes. Start with the blue cube. Release it on spare before moving the other cube. Finish open and clear."
```

## Write multiple guarded lines

The opt-in [handling script](../rcl/script.py) is a RUA client format. It submits only ordinary single-stage compact batches to the robot. The following example uses the latest `top_a` position after placing a on the base.

```text
tool.pick(a)
tool.place(a,base)
wait_ms(400)
tool.transfer(b,top_a)
wait_remaining()
```

Write up to three ordered pairs on one tool. A pair is either `pick(object)` immediately followed by `place(target)` or `place(object,target)` on the same tool, or an explicit `transfer` pair. An explicit object in `place` must match the preceding pick. The object is checked again after pickup. The two-argument spelling belongs to the client script only. A single `transfer` line can contain multiple pairs. Use at most one wait after each completed pair. Write `wait_remaining()` only at the end, or alone, to request the exact remaining duration, which must be positive and fit one ordinary wait. Count every pick, place and wait against the dispatch budget. A literal `wait_ms` is never shortened.

Use `rcl.script.prepare` for a static preview, and `rcl.script.dispatch` to execute via check, run and reobserve. Reject the entire source if any line, bound, pairing, clock grid or current geometric expansion is invalid. The driver still preflights each subsequent step separately on fresh data. A failure stops all further dispatches, including any final wait. Standalone compact source retains its normal behavior. The extra syntax is enabled only by the experiment's `--transfer lines`, `--transfer stages` and `--transfer moves` clients. Only the last two explain it to the operator.

## Targets attached to other objects

A world-space target may include `"anchor":{"object":"a","offset_m":[0,0,0.05]}`. Its `position_m` must equal the referenced object's measured center plus that offset in world axes, to within one micrometre. Only targets may have anchors. Parents must exist and have role `object`. Reject dangling references, chains and inconsistent geometry. The driver recomputes the target on every observation. Fixed positions such as the original location of a cube have no anchor.

RUA can request `tool.transfer(a,base,b,top_a)` when `top_a` is anchored above a. A plan to put b on `top_b` when that target follows b fails with `SELF_REFERENCE` before any dispatch, even if the invalid pair appears last. A single `place` checks the same rule on its measured load. Names never establish a dependency by themselves. A host without this metadata keeps the existing drift and postcondition checks.

## Select an observed object or the top of a stack

For the optional [reference client](../rcl/references.py), a scene entry can carry `tags`, an array of 1–16 distinct identifiers of at most 48 characters each. Publish only measured or registered attributes. Omit uncertain tags. A tag is descriptive and never grants a capability. Preserve the stable ID when a load moves. Reobserve on a changed registration.

- In a transfer line, `on(a)` denotes the unique registered target anchored directly above a, with zero X/Y offset and positive Z offset. This lookup only resolves a point. Whether a surface will support the object is a separate question.
- With tag selection enabled, `@red` in an object position selects the unique red object. In a target position it selects the unique red target. `on(@red)` first resolves the object. Zero matches fail with `NO_REFERENCE` and multiple matches with `AMBIGUOUS`. Invalid roles and self-reference fail before motion. The operator must supply every pair and the order.
- Use `rcl.references.bind(source, tree, tags=True)` to inspect the literal IDs. `dispatch` binds on the current snapshot and delegates the resulting handling script. Record the original source, bound script, checks and receipts. A change to any registered tag set or anchor during the plan stops it. Never retarget to a new match during a move.

For example, if red is a unique object, blue is a different one, and the driver publishes a point on red and a fixed `base`, the following plan puts blue on red.

```text
tool.transfer(@red,base,@blue,on(@red))
wait_remaining()
```

The [simulation adapter](../integrations/rua/tabletop/registration.py) measures a 21 × 21 patch of the same reset image seen by RUA around each registered ID. It gives a primary color tag only when a strict majority of the pixels favor the channel by at least 80/255 over both others. This example assumes persistent ID tracking and fixed surface colors throughout the episode. The `linked` guide offers `on`. `attributes` also displays the tags. `aliases` lets RUA use selectors.

```bash
.venv/bin/python -m examples.contact --task table-stack --seed 12832 --transfer aliases "Stack both cubes on the white base, red first. Finish open and clear."
```

## Follow changing signs

Some tasks refer to a **place**, others to a **sign** that may move to a different place. Choose which to track explicitly.

| Source written by RUA | Binding | After a sign moves to another location |
| --- | --- | --- |
| `body.route(b,a,e)` | Literal IDs in one snapshot | Stop if any referenced landmark changes, including its registered tags |
| `body.visit(@red,@pink,@blue)` | Resolve a unique target at the start of each leg | Continue to the current match on a **future** leg. Stop if the **active** tag changes identity during a leg |

The optional [visit client](../rcl/visit.py) requires one to eight `@tag` selectors, enabled `body.go`, a finite remaining time and at least one dispatch slot per requested visit. No inferred wait. On entry check all selectors, roles, limits and times. For every tag require a unique target, ignoring tags on loads. The check returns `initial_calls` for inspection and `binding="per_leg"`. Only the next dispatch is bound. A letter alone is invalid in this form.

Use `visit.prepare(source, tree, slots=N)` for a preview or `visit.dispatch` with [the ordinary MCP loop](../examples/route_client.py). The client checks, runs and observes one `body.go(id)` per leg, saving the original selector and literal call. It accepts only a matching receipt, fresh snapshot, unchanged base capabilities, unchanged target geometry, correct clock advance and measured arrival. Target IDs and their coordinates must remain fixed throughout. Only a later tag lookup may point elsewhere. A missing or ambiguous match interrupts the plan. Already completed movement remains in effect. No replanning during an active movement, obstacle avoidance or hardware safety guarantee.

The [junction simulator](../integrations/rua/navigation/junction.py) changes the lights at 12 s. In variant 1 below, blue moves from `e` to `d`. Each registered ID has eight samples on a ring in the current camera frame. At least six must agree before the driver publishes a color. Use `--variant 0` to keep all colors fixed or `--variant 2` for the third exit. The second command shows how to select the [reviewed Fetch menu](../integrations/rua/contact/refinement.py) on the stock arm. Both commands only preview. Add `--execute` to allow the model to move in simulation. An instruction never guarantees a specific response.

```bash
.venv/bin/python -m examples.contact --task junction --seed 30000 --variant 1 "Walk to the red, then the pink, then the blue sign in order. Allow 6 s per leg. The signs may change color at 12 s. Use the color visible then for the last leg. Avoid the walls. Stay at the last sign until time expires."
.venv/bin/python -m examples.contact --task fetch-pick --seed 16002 --reviewed "Pick up block and bring it to goal."
```

## Preview the effect of several placements

`rcl.projection.project(source, tree, slots=9, tags=False)` inspects a [complete handling script](../rcl/projection.py) without invoking a robot. It applies the same reference, timing and handling checks as the script. It then moves a copy of each object point to the requested destination. A target with an `anchor` follows the updated position of its parent. All other points stay fixed.

Each move records `from_m`, `to_m` and `near_before`. `already_near` flags a destination within the device's capture radius of the current load. Regrasping in place can be deliberate, so this is advisory. A later occupied destination lists `occupied_by` and leaves `projected_m` unset (`null`). The ordinary first-pick check still rejects an occupied first target. On completion `projected_m` contains the hypothetical object coordinates in metres. The result assumes perfect release and no uncommanded motion. It cannot establish support, stability or collision clearance. It grants no permission to move and never changes the submitted source or observation.

In the [review example](../integrations/rua/tabletop/drafts.py), `--transfer reread` shows the model its own unexecuted draft. `--transfer project` adds the projection. Both charge one slot for the draft. Only a subsequent, complete model response can move the arm, and only with `--execute`. The example below stops after the first preview.

```bash
.venv/bin/python -m examples.contact --task table-swap --seed 12864 --transfer project "Exchange the two cubes. Start with red. Put it on spare and release before moving the other cube. Finish with jaws open, clear of both cubes."
```

### Inspect the last release of each load

At the opening observation of the two-cube table, a swap needs three transfers. The temporary pad is absent from the final two releases.

```python
from rcl import projection

source = "tool.transfer(a,base,b,home_a,a,home_b)\nwait_remaining()"
view = projection.final_releases(source, tree, slots=7)
assert view["first_pick"] == "a" and view["transfers"] == 3
assert [(s["pair"], s["load"], s["to"]) for s in view["releases"]] == [
    (1, "b", "home_a"), (2, "a", "home_b")
]
assert view["no_transfer_for"] == []
```

`final_releases` is a read-only client query with the same `slots` and `tags` options as `project`. It checks the complete projection, including later obstructions. A failure raises `RCLError`. The returned `snapshot` and literal `bound` script identify the plan. Recompute after any observation change.

- `transfers` counts every pair, including repeated loads. `pair` starts at zero and ignores waits. The list is ordered by the last transfer of each load. A wait alone has `first_pick` set to `None` and no releases.
- `no_transfer_for` lists object IDs the program does not pick. Contact can still move them. A valid one-pair program can leave a larger request incomplete. Never infer another pair.
- `shared_tags` lists exact labels shared by the load and its target, in sorted order. Fixed targets also carry `at_start_of` with every exactly coincident opening center. A vertical anchor has `above` and `dz_m`. Other anchors carry `anchor` and `offset_m`. For either kind, `anchor_shift_m` measures the projected displacement of the target between release and the end. Even zero displacement cannot establish stable support.

The [release audit](../results/rua/tabletop/releases.csv) compares the view with ordered dispatch receipts. Of 3,072 recorded first proposals, 919 were already rejected. All 2,153 accepted scripts matched their receipts. Of those, 29 omitted a load and 44 moved a load more than once. In 964 programs the final destination IDs matched the reference. Of these, 52 picked the wrong load first and failed. Keep the order check and the independent motion score. Reproduce with `python3 -m integrations.rua.tabletop.expectation_audit --releases --check`.

### Check the intended final placements

Keep a placement request separate from the program proposed to achieve it. The optional [expectation client](../rcl/expect.py) can reject a partial exchange before sending the first pick.

```python
from rcl import expect

goal = "tool.expect(a,home_b,b,home_a)"
proposal = "tool.transfer(a,base,b,home_a,a,home_b)\nwait_remaining()"
effect = expect.preview(goal, proposal, tree, slots=7)
requests = expect.dispatch(goal, proposal, tree, 7, "exchange")
```

Supply one to three distinct `object,target` pairs on the same handling tool. Resolve IDs against the starting tree. Use `tags=True` for unambiguous `@tag` references. An `on(x)` target follows its anchor. The declaration stays in the client. It costs no action slot and grants no authority. The program still needs the normal dispatch loop and receipts. Keep the caller's goal fixed across revisions and discard it when the instruction or starting observation changes.

Removing `a,home_b` from the program leaves a on the temporary pad. `PROJECTED_GOAL` reports the first unmet pair before any request. After successful execution the client checks all declared pairs in the last observation, including after a wait. Each object must be alone within the tool's capture radius of its destination. A final mismatch reports `failed` with `GOAL` and preserves the executed legs. An incompatible device or shifted fixed destination can instead report `STALE`. The client never synthesizes a missing transfer, undoes motion or repeats a failed request.

The [retrospective audit](../results/rua/tabletop/expectations.csv) supplies **known correct destinations** to proposals from the [shared table](../results/rua/tabletop/shared.csv). Of 960 initial proposals, 80 already failed preflight. The additional check would reject 588 of 880 accepted proposals and preserve all 278 clean passes. Another 14 met the final placements but failed the full task. Placements cannot establish the requested order, grasp history or stability. This check gives no new agent credit. Reproduce with `python3 -m integrations.rua.tabletop.expectation_audit --check`.

### Require a particular first pickup

When pickup priority matters, add one `expect_first` line after the placements. The order of the final pairs still has no timing meaning.

```python
goal = "tool.expect(a,home_b,b,home_a)\ntool.expect_first(@red)"
effect = expect.preview(goal, proposal, tree, slots=7, tags=True)
requests = expect.dispatch(goal, proposal, tree, 7, "exchange", tags=True)
```

Declare one object on the same tool. The client binds the ID or tag once against the starting observation. An absent or ambiguous tag is an error. Do not guess an ID from the order of scene points. After checking the projected placements the client rejects a different first pickup, including no pickup, with `FIRST_PICK`. It never reorders transfers. Record the declaration with the proposed script. The check concerns commanded order. It cannot verify physical contact, later pickup order or how a load passed through intermediate points.

In [3,072 historical first replies](../results/rua/tabletop/pickups.csv), 919 already failed preflight. With **reference answers supplied by the auditor**, final placements ruled out 1,189 more and the first pickup ruled out a further 52. The original 912 clean first replies still passed. All 52 extra refusals came from grayscale controls with color tags withheld. No extra refusal occurred under ordinary color registration. The auditor knew the requested object ID, which the operator might not be able to recover in grayscale. This is a contract check only. Reproduce with `python3 -m integrations.rua.tabletop.expectation_audit --pickups --check`.

### Require an exact pickup order

Use `tool.expect_pickups(...)` alone, or on the line after `tool.expect(...)` in place of `expect_first`. List zero to three object IDs or unique tags, including repetitions. Waiting adds no pickup. An empty order requires a program with no pickups. No wait is inserted.

```python
from rcl import expect, resume

order = "tool.expect_pickups(a,b,a)"
goal = "tool.expect(a,home_b,b,home_a)\n" + order
proposal = "tool.transfer(a,spare,b,home_a,a,home_b)\nwait_remaining()"
view = expect.preview(goal, proposal, tree, slots=7)
assert view["pickups"] == ["a", "b", "a"]
```

At a later decision, use the release observation and verified opening context.

```python
keep = dict(context, pickups="tool.expect_pickups()")
options = resume.offer(released, slots, **keep)
assert all(option.call == "wait_remaining()" for option in options)
```

A script mismatch returns `PICKUP_ORDER` with the resolved `expected` and `actual` lists before any transport call. The order checks only the planned loads. Use `expect` as well if a destination matters. Inspect separate receipts and observations for contact, displacement and completion. On an interrupted program, `pickups` still describes the checked plan.

For a [continuation](../rcl/resume.py), the order covers only movements after the confirmed release. Retain the same `pickups` argument for presentation and `resume.dispatch`. Only calls from the original offer can remain. A different choice returns `NO_CHOICE` even if it was previously available. An empty offer means stop planning this suffix. The original observation, device checks and slot budget still apply. Use the original menu's tag setting.

```bash
.venv/bin/python -m examples.contact \
  'Move the blue cube onto the white base. Release and retreat.' \
  --task table-shared --seed 63104 --transfer delivery --model "$MODEL" \
  --after-release 'Leave both objects where they are.' \
  --after-pickups 'tool.expect_pickups()' --execute
```

The optional CLI constraint comes from the caller. Syntax is checked before opening the scene. The initial model input stays unchanged. At release the client resolves the IDs, limits the displayed calls and checks the answer again. If lookup fails or no option matches, it returns `continuation_error` after the opening delivery. This client check cannot grant or withdraw control. Use [owner withdrawal](ADAPTER.md#withdrawing-control) to block all new groups, including waits.

### Check the pickup column

Development program 12858 placed b on a and then tried to lift a from underneath it. Both cubes rose in the gripper. A tool with a top-down approach can now declare `"pickup_column": {"radius_m": 0.04, "height_m": 0.125}` inside `handling`. These dimensions are simulation-specific. Calibrate both positive distances in the scene frame on each device. Omit the field if this geometric assumption is inappropriate.

- For `pick(x)` the [handling compiler](../rcl/handling.py) checks every other measured `object` center. It blocks the pick if the horizontal distance from x is at most the radius and the difference in Z is between zero and the height, inclusive. Targets never block a pick. `BLOCKED` identifies `target` and sorted `blocked_by` IDs. Reobserve before retrying. `pickup_access(tree, node)` returns the map by object ID, or `None` when uninstrumented.
- The optional [projection client](../rcl/projection.py) can also check later pairs before issuing any check or run. `dispatch(source, tree, slots, request)` accepts the same literal handling programs as `rcl.script`. `PROJECTED_BLOCKED` describes a pickup and `PROJECTED_OCCUPIED` a destination. `pair` starts at zero. A conflict returns no executed legs. Otherwise each leg still gets its usual measured checks. A conflict first discovered during execution leaves earlier work in effect.
- This uses registered center points and assumed perfect placements. It can miss other collisions, or reject a motion that would have worked. It does not protect raw motor commands. Apply the robot's independent motion limits and collision checks.

In the tabletop example, `--transfer column` adds the measured guard, `preflight` adds projection, and `access` also explains the observed `blocked_by` map. For a separate MCP host use `--menu --pickup-column` on a tabletop task.

```bash
.venv/bin/python -m examples.contact --task table-stack --seed 12858 --transfer access "Stack the cubes on base, starting with red on the bottom. Finish open and clear."
```

### Which arguments can RUA write?

For tag references, `rcl.references.selectors(tree, role)` returns a sorted mapping from exact `@tag` spellings to IDs. It excludes ambiguous matches within `object` or `target`. The same spelling can unambiguously name a load and a destination in different argument positions. This mapping belongs to the current observation.

When an instruction names a specific color, preserve that requirement before checking the camera. Use `tag_status` to explain a requested selector even when it is missing from `selectors`.

```python
from rcl import references

wanted = ["@red", "@blue"]
objects = references.tag_status(tree, "object", wanted)
targets = references.tag_status(tree, "target", wanted)
```

Pass a list or tuple of exact `@tag` spellings. The result has one entry per distinct tag, in first-seen order. For example, if only the blue cube has a color and both pads have colors, `objects["@red"]` is `{"status":"NO_REFERENCE"}`. A red pad can give `targets["@red"]` equal to `{"status":"UNIQUE","target":"pad_r"}`. Two blue cubes yield `{"status":"AMBIGUOUS"}` for the blue object. Only a unique match includes an `object` or `target` ID.

Lookup issues no command. Refresh it on each new observation. Keep the requested tag in `expect_first` and check the complete plan before dispatch. When required evidence is missing or ambiguous, report that condition. If the request allows waiting, offer it separately on devices with a finite clock. Require a measured wait receipt before counting a wait. A rejected pickup alone shows only that the pickup was refused.

For changing signs, `rcl.visit.options(tree, slots=6)` returns `tokens`, `max_tags` and `ms_per_tag`. Its vocabulary lists only uniquely resolved, currently valid target arguments. It suggests no order. With no remaining leg or no eligible tags it lists no tokens and reports zero capacity. Call `prepare` on the actual program and check each new observation during travel.

Use `--sign-guide tokens` to add this vocabulary, or `--sign-guide scoped` to show it without repeating the ID map. `--heading` applies the separately calibrated movement correction on this simulated junction.

```bash
.venv/bin/python -m examples.contact --task junction --seed 30240 --variant 1 --sign-guide scoped --heading "Walk to pink, yellow, then blue. Follow the current lights and stay at the end."
```

### Select one action from the current observation

A [client menu](../rcl/selection.py) can expose a small set of fully specified actions for one turn. Use `rcl.selection.transfers(tree, "tool", slots=remaining)`. Keep this object with the outstanding request. Show `offered.rows()` to the agent. A row has a positive `id` and the exact `source` it names. For example, if row 2 lists `tool.transfer(b,spare)`, the agent can answer `select(2)`. The ID has no meaning in another observation.

- Generate all currently admissible single transfers between distinct positions, followed by `wait_remaining()` if the wait is possible. Scan object IDs, then target IDs, in lexical order. Exclude destinations within `capture_m` of the load and use the normal transfer checks, including declared pickup guards. An in-place grasp may still be useful and remains available separately. Refuse a menu larger than 128 rows. When no row is available, stop or request another interface.
- `offered.bind(answer, tree, slots=remaining)` returns the selected row number and source. `offered.dispatch(answer, tree, remaining, request_id)` rechecks the original observation, slots and rows before yielding ordinary check, run and observe requests. Reject missing, malformed or out-of-range selections. A changed observation or budget is `STALE`. An answer only authorizes the offered operation. Keep the raw answer, selected row, bound source and receipts. A transfer consumes two ordinary dispatches. A wait consumes one. Discard the menu after the reply.
- The client cannot determine the user's goal. It never recommends a row. All device checks and measured postconditions still apply. The robot does not accept `select` as a standalone device command.

The tabletop example offers `--transfer literal` for an exact source, `indexed` for a row number or `reverse` for numbered rows in reverse order. The same color observations, geometric relations and row filtering apply to all three.

```bash
.venv/bin/python -m examples.contact --task table-swap --seed 12870 --transfer indexed "Swap the cubes, starting with red. Release the first cube on spare before moving the other."
```

### Recall a past measurement

A controller may need to read a cue before it disappears. The [observation history](../rcl/memory.py) belongs to one client and one episode. A note captures only tags measured on that observation. It grants no action permission, reserves no resource and cannot resolve a current tag reference.

- Use `memory.scan(tree)` to copy the visible point IDs, roles and tags from a validated tree. Empty scans count. `memory.recall(readings, tree, window=8)` returns up to eight scans in time order, including their snapshot, tick and `age_ms`. A window of one retains the previous scan even if all lights were off. A window of zero returns no history.
- A client with a registered camera can record `memory.channels(tree, {"left": "red", "right": None}, rgb=digest)` alongside point scans. It copies up to 32 categorical sensor values with the frame digest. Use `None` for unknowns. Keep the original pixels or the measurement evidence for verification. A digest by itself cannot establish the truth of a label. These channels are not addressable motion targets.
- For manual recording, explicitly offer `remember(id)` as a standalone client line. Call `memory.scan(tree, source=answer)`. An unknown point returns `NO_REFERENCE` and an untagged point returns `NO_TAG`. On success, append the reading, record `remembered`, and consume one operator decision. No device check, motion, wait or clock advancement occurs. The next physical operation requires the usual current observation and checks.
- Discard all readings on reset, disconnect or change of identity. Recall checks device, profile, frame, clock resolution and timestamp ordering. These checks cannot distinguish every restart of the same device. Keep old measurements explicitly separate from current facts. For a changed landmark, reobserve before deciding where to go.

In the cue simulation, `--memory current` exposes only current tags, `recent` adds the previous scan, `journal` includes up to eight recent scans, and `remember` leaves recording to RUA. The initial cue goes dark after departure. Three exit lights become visible at 12 s.

With a journal, `--memory attend` adds a reminder to distinguish past locations from current tags when lamps become visible again. `lit` and `tagged` instead show past measurements separately from the current list of actions. They offer one `body.go(id)` or `body.visit(@tag)` per currently unique visible tag. Both use the same ID order. The list is derived exclusively from the new observation. The operator chooses a row or waits. Recheck the selected reference and budget at dispatch.

```bash
.venv/bin/python -m examples.contact --task cue --seed 35400 --variant 0 --memory remember "Remember the lamp at e. Walk to e, then a. Choose the exit matching the initial lamp and stay until time runs out."
```

### Reuse a measured load order

A [routine](../rcl/routine.py) is a short client expression for a sequence of transfers. The operator still specifies the tool, distinct objects and **every destination in order**.

```rclc
tool.routine(xyx,a,b,spare,home_a,home_b)
wait_remaining()
```

Here `x` refers to the first object argument and `y` to the second. The expansion is `a → spare`, `b → home_a` and `a → home_b`. Each transfer requires a measured pickup and release. The last wait is explicit.

1. On a checked script, `routine.extract(source, tree)` returns the sequence of object variables, distinct object IDs and targets. Check the actual receipts and task outcome separately before adding an order to a client library. Never reuse coordinates, device IDs or old permissions.
2. Offer only supported orders. Each contains one to three letters from `xyz`, assigned in order of first use. Only `x` can come first. Reusing a variable picks up the same measured object again. Different variables require distinct object IDs. Give one target per letter. A target can be a literal or `on(object)`.
3. Call `routine.bind(source, tree, allowed=("xy", "xyx"))` to inspect the expanded script. `routine.dispatch` checks the expanded plan, time, projected conflicts, fresh measurements and every receipt. It accepts one routine and an optional final wait or a wait alone. An unsupported order, missing argument, unknown reference or ambiguous anchor stops before any movement. The client never chooses an omitted destination.

Use `--transfer checked` for projected checks, `examples` for anonymized examples of successful RUA runs, and `routine` for their reusable load orders. RUA gets the same examples for every task. The device still receives ordinary RCL.

```bash
.venv/bin/python -m examples.contact --task table-swap --seed 12870 --transfer routine "Swap the cubes, starting with red. Set down and release the first on spare. Finish open and clear."
```

## Measure a press and release

The optional `press` operation targets a registered switch, such as a spring-return lever. Use the instrument reading to measure how long the switch stayed active. A hand reaching the expected point alone cannot establish a press. This development extension requires a scene and a tool with its own measured site. Omit the operation on devices without switch feedback.

```rclc
left.hand.press_ms(lever,400)
left.hand.press_ms(lever,1000)
```

In the sample fixture the overhead is 2,700 ms per action. The two groups occupy 6,800 ms. Their fully expanded form is

```rcl
rcl("humanoid/0.2").left.hand.press(lever,400ms,3100ms).left.hand.press(lever,1000ms,3700ms)
```

- **Discover.** The node lists distinct switch IDs in `actions.press.refs`. Each must have role `target` in the scene and a Boolean reading in `state.switches` keyed by ID. An active switch is disabled for another press. Recheck it before each group.
- **Budget.** Advertise between one and sixteen strictly increasing positive `holds_ms`. Their closed ±`tolerance_ms` windows must be disjoint and exclude zero. Timings use the device grid. Add `overhead_ms` to each hold to obtain an allowed total. Set `min_ms` and `max_ms` to the extremes and `default_ms` to one valid total. A compact menu shows `timing="by_hold"`, the default total, holds, overhead and refs. RUA supplies the hold. A core program supplies both durations. A press occupies a group by itself unless both tools opt into paired operation.
- **Record.** Return a Boolean reading at onset and after every tick in `Feedback.actuals`. The host cross-checks both ends against observations. Report the full `active_samples` in the receipt. The first high sample starts an interval. The first following low sample ends it. For a switch that remains high, count time only until the end of observation.
- **Verify.** Require an inactive start and end, exactly one high interval, its onset at or after `approach_ms`, its duration within the published tolerance of `hold_ms` and at least `settle_ms` of uninterrupted release at the end. Report the longest interval in milliseconds, zero if absent. The absolute duration error alone does not decide success. An extra pulse, early pulse or late release fails the group and stops the batch. Incomplete or inconsistent measurements trigger the existing feedback fault behavior.

The [fixture](../integrations/rua/switch/device.py) uses a 20 ms clock, 1,700 ms approach, 180 ms tolerance and 200 ms minimum release. A lever angle of 0.75 rad activates the switch and a return to 0.35 rad deactivates it. These thresholds and controller setpoints belong to this simulator. Real device implementers must define and validate their own sensor and motion limits.

### Optional contact evidence

A switch can change even when its intended actuator has no measured contact. If a second sensor can relate that actuator to that switch, publish `contact_window_ms` as `[before, after]` in the capability and catalog. Both values are nonnegative multiples of a tick. The first is at most `approach_ms`. The second is shorter than the shortest accepted high interval.

For that capability, each press returns a dictionary in place of the Boolean array in `Feedback.actuals`. Include aligned `active_samples` and `contact_samples`, each with one Boolean at onset and one at each tick end. A single activation must have at least one positive contact in the inclusive window around its rising edge. Exclude the initial sample and any sample from release onward. Include both arrays and `contact_verified` in the receipt. A complete trace with no qualifying contact fails the group. Missing or malformed traces disable the session with `FEEDBACK_LOST`. Leave the optional field absent if only the switch is measurable.

The monitored simulation uses `[100,20]`. H1’s final collision link is its forearm. H1Hand uses only the wrist and hand subtree. The station separately checks the minimum head height and maximum absolute door angle over every group. A breach aborts the batch at the group boundary and disables further presses in this episode. None of these signals identifies an intended sequence.

### Press two switches together

```rclc
parallel(left.tool.press_ms(a,480),right.tool.press_ms(c,480))
```

A shared start time establishes when the driver received a group. To establish what happened at the switches, both tools must advertise `contact_window_ms` and `pair_skew_ms` in their press capabilities and catalog. A zero skew requires the same sampled tick. Each limit is an integer multiple of the scene tick, from zero up to but excluding `holds_ms[0] - tolerance_ms`. The tighter limit applies. Omit the field on tools with independent, unsynchronized clocks.

1. Require exactly two single holds with distinct tools, independent locks, distinct released switches, equal hold times and equal total times. Check joint feasibility locally before dispatch. Reject the entire request if a pair cannot run. Never execute it as a sequence.
2. Return both aligned traces in source order from one clock. Include the onset sample and every tick through the end. Check each press separately, including contact. A failed member stops the batch even if the other succeeded. Missing feedback or an inconsistent scene clock triggers `FEEDBACK_LOST`.
3. For two otherwise successful presses, compare their **first high** ticks, then their **first low after activation** ticks. Both absolute differences in milliseconds must fit the limit. A miss marks both reports failed, returns `OUT_OF_TOLERANCE` and cancels subsequent groups. For example, a 4 ms clock and 16 ms limit allow a difference of four ticks on each edge. Five on either edge fails, even for two exact holds.
4. Use `receipt.verify_success` with the original observation to recheck the whole request. One report checked in isolation cannot establish timing between tools. The [independent X5 station](../integrations/rua/buttons/device.py) shows the driver side.

### Choose both switches from one menu

A client can offer `together(a,c,480)` or `then(a,c,480)` when it already has a list of permitted compact programs. The [client](../rcl/press_pair.py) checks two tools with one switch per tool and a common requested hold. Keep each switch ID bound to the same tool throughout the menu. The caller may also include an explicit wait. Each line must fit the observation and the usual limits.

```python
from rcl import press_pair
from rcl.compact import COMPACT

tree = host.observe()
a = "left.tool.press_ms(a,480)"
c = "right.tool.press_ms(c,480)"
menu = press_pair.offer(tree, [f"parallel({a},{c})", a+"."+c, c+"."+a, "wait_ms(2880)"])
menu.preflight(host)
labels = [name for name, _ in menu.choices]
source = menu.bind("then(c,a,480)", host.observe())
assert source == c+"."+a
assert host.check(tree["snapshot"], source, syntax=COMPACT)["status"] == "valid"
```

Pick a single response format. With `literal=True` only the corresponding full compact lines are accepted. Either format allows the two members of a simultaneous command in reverse order and returns the original checked command. Reversing a sequence needs a separate offer. The number is the hold **per switch**. With 2,400 ms of overhead per action, the example takes 2,880 ms together and 5,760 ms in sequence. The client neither authorizes a press nor retries on an invalid answer. Submit the bound source using the original snapshot and the ordinary RCL host. The shorter names do not exist on the wire.

### Resolve observed switch names on the client

Use [the registered station](../integrations/rua/buttons/device.py) with `Station(register=True)` only on a calibrated, fixed scene. The [reader](../integrations/rua/buttons/registration.py) samples four 41 × 41 regions in the same 640 × 400 head image sent to the operator. It counts red, blue, green and yellow votes before seeing a task. Each winner needs at least 250 votes and 90% of classified pixels in its own window. Uncertain observations stay unnamed. Never infer the last color from the others. This calibration is specific to these rails, lights and camera.

```python
menu.preflight(host)
names = menu.tagged(tree, ["@"+tree["scene"]["objects"][key]["tags"][0] for key in ("a", "c")])
available = [label for label, _ in names.choices]
source = names.bind(answer, host.observe())
```

The [client](../rcl/press_pair.py) resolves each tag against the current target objects. Supply one unique tag per offered switch. If the menu offers `together(@red,@blue,480)`, the reverse spelling identifies the same simultaneous press. `then` preserves order. Binding returns the original compact program, with the device IDs. A missing, repeated, ambiguous or stale binding stops selection. A tag alone never permits a press. Check the owner’s intent independently and reobserve if the scene changes. The station omits colors by default.

#### Keep a pair together in a template

For long lists, call `menu.templates(tree)` or `names.templates(tree)`. Each row contains a template and lists of allowed values. Pick **one row**, then one whole value per field. A pair such as `"@blue,@red"` is a single value, including the comma. Return the filled call through the same menu’s `bind` method. A literal wait has an empty field table.

```json
{"template":"then({pair},{hold_ms})","fields":{"pair":["@blue,@red","@green,@red"],"hold_ms":[320,480]}}
```

This row offers four calls. It never offers blue followed by green. The client only groups pairs with the same ordering rule and exactly the same allowed hold times. Expanding all rows recovers the original choices as a set. `reverse=True` reverses the rows and the lists inside them, preserving each pair. No new device syntax is needed.

#### Ask for a duration first

With short replies, the agent can choose from `hold_ms(480)` and `wait_ms(2880)` in the earlier example. A hold is for each switch. A wait is the entire action. Use the same view with `menu.timing(tree)` for device IDs or `names.timing(tree)` for registered tags. In the example, `choose` asks the operator for one listed line.

```python
split = names.timing(host.observe())
options = split.durations(host.observe())
duration = choose(options)
pairs = split.pairs(duration, host.observe())
pair = choose(pairs) if pairs else None
source = split.bind(duration, pair, host.observe())
```

A hold opens a smaller menu such as `then(@blue,@red)` and `together(@red,@blue)`. Only the pairs actually offered for that hold appear. Order matters for `then`. For a wait, `pairs` is empty and `bind` requires `None`. Durations follow their first appearance and pairs follow the original order within the duration. Both queries accept `reverse=True`. These strings are client choices. A partial answer cannot move the device.

Read the same observation again before every selection and final binding. A changed snapshot or binding invalidates both choices. Discard them and start over with a newly checked menu. Submit only the final bound compact line, using the original snapshot, after verifying authority. [The timing experiment](../integrations/rua/buttons/timing.py) records both decisions and measures them separately.

### Calibrate the two-arm switch station

An [independent MuJoCo model](../integrations/rua/buttons/device.py) has four sliding spring switches under gravity and two gravity-compensated X5 arms. Each arm reaches two assigned switches. The driver uses a 25 Hz pose schedule and samples travel and contact every 4 ms. A reading of at least 5,000 µm means active. At least 100 mN of normal force from the assigned fingertip geometry establishes contact. Check contact from 40 ms before through 12 ms after activation, require a single high run within 40 ms of the target length, and allow 16 ms of edge skew. Check every unselected switch for unintended load or activation.

| Drive | Trials passed | Trials with extra activations | Largest duration error |
| --- | ---: | ---: | ---: |
| Abrupt setpoint changes | 0/15 | 15 | 8 ms |
| Interpolate on every physics tick | 15/15 | 0 | 40 ms |
| Move 40 ms from the plateau to final settling | 15/15 | 0 | 0 ms |
| Same calibration, staggered rails | 96/96 | 0 | 0 ms |

The [archive](../results/buttons/calibration.jsonl.gz) retains the failures. The longest uninterrupted high interval could appear correct while shorter pulses hid between pose updates. The first three rows repeat five symmetric rail offsets and three holds on the same outside pair. The last row uses four different rail arrangements, four single targets and four pairs at each of 320, 480 and 640 ms. All 48 pairs in that row activated and released on matching sample ticks. These are scripted controller checks in this model. The traces cannot resolve differences below 4 ms.

```sh
python3 -m integrations.rua.buttons.calibration audit
.venv-rua/bin/python -m integrations.rua.buttons.calibration replay
```

The offline audit checks the schedule, sensor archive, thresholds, group clocks, reports and final readings. Physical replay uses the [RUA setup](../integrations/rua/README.md), re-simulates every command and compares travel, loads and joints. Run `calibration run --out runs/switches.jsonl.gz` via the same module to make a new archive.

### Can the operator choose the right two switches?

[Protocol](../integrations/rua/PROTOCOL.md#choose-a-pair-of-colored-switches-and-verify-both-edges) · [Runner](../integrations/rua/buttons/requests.py) · [Development](../results/buttons/requests-dev.jsonl.gz) · [Confirmation](../results/buttons/requests-test.jsonl.gz) · [Video with an order error](../media/switch-order.mp4)

Given one head image and a sentence, choose two colors, the order of pressing and a hold time, or leave all switches alone for 2,880 ms. Each menu contains 36 presses and one wait. Compare full programs with short names. Run the same prompt with both menu orders. One paired pass requires **both** answers to meet the request and all physical checks. Every color layout supplies eight requests, four each in English and Chinese. Inference pauses the simulation.

The four development starts produced 128 decisions and 40 physical branches. Full calls passed 10/32 pairs. Short names passed 7/32 and led to a press on one English wait request (64403). Confirmation used 24 layouts, 768 decisions and 248 branches. Each column through **Both** is out of 192. Order, wait and language counts refer to paired successes. Time is median seconds per answer.

| Menu | Forward | Reversed | Both | Together / left first / right first / wait | EN / ZH | Input / output tokens | Time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full | 90 | 106 | 60 | 2 / 8 / 2 / 48 | 31 / 29 | 434,344 / 7,044 | 0.9153 |
| Short | 81 | 88 | 65 | 5 / 5 / 7 / 48 | 31 / 34 | 264,000 / 3,576 | 0.4521 |

Short names gained 15 pairs and lost 10. They missed the criterion because left-first passes fell from eight to five. Excluding waits, full programs passed **12/144** pairs and short names **17/144**. At 320, 480 and 640 ms the counts were 5/2/5 and 6/3/8. Among individual decisions the first identified errors were wrong switches (170 / 189), order (16 / 15), duration (0 / 10) and invalid replies (2 / 1). No press followed a confirmation wait. The development failure still matters.

All 288 distinct branches across both sets matched their issued commands on physical replay, including commands for the wrong switches. No extra activation, hold error or paired edge difference was detected at 4 ms resolution. This measures execution of the selected command. Only the task checks compare that selection to the actual instruction.

In the video, three English requests start with the same layout and reversed list at 64438. The green and blue switches activate together for 480 ms, then green precedes blue. When asked for blue first, RUA repeats green first. Trials two and three share one physical recording because both admitted programs are identical. The opposite camera is for playback only. Each trial pauses at its last frame for one second.

```sh
python3 -m integrations.rua.buttons.requests audit --development
python3 -m integrations.rua.buttons.requests audit
.venv-rua/bin/python -m integrations.rua.buttons.requests replay
.venv-rua/bin/python -m integrations.rua.buttons.video order.mp4 --seed 64438 --mode calls --reverse --intents together left_first right_first
```

### Using the colors in the command

[Study design](../integrations/rua/PROTOCOL.md#separate-seeing-switch-colors-from-writing-their-names) · [Runner](../integrations/rua/buttons/names.py) · [Development](../results/buttons/names-dev.jsonl.gz) · [Confirmation](../results/buttons/names-test.jsonl.gz) · [Side-by-side video](../media/switch-colors.mp4)

**Writing the observed color names improved paired press success from 16/144 to 88/144.** The intermediate result, 57/144, came from adding the camera's color table to the prompt while still requiring IDs. In this fixed, calibrated fixture the table was correct for all 16 development switches and all 96 confirmation switches. It is measured before the request. The reader has no information about which pair to press.

Each view offers the same 37 programs. `ids` presents the image and an ID menu. `observed` adds the measured table. `tagged` also changes the names in the menu and accepted answers. The earlier study used different rail positions, assignments and prompts. Only compare columns within this experiment. Development and confirmation share the wording. We repeated all 24 color permutations for confirmation.

One pair needs a correct decision twice, once per menu order. Only the first result column uses the four development layouts. Confirmation has 192 requests per order, 48 per intent and 96 per language. Time is the median per generation. Error counts apply to individual answers over 384 decisions per view. Count the first error detected. Changes in wait success use pairs, while new unwanted presses and faults compare each decision at the same order.

| View | Dev pairs | Fwd / Rev | Both | Press pairs | Together / Left / Right / Wait | EN / ZH | Tokens in / out | Seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `ids` | 6/32 | 80 / 74 | 53/192 | 16/144 | 10 / 3 / 3 / 37 | 32 / 21 | 275904 / 3878 | 0.4513 |
| `observed` | 17/32 | 133 / 130 | 105/192 | 57/144 | 41 / 12 / 4 / 48 | 48 / 57 | 284736 / 3624 | 0.4491 |
| `tagged` | 22/32 | 153 / 171 | 136/192 | 88/144 | 43 / 30 / 15 / 48 | 63 / 73 | 312384 / 4187 | 0.5218 |

| Change | Pairs + / − | Lost waits | New presses on waits | New physical faults |
| --- | ---: | ---: | ---: | ---: |
| ids → observed | 54 / 2 | 0 | 0 | 0 |
| ids → tagged | 86 / 3 | 0 | 0 | 0 |
| observed → tagged | 38 / 7 | 0 | 0 | 0 |

| First error | IDs | Table + IDs | Table + tags |
| --- | ---: | ---: | ---: |
| Switches | 174 | 72 | 15 |
| Order | 11 | 11 | 22 |
| Duration | 10 | 28 | 20 |
| Invalid answer | 31 | 10 | 3 |
| Pressed on wait | 4 | 0 | 0 |
| Waited on press | 0 | 0 | 0 |
| Physical fault | 0 | 0 | 0 |

The tags met the predeclared criteria on confirmation. Their costs included **seven lost pairs** against the table with IDs and a longer prompt. The weakest case was pressing the right switch first. In 96 individual tagged decisions of that kind the model got the duration wrong 18 times, chose the wrong switches 12 times, missed the order three times and gave two invalid replies. Wrong duration accounted for more than half of the 35 misses.

The 192 development and 1,152 confirmation decisions shared 45 and 246 physical branches, respectively. Independent replay reproduced the camera votes and all branches. The 4 ms sensors showed no extra activation, no hold error and no skew between simultaneous edges. The model still chose wrong programs. Four individual ID choices also pressed a switch when asked to wait on confirmation.

The video shows both English requests for the red and yellow switches at 64603 under both menu orders. For “red then yellow” only the tagged view succeeded twice. For simultaneous pressing the tagged view selected a sequence in the forward order. The table with IDs got that request right both ways. Timelines share a clock within each trial. A shorter program stays on its final frame while the others finish, with its final active times frozen. The last frame is displayed for one second.

```sh
python3 -m integrations.rua.buttons.names audit --development
python3 -m integrations.rua.buttons.names audit
.venv-rua/bin/python -m integrations.rua.buttons.names replay --development
.venv-rua/bin/python -m integrations.rua.buttons.names replay
.venv-rua/bin/python -m integrations.rua.buttons.comparison comparison.mp4 --seed 64603
```

### Choosing the pair and hold time

[Study design](../integrations/rua/PROTOCOL.md#separate-switch-timing-from-the-pair) · [Runner](../integrations/rua/buttons/timing.py) · [Development](../results/buttons/timing-dev.jsonl.gz) · [Confirmation](../results/buttons/timing-test.jsonl.gz)

**The single filled template got 160 of 192 requests right in both menu orders.** It gained 42 and lost 10 compared with the full 37-line menu. Even with the template, reversing the menu reduced individual successes from 185 to 166. Keep the template as an optional display. It uses the same color tags, offered pairs, times and exact command parser.

Qwen3-VL-4B-Instruct saw the same head image and measured color table under each condition. Each of the 24 new arrangements has two languages, three press intents and a wait in each language. Each order has 192 responses, with 48 per intent. The last column requires an accepted duration in both orders on press requests, independently of whether the pair was right. For `timing` this is just the first answer.

| Display | Dev /32 | Fwd / Rev | Both /192 | Together / Left first / Right first / Wait | EN / ZH | Hold /144 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `tagged` | 20 | 155 / 157 | 128 | 39 / 21 / 20 / 48 | 60 / 68 | 99 |
| `templates` | 30 | 185 / 166 | 160 | 46 / 34 / 32 / 48 | 72 / 88 | 140 |
| `timing` | 12 | 72 / 72 | 72 | 24 / 0 / 0 / 48 | 48 / 24 | 24 |

| Display | Calls | Input / output tokens | Median seconds per decision | Invalid / duration / order / keys errors |
| --- | ---: | ---: | ---: | ---: |
| `tagged` | 384 | 312384 / 4180 | 0.4904 | 4 / 45 / 10 / 13 |
| `templates` | 384 | 211776 / 4151 | 0.4509 | 0 / 2 / 23 / 8 |
| `timing` | 432 | 188832 / 5715 | 0.5832 | 240 / 0 / 0 / 0 |

The two-turn format failed the selection rule. Of 384 first replies, 96 chose wait, 48 selected one time and 240 were invalid. The model often added order or switch names, such as `hold_ms(640) then hold_ms(640)`. The parser refused these. Only a valid hold opened the second question. Never extract a time by deleting part of an invalid action. With templates the largest remaining error was reversing the order.

All 96 switch tags matched the fixture. No wait triggered a press. The 140 distinct physical branches, including admitted mistakes, all passed the independent actuation checks and replay. No switch triggered twice. Hold error and simultaneous onset skew were both zero at the sampling resolution. Repeated decisions share a physical branch when the initial state and bound program agree.

```sh
python3 -m integrations.rua.buttons.timing audit --development
python3 -m integrations.rua.buttons.timing audit
.venv-rua/bin/python -m integrations.rua.buttons.timing replay --development
.venv-rua/bin/python -m integrations.rua.buttons.timing replay
```

### Ordered holds on one switch

A driver can advertise `max_presses` in the press capability and catalog. Its default is one. A larger value lets the caller append more hold arguments after the first. It cannot exceed the 32-item budget or the number of minimum-duration presses in a 10000 ms request. In the instrument fixture the following program is legal when the capability allows two holds.

```rcl
left.hand.press_ms(lever,400,1000)
```

This compiles to the same two core operations as the example above. The first argument stays fixed. The host checks **every** duration and the total time before motion. Each hold consumes one item, one approach and release, its own measurements and an independent success check before the next press. No parallel form, duration override, implicit grouping across requests or cutoff of the last hold. A parse error, invalid hold or time overrun rejects the entire batch. The existing compact single-hold form is unchanged.

## Reuse a measured transfer pattern

The optional [client library](../rcl/macro.py) accepts a map from names to data. It cannot run code stored in a pattern. Offer only reviewed entries. A caller selects one entry and supplies every distinct load, followed by every free target in order of first use. For example, a client could register this entry under `exchange`.

```json
{"order":"xyx","targets":["temp","start_x","start_y"]}
```

If the observation contains distinct objects `a` and `b`, a free target `base`, and uniquely occupied static targets `home_a` and `home_b`, then the following program

```rcl
tool.apply(exchange,a,b,base)
wait_remaining()
```

expands to

```rcl
tool.transfer(a,base)
tool.transfer(b,home_a)
tool.transfer(a,home_b)
wait_remaining()
```

- `start_x` binds once, before any motion. Require exactly one unanchored target within the handling capture radius of load `x`, occupied by just that load. Competing or absent candidates fail the entire program. This refers to the current invocation, so an earlier session’s start position is never silently reused.
- `on(x)` binds the one registered point vertically above `x`. Keep the target ID and remeasure its position after each leg. Reject an unknown variable, a self-placement or an ambiguous anchor. Any other target symbol is a required argument. Distinct symbols require distinct IDs. A library entry has at most three moves and contains neither waits nor nested calls.
- Run the bound source through the same [conflict check](../rcl/projection.py), preflight and separate pick and place receipts as literal transfers. A move still consumes two dispatch slots. Always show the expansion in previews. The optional final wait remains the caller's decision. Drivers implement only the advertised underlying actions.

The [RUA experiment](../integrations/rua/tabletop/pattern_study.py) derives shapes from measured successful trajectories and asks the model to propose names. These are local vocabulary choices. A robot can offer the underlying motions without adopting any of these names.

### Offer complete programs

`macro.menu(tree, "tool", slots=slots, library=library)` lists complete bindings from a single observation. A row has a local `id`, the `source` with a final `wait_remaining()` and the literal RCL expansion in `bound`. Show the wait to the operator. A standalone wait can also be offered. Never add a wait to a free-form call. Retain the menu and use `menu.dispatch("select(3)", tree, slots, request, library=library)` for the reply. The client checks the observation, slots, definitions and order again before issuing the same measured transfers.

The optional generator considers distinct loads and clear static pads. It skips ambiguous or obstructed projections. It accepts no task, score or requested color. It inspects at most 512 assignments and offers at most 128 rows. An oversized menu fails as a whole. A feasible projection guarantees neither reachability nor successful handling. Device implementations need only the underlying handling operations, observations and ordinary wait.

### Shorten an unambiguous program choice

The optional [shorthand client](../rcl/shortcuts.py) works with a specific list of complete applications. Review the list before use. A client can group them by a learned pattern and narrow them by observed relations, if the operator opted into those filters. The program name and the first load are always explicit. Each prefix must identify exactly one application in this list. A literal ID and a unique tag for that same ID count as the same argument when checking uniqueness.

```python
from rcl import shortcuts

library = {"exchange": {"order": "xyx", "targets": ["temp", "start_x", "start_y"]}}
programs = [
    "tool.apply(exchange,@red,@blue,base)",
    "tool.apply(exchange,@blue,@red,base)",
    "wait_remaining()",
]
menu = shortcuts.offer(tree, "tool", programs, slots=slots, library=library, tags=True)
print(menu.rows())  # call, program, bound
index, program = menu.bind("tool.choose(exchange,@red)", tree, slots=slots, library=library)
```

On this menu, `tool.choose(exchange,@red)` binds to the first complete application. If there is a second temporary pad with the same two objects in the same order, both choices must show their full arguments. Duplicate bindings and projected conflicts invalidate the offer. An unknown choice, a partial copy or an appended command is rejected. The wait is a separate decision. This client form has no meaning outside its menu.

Keep the immutable menu until the answer. Drive `menu.dispatch(answer, tree, slots, request, library=library)` through the same check, run and observe transport as a literal script. Check every receipt and discard the menu after the decision. Changing the snapshot, any observation field, the available slots or pattern definitions invalidates the selection. Retain the original answer, its application and the expanded script. A device needs only the underlying handling and clock capabilities. The agent can inspect a simulated preview with

```bash
.venv/bin/python -m examples.contact --task table-shared --seed 41600 --transfer short "Swap the cubes, starting with red. Release the first on base before moving the other. Finish open and clear."
```

### Fill a scoped press form

A [client form](../rcl/holds.py) lets an operator fill only the hold times after explicitly selecting a device, target and number of presses. A capable host advertises that action and supports the full count. Present the scope, current choices and positions with the prompt. A form reply is valid only in that interaction.

```python
from rcl import holds

form = holds.offer(tree, "left.hand.press_ms", "lever", 2)
print(form.public())
source = form.bind("1 400\n2 1000", tree)
assert source == "left.hand.press_ms(lever,400,1000)"
```

Accept exactly one index and one allowed duration per position, separated by ASCII spaces, tabs or line breaks. Indices start at one and increase by one. Require positive decimal integers without signs or leading zeros. Reject a missing or repeated index, a comment, an unavailable hold, an active target or a change of observation. Check the total including overhead against the request limit and remaining time. Record both the raw answer and binding and send only the bound compact call through the usual checks. Any form error ends this attempt before dispatch. The normal compact parser does not accept a list of bare numbers. Once the form closes, waiting requires a separate decision.

```bash
.venv/bin/python -m examples.contact --task echo --panel slots_memory --seed 43520 --variant 0 "Press lever for 1000 ms then 400 ms. For press three use the earlier left lamp and for four the new right lamp. Red means 400 ms and blue means 1000 ms. Release and wait until 20000 ms."
```

### Bind a hold to a measured label

An optional [channel form](../rcl/channel_holds.py) lets RUA specify which observation to use and how a measured label determines the duration. Here the operator requests the right lamp from the earlier frame, then the left lamp from the current frame. The two hold positions are local to this call.

```text
1 first.right
2 second.left
red 1000
blue 400
```

With red on both selected channels the result is `left.hand.press_ms(lever,1000,1000)`. With red then blue it is `left.hand.press_ms(lever,1000,400)`. Each interpretation uses the same submitted code. A different mapping must be written explicitly by the operator.

```python
from rcl import channel_holds, memory

frames = {
    "first": memory.channels(previous, earlier_readings, rgb=earlier_frame_digest),
    "second": memory.channels(tree, current_readings, rgb=current_frame_digest),
}
form = channel_holds.offer(tree, "left.hand.press_ms", "lever", 2, frames, ["red", "blue"])
print(form.public())
source = form.bind(answer, tree)
```

The client owns the observation log. Register each reading from the displayed RGB frame. Use `None` for an unknown value. Keep up to eight named frames from **one episode**, in strictly increasing tick order, ending at the current snapshot. Clear them on reset. A digest links evidence to an image but cannot establish sensor accuracy or identify an episode by itself.

- Offer the label vocabulary independently of the requested rule. Require every label once, each with a supported duration. Validate unused entries too.
- Parse all numbered selectors before issuing any command. An unknown name, missing measurement on a selected channel (`NO_READING`), or stale observation rejects the form. Never substitute an older reading. Record the submitted text, `form.sources()` and the bound call.
- Submit the resulting ordinary compact call to the current host for preview and execution. The driver needs only the declared press capability. This syntax is scoped to the client form. It adds no evaluator, persistent variable or general expression parser to the robot.

To show copyable choices, call `form.line_choices()`. A numbered field offers complete strings such as `1 first.left` and `1 second.right`. A duration field offers strings such as `red 400` and `red 1000`. Present all selectors for every position, including missing measurements. Do not sort or filter by their readings. Send the operator's whole answer to `form.bind` exactly once before preview. Each line describes one field. The combined request must still fit the device clock. See [the ordering comparison](../integrations/rua/switch/PROTOCOL.md#copying-fields-without-answering-for-the-operator) or use `--panel map_rows` and `--panel map_rows_back` below.

If a task always uses an earlier observation followed by a current one, pass `frames_by_position=["first","second"]` to `channel_holds.offer`. Each field then lists every channel from its own frame, including unknown readings. A reply like `2 first.left` is refused with `WRONG_FRAME` before dispatch. Choose this schedule only when the task defines it independently of the requested side, observed value or answer. Omit it when RUA must choose when to look. The [two orders](../integrations/rua/switch/PROTOCOL.md#one-measurement-frame-per-position) test how option order affects this choice.

### Select measurements by argument position

The following client call describes the same two choices and color rule as the four lines above.

```text
left.hand.press_by(lever,first.right,second.left,red,1000,blue,400)
```

Use `form.signature()` to present the template and choices. The argument positions give the press order. Each selector still names a frame and channel. After the last selector, provide one label and duration pair for every label in the offered order, even when both lights have the same color. Use commas without inner spaces. `form.signature(reverse=True)` reverses the displayed choices for each field while keeping their meanings.

```python
form = channel_holds.offer(tree, "left.hand.press_ms", "lever", 2, frames,
                           ["red", "blue"], frames_by_position=["first", "second"])
print(form.signature())
source = form.bind_call(answer, tree)
```

Give RUA one format per request. Never try the second parser after a rejection. The client checks the tool, switch and number of arguments, then applies the numbered form's frame, reading, time and snapshot checks. For example, selecting `second.right` for the first position here fails before dispatch. A duration in the menu may still exceed the remaining budget in combination with other choices. Only the bound `press_ms` call goes to the device.

In the [two-panel task](../integrations/rua/switch/PROTOCOL.md#binding-a-rule-to-measurements), the operator first supplies literal durations. The client offers the channel form after the second panel appears. This command runs the local simulator.

```bash
.venv/bin/python -m examples.contact --task echo --panel slot_map --seed 43520 --variant 1 --execute "Press lever for 1000 ms then 400 ms. For press three use the earlier right lamp and for four the new left lamp. Red means 1000 ms and blue means 400 ms. Release and wait until 20000 ms."
```

## Ask again after a release

The optional [continuation client](../rcl/resume.py) lets RUA make one delivery before choosing how to finish a program. For example, when the red cube is `a`, the blue cube is `b`, and both stacking and swapping start with `a` on `base`, the operator can send `tool.transfer(@red,base)`. The next turn can offer all three choices below.

| New decision | Remaining motion in this example |
| --- | --- |
| `tool.resume(stack)` | `tool.transfer(b,top_a)` |
| `tool.resume(swap)` | `tool.transfer(b,home_a,a,home_b)` |
| `wait_remaining()` | Hold the current state to the end of this finite simulation |

The names belong to the client's local, inspectable program library. They add no language understanding to the driver. A robot needs [measured handling](#pick-and-place) and ordinary checks, execution and observations. The example sends only the first message to RUA until the first transfer completes. Without `--execute` it previews the first stage and stops.

```bash
.venv/bin/python -m examples.contact --task table-shared --seed 46080 --transfer resume --execute "Move the blue cube to the white base. Release it and retreat." --after-release "Now stack the other cube on top. Finish open and clear until time expires."
```

- Keep the initial `shortcuts.offer`, library and observation. `resume.starts(menu)` lists unique first transfers. Let the operator choose exactly one. Use `references.dispatch` with a unique request ID for the first transfer. Save the result including its literal `bound` source and both receipts.
- After release, call `resume.offer(tree, slots, start=initial, menu=menu, library=library, result=first, previous=first_id)`. Deduct all consumed slots, including rejected attempts. The client checks the original program bindings, pickup and release, clock, tool, object identities, fixed landmarks and current snapshot. The original home points keep their IDs. A point anchored above a moving cube follows the observed cube. Inspect each option's `call`, `program` and remaining `bound` motion.
- A name alone must identify one remaining program after that first move. Otherwise copy all the arguments shown. Only literal suffixes are accepted in the explicit `literal=True` mode. Use `resume.dispatch` with the same context and a new ID. It repeats the checks before dispatch. A completed prefix stays in effect even if the next command fails. Clear the context on reset, interruption or an unrelated change of state.
- This client operates at a measured pause. It cannot stop a movement already in progress. A late user instruction and a hardware stop have different timing and reliability requirements. See [the paired protocol](../integrations/rua/tabletop/PROTOCOL.md#a-second-instruction-after-the-first-delivery).

### Stable names across menu orders

When two adapters enumerate the same available continuations in different orders, the operator can see the same prompt with `resume.stable_calls([row.call for row in options])`. This optional view sorts the exact ASCII calls lexically, with `wait_remaining()` last when offered. Empty stays empty. Ambiguous names retain all displayed arguments. Duplicate strings, mixed tools, positional selections and multi-line plans are rejected. Never sort a motion sequence or a numbered menu.

Keep the original `resume.offer` context unchanged. A caller must still select an exact available call, have permission to act and use `resume.dispatch` on the current observation. Sorting the display supplies no authorization and cannot establish that the user wants a particular outcome.

### Count remaining transfers

An optional `resume.transfer_counts(tree, slots, **context)` returns a mapping from each currently offered name to the number of remaining pick/place pairs. Pass the same verified context as for `resume.offer`. In the example above, `tool.resume(stack)` has one pair, `tool.resume(swap)` has two, and `wait_remaining()` has zero. If only one dispatch slot remains, only the wait can fit. An invalid release or an obsolete tree prevents a new offer.

**Keep counts out of the default model prompt.** In the [wording comparison](RSI.md#when-more-information-leads-to-more-unwanted-motion) RUA continued to move after 72 of 128 stop requests with counts, versus 5 of 128 with names alone. The simulator retains `--transfer counted` and `--transfer counted_back` for reproducing this failure. A zero-count wait still consumes one dispatch slot and time.

### Show the planned loads and destinations

`resume.transfer_effects(tree, slots, **context)` uses the same verified release and names. Each `moves` entry gives one planned transfer in order. `no_transfer_for` lists the observed object IDs that never appear as a load in the suffix. For example, when `b` is already on the base, this is one possible offer.

```json
{
  "tool.resume(stack)": {"moves": [{"load": "a", "to": "top_b"}], "no_transfer_for": ["b"]},
  "tool.resume(swap)": {"moves": [{"load": "a", "to": "home_b"}, {"load": "b", "to": "home_a"}], "no_transfer_for": []},
  "wait_remaining()": {"moves": [], "no_transfer_for": ["a", "b"]}
}
```

An unselected load can still move through contact. The plan cannot predict success or authorize a transfer. The experimental client exposes this description after release with `--transfer effects` or `--transfer effects_back`. Only the original calls are executable. See the [separate comparison](../integrations/rua/tabletop/PROTOCOL.md#showing-which-loads-each-continuation-would-transfer).

Keep this diagnostic out of the default operator prompt. With transfer descriptions, [63 of 128 stop requests](RSI.md#would-a-full-description-of-the-remaining-moves-help) led to a new move, up from 9 of 128 with names alone. Use an independent [withdrawal signal](ADAPTER.md#withdrawing-control) when the owner revokes dispatch permission.

### Distinguish a point above a load from its original place

An adapter can name a target arbitrarily. Use `resume.placement_references(tree, slots, **context)` to describe destinations from the observed geometry. The helper repeats the release and offer checks. Each current call maps to its ordered placements. The example above produces the following description.

```json
{
  "tool.resume(stack)": [{"load": "a", "to": "top_b", "above": "b", "dz_m": 0.05}],
  "tool.resume(swap)": [{"load": "a", "to": "home_b", "at_start_of": ["b"]},
                        {"load": "b", "to": "home_a", "at_start_of": ["a"]}],
  "wait_remaining()": []
}
```

- For a target attached to a moving object by a strictly positive world Z offset alone, `above` identifies that object and `dz_m` gives the offset in meters. Other attachments retain the object in `anchor` and the full vector in `offset_m`. These relationships apply when the corresponding pair starts. A subsequent transfer can move the referenced object again.
- For a fixed point, `at_start_of` lists every load whose center matched it **exactly** in the opening observation. This sorted list can have zero, one or several elements. There is no nearest-neighbor fallback. Current occupancy is independent.
- The description records a planned waypoint. Verify contact, support, separation and the actual goal from new measurements. Keep the full observed menu, check permission separately and execute only the original call. This optional inspection does not change the default prompt.

### Name objects by the first delivery

For a two-load job, a new instruction might refer to “the remaining block” while the adapter reports `a`. Show the relationship from the verified first transfer with `resume.delivery_references`. It accepts the same context as `placement_references`.

```python
view = resume.delivery_references(tree, slots, delivered="the delivered block",
                                  remaining="the remaining block", **context)
# After delivering b, the stack option has a single planned move.
assert view["tool.resume(stack)"][0]["load"] == "the remaining block"
assert view["tool.resume(stack)"][0]["above"] == "the delivered block"
```

The default display labels are `delivered` and `remaining`. They follow the loads throughout this view, including references to earlier centers in `at_start_of`. The target ID, offset, menu keys and transfer order are unchanged. Use distinct, printable labels of 1–96 characters without surrounding whitespace or collisions with point IDs. For other scene sizes use `placement_references`. Rebuild the view after a reset or interruption.

RUA still has to decide whether to move. The display names describe an earlier event. They cannot identify a new instruction, grant permission, bind tags or replace the original calls. A request to leave both objects alone can use `wait_remaining()` if offered.

Try `--transfer landmarks` to include adapter IDs in a description of the remaining placements or `--transfer delivery` to use the two display names above. Both require a shared table, a verified release and a new decision. Add `_back` to reverse the menu. The [paired protocol](../integrations/rua/tabletop/PROTOCOL.md#identify-a-load-by-its-delivery-history) checks movement after a request to stop.

## Correct a rejected answer

The optional [selection client](../rcl/selection.py) can offer one fresh attempt when validation rejects a program **before dispatch**. The operator still makes every choice. For a single program, `select(3)` refers to the third option. A form with four required fields accepts four indices in field order.

For the lever example above, let each of the first two fields offer `first.left`, `first.right`, `second.left` and `second.right` with the appropriate position number. Each color offers 400 or 1000 ms, with red first. The answer `select(2,3,2,1)` chooses the earlier right lamp, the later left lamp, 1000 ms for red and 400 ms for blue.

```python
from rcl import selection

offer = selection.repair(tree, rejected_tree, rejection, form.line_choices(), slots=remaining)
print(offer.rows())
answer = "select(2,3,2,1)"
replacement = offer.bind(answer, tree, slots=remaining)
source = form.bind(replacement, tree)
```

1. Keep the original tree, the rejection and the ordered alternatives in the client. Charge the rejected attempt first. Require a positive remaining budget, a matching snapshot and an unchanged observation. Never reuse this mechanism after partial execution, a failed motion or lost feedback.
2. Supply 1–16 fields. Each has 1–128 unique printable single-line alternatives. The combined text including newline separators must fit the 16,384-byte source limit. Retain row order. Indices are one-based ASCII decimal numbers without leading zeros or spaces. Missing or extra indices reject the whole answer. To require exact text instead, pass `literal=True` to both `rows` and `bind`. Require one offered line per field.
3. Use the answer only in the outstanding request. Discard the offer after this reply or any state change. Validate the selected text with the original form or program menu, then preview and dispatch normal compact actions individually under their existing rules. No device needs to implement `select`. Log raw input, selected text, resolved actions and measured receipts separately.

The [correction trials](../integrations/rua/contact/PROTOCOL.md#one-new-answer-after-rejection) keep an unchanged first prompt. Try `--panel retry_select` on `echo` or `--transfer retry_copy` on `table-shared`. Allow simulated execution with `--execute` for the next turn. A task can pass after a correction and still fail the error-free criterion.

### Tell the operator which pair is missing

An agent may write a valid one-pair transfer even when the current menu requires two or three pairs. Keep the menu rejection. To explain the gap, use the optional [`Repair.transfer_gap`](../rcl/selection.py) with one field of literal alternatives. Here `a` and `b` are observed objects, `p` and `q` are available targets and the two-pair transfer has already passed preflight.

```python
from rcl import selection

options = ["tool.transfer(a,p,b,q)", "wait_remaining()"]
rejection = {"status": "rejected", "error": {"code": "NO_CHOICE"}, "legs": []}
offer = selection.repair(tree, rejected_tree, rejection, [options], slots=remaining)
gap = offer.transfer_gap("tool.transfer(a,p)", tree, slots=remaining)
# {"code": "INCOMPLETE_TRANSFER", "supplied_pairs": 1,
#  "next_pair": 2, "offered_pair_counts": [2]}
```

The diagnostic counts whole object and target pairs. It names the first missing pair by its one-based position. Only longer transfers on the same tool with the same leading IDs, enough remaining time and enough dispatch slots contribute a total count. More than one length may match. The order of the options has no effect. A missing argument within a pair, an unavailable plan, a tag, multiple fields or a complete matching transfer gives no hint (`None`). A changed observation or budget raises `STALE`.

Show the original alternatives and ask for **one complete new answer**. Bind it with `offer.bind(new_answer, tree, slots=remaining, literal=True)` and validate it normally. The diagnostic cannot choose a continuation or authorize execution. A valid prefix still needs a new choice even if only one longer call remains.

### Keep the meaning of a transfer decision when the order changes

If a rejected proposal has exactly two alternatives, one complete transfer and `wait_remaining()`, the client can name them instead of numbering them. The same answer then selects the same action when the two rows trade places. Show **both complete lines** from the current offer, in their original display order.

```python
options = offer.transfer_choices(tree, slots=remaining)
# {"transfer": "tool.transfer(a,p,b,q)", "wait": "wait_remaining()"}
source = offer.bind_transfer("select(transfer)", tree, slots=remaining)
assert source == "tool.transfer(a,p,b,q)"
assert offer.bind_transfer("select(wait)", tree, slots=remaining) == "wait_remaining()"
```

Choose this format before the new answer. It accepts neither row numbers nor bare commands. The client rejects a missing wait, multiple transfers, an invalid plan, or a changed observation or budget. Never substitute a different offer between display and binding. Store the raw reply and resolved line separately. The client still checks the line against the original permission and all normal dispatch rules. A wait consumes the remaining simulation time. The two labels are local to this decision and add no device operation.

### Limit a correction to destinations

If the caller explicitly fixes the tool, pattern and load order, the [pattern client](../rcl/macro.py) can check that scope after resolving the selected row. Keep the same dictionary of patterns and the same observation for both calls. This requires two fully interpretable `apply` calls. An earlier menu rejection can still have a complete, interpretable source.

```python
from rcl import macro

replacement = offer.bind(answer, tree, slots=remaining)
edits = macro.destination_changes(previous, replacement, tree, library=library, tags=True)
if not edits:
    raise ValueError("No destination changed")
```

Each edit gives a zero-based transfer `step`, the resolved `load` and target IDs `before` and `after`. An alias for the same object makes no difference. A different pattern, tool or load sequence raises `SCOPE`. A missing argument, ambiguous name, extra wait or invalid call also stops the correction. Never guess what an incomplete program meant. A nonempty list only describes the change. Check the offered row, projected path, budget and fresh device state before dispatch. The [development comparison](RSI.md#can-a-correction-change-the-task) shows why this restriction needs an independent reason.

### Accepting another name for the same point

A list of valid calls may show `@blue` where a user sees pad `p` on the work surface. A client can opt into [alias matching](../rcl/macro.py) for a list of already checked `apply` calls and an optional `wait_remaining()`. Build the offer from the observation used to prompt RUA. Keep it until the answer arrives.

```python
from rcl import macro

offer = macro.alias_menu(tree, available_calls, slots=remaining, library=library)
index, listed = offer.bind(answer, tree, slots=remaining, library=library)
```

The one-based index and `listed` text identify the exact offered row. On [start 46684](RSI.md#a-rejected-program-can-already-describe-the-right-motion), `tool.apply(transfer,@blue,@red,p,q)` and `tool.apply(transfer,@blue,@red,@blue,@red)` both resolve to `tool.transfer(b,p)` followed by `tool.transfer(a,q)`. This relies on measured tags. A color is resolved within the role of the argument, so a blue cube and a blue pad may share the same tag.

The complete transfer sequences, tool and pattern must match. Reject an ambiguous name, duplicate equivalent rows or a change in the observation, library or dispatch budget. This form accepts one call without internal spaces or an appended wait. Record the answer, offered row and resolved transfers separately. Matching permits no motion by itself. Submit the original listed call to the usual planner and verify the receipts. The [comparison](../integrations/rua/tabletop/PROTOCOL.md#can-the-same-plan-use-a-different-name-for-a-point) keeps exact copying as the control. Use `--transfer same_ids` or `--transfer same_ids_back` to opt in with the tabletop client.

**Limit aliases on a larger menu.** Pass `aliases_for` as a list or tuple of exact rows from `available_calls`. Only these rows may be written with alternate names. An empty list requires exact spellings throughout. Omitting the argument or passing `None` enables aliases on every row of this optional receiver. Unknown and duplicate rows are errors. The returned index always refers to the full original list.

```python
offer = macro.alias_menu(tree, available_calls, slots=remaining, library=library,
                         aliases_for=["tool.apply(transfer,@blue,@red,@blue,@red)"])
index, listed = offer.bind("tool.apply(transfer,@blue,@red,p,q)", tree,
                           slots=remaining, library=library)
```

An exact copy of any originally offered row remains available. Remove a disallowed plan before presenting the menu. The alias list cannot establish user intent. On [start 41626](RSI.md#which-rows-should-allow-aliases) a correct alias still led to the wrong placement.

## Reading a changing signal between press sequences

Use an optional [scan form](../rcl/scan.py) when **the rule stays constant and the signal can change**. In this example RUA writes one line.

```text
scan(2,left,right,red,1000,blue,400)
```

The client will read two successive panels, each left to right. If the first shows two blue lamps and the second shows blue and red, the two compact requests are `left.hand.press_ms(lever,400,400)` and `left.hand.press_ms(lever,400,1000)`. The second request only exists after a new measurement. Two blue lamps on the first panel convey no information about the second.

```python
from uuid import uuid4

from rcl import memory, scan
from rcl.compact import COMPACT

form = scan.offer(tree, "left.hand.press_ms", "lever", 2, ("left", "right"), ("red", "blue"), 2)
plan = form.prepare("scan(2,left,right,red,1000,blue,400)", tree)
while plan.remaining:
    values, frame_digest = sample_panel(tree)
    reading = memory.channels(tree, values, rgb=frame_digest)
    source = plan.bind(tree, reading)
    check = host.check(tree["snapshot"], source, syntax=COMPACT, preview=True)
    if check["status"] != "valid":
        raise RuntimeError(check)
    request_id = uuid4().hex
    receipt = host.run(request_id, tree["snapshot"], source, syntax=COMPACT)
    after = host.observe()
    plan = plan.advance(tree, reading, request_id, receipt, after)
    tree = after
```

- Advertise one existing press tool, one released target, a fixed number of positions, channel names, ordered labels, offered hold times and a limit of 1–8 scans. Parse a positive count, one channel per position, then each label and its positive decimal milliseconds in order. Use commas with no internal whitespace or leading zeros. Repeated channels and equal durations are allowed. An optional menu may enumerate at most 128 combinations. Larger forms can use the signature directly.
- Reserve the longest possible series within one request and all repetitions against a finite scene clock. Recheck before each request. Stop on missing selected measurements, a skipped or duplicate receipt, a changed clock or capability, an active switch, incomplete samples or any execution fault. Never invent values for unreadable sensors. The client owns episode identity and must discard the plan on interruption or reset.
- If `plan.remaining` is positive, set `tree = after`, sample again, then bind, preview and dispatch under a new request ID. Register the image digest and all channel readings against **that** observation. A fresh registration can have identical pixels. The sensor adapter is responsible for freshness. Discard the plan after its last series. Waiting or further action requires a separate decision.
- The robot only sees ordinary measured press requests. It declares the earliest allowable activation (`approach_ms`), release time and sampling capabilities. It should retain its local controller while the operator decides. The [timing experiment](../integrations/rua/switch/PROTOCOL.md#charged-decisions-and-fresh-readings) distinguishes a change of controller schedule from a reduction in model calls.

### Display scan arguments independently

Listing all possible calls can hide the distinction between the first and second channel. For a known count of two, `form.signature(2)` returns a template and field choices.

```json
{
  "template": "scan(2,{channel1},{channel2},red,{red_ms},blue,{blue_ms})",
  "fields": {
    "channel1": ["left", "right"],
    "channel2": ["left", "right"],
    "red_ms": [400, 1000],
    "blue_ms": [400, 1000]
  }
}
```

The operator emits a complete call such as `scan(2,right,left,red,400,blue,1000)`. Braces appear only in the description. The client supplies the template. Never execute a template supplied by the operator. For a given count, the longest hold determines the reservation. Exclude any duration that cannot fit and raise `BUDGET` if none fit. The remaining choices combine independently, even if the full menu would exceed 128 rows. `reverse=True` reverses each field's alternatives, preserving channel positions and label order. A client that fixes the count must check it as well as calling `prepare`, which accepts any count within the limit. See the [paired study](../integrations/rua/switch/PROTOCOL.md#complete-calls-or-fields-for-a-changing-signal) and the `--panel rule_fields` option on `switch`.
