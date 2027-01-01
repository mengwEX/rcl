# Implementing RCL on a robot

**English** · [简体中文](ADAPTER.zh-CN.md) · [Core specification](../SPEC.md) · [Reference driver](../examples/arm.py)

RUA should be able to ask two questions before any motion. Which control points can this device move, and how will it verify the requested effect? Publish only operations that the adapter can measure. Keep the device-specific geometry, gains and servo loop inside the controller.

See [contact and mobility](CONTACT.md) for path calibrations, jaw feedback and base travel.

## 1. Choose a profile

### humanoid/0.2

`body` is the root. The body origin is the pelvis reference. The projected forward direction sets +X. Right and left are the robot's own sides. `s` below means `left` or `right`. The two side nodes must exist when their children exist. A side's arm, hand and foot are separate addressable parts even when the controller couples them.

| RCL path | Control point and effect | Typical implementation and verification |
| --- | --- | --- |
| `body.stand` | Stabilize the body in double support | Balance controller. Measure head height, torso vertical projection and both feet in contact throughout the final settling window. |
| `head.rotate` | Rotate the head frame about its reference center | Use a neck controller if present. Measure the relative orientation, and omit unavailable axes. |
| `s.hand.move` | Translate a calibrated palm or equivalent endpoint | Solve for the frozen-frame displacement. Use forward kinematics or an external tracker to measure it. |
| `s.hand.reach` and `s.hand.path` | Hit a world target or follow a timed route | IK, Cartesian servo or a learned whole-body policy. Advertise a `body` lock when balance or gait is coupled. Measure in world coordinates. |
| `s.hand.curl` | Set the calibrated closure of the entire hand | Gripper gap or a validated hand synergy. Omit this verb if only individual finger control is calibrated. |
| `s.hand.index.curl` | Set one finger's absolute closure | Map the normalized fraction to the selected tendon or joints. Measure the same calibration curve in reverse. Middle, ring, little and thumb have distinct paths. |
| `s.hand.index.move` | Translate the measured fingertip pad in the local hand frame | Requires fingertip position feedback. A finger angle alone cannot establish displacement. |
| `s.shin.move` | Translate the ankle center of an unloaded leg | Require verified support on the opposite side and an approved leg controller. Own `body`. |
| `s.foot.step` | Transfer weight, swing the foot and reestablish double support | Own `body` and use a gait controller. Confirm support at both ends, contact transitions, ankle displacement and stable landing. |

A hand reference should be defined by an actual calibrated point on the palm. Declare an equivalent point when a robot has a different end effector. At the calibrated open pose, +X on the hand points toward the middle finger root, +Z points toward the back of the hand, and +Y completes the right-handed basis. Use `scene.sites` to name the actual site. Never equate the contact surface with a site without calibration.

**Implemented simulation mappings** are deliberately task-specific.

| Robot and task | Exposed actions | Native control and measurements |
| --- | --- | --- |
| H1, Stand | `stand` and both hand `move` operations | [Position control](../rcl/sim/backend.py), center-of-mass feedback at the ankles, damped Jacobian control and gravity compensation at the arms. Measure the two MuJoCo hand sites. |
| H1Hand, Stand | H1 actions plus index, middle, ring and little `curl` on each hand. Optional index `move`. | Measure the mean normalized length of the proximal servo and combined tendon for curl. Track a fixed collision-mesh vertex for the index pad. |
| G1, Stand | `stand`, both hand `move` operations and `curl` on the two index and two middle fingers | [Torque controller](../rcl/sim/g1.py), joint feedback, gravity and estimated support moments. Each finger uses two measured joint angles with opposite signs on opposite hands. |
| H1 or H1Hand, Reach and Push | Left hand `move`, `reach` and `path` | [Single-hand checkpoint](https://github.com/carlosferrazza/humanoid-bench/tree/cb1189039151c8aadaaa987b442da54383c87fab/data/reach_one_hand). The whole-body controller claims `body`. The right hand remains observable. |

The G1 mapping follows the [Dex3-1 finger order](https://github.com/unitreerobotics/unitree_mujoco/blob/main/unitree_robots/g1/g1_joint_index_dds.md) in the [benchmark model](https://github.com/carlosferrazza/humanoid-bench/blob/cb1189039151c8aadaaa987b442da54383c87fab/humanoid_bench/assets/robots/g1_torque.xml). The simulation binds digits three/four to index and five/six to middle. Its `curl` duration starts at 2,000 ms. H1Hand allows shorter commands. The same 2,000 ms gesture runs on both.

The [G1 step driver](../rcl/sim/walking.py) demonstrates foot placement. Head rotation and separate shin control are still confined to the [mock](HUMANOID.md). The head is read-only in the benchmark.

To implement [measured landing](../SPEC.md#measured-foot-placement), first map two fixed ankle sites and the two sets of sole-to-floor contact pairs. Record both feet before applying the first command. Derive body yaw from the horizontal pelvis direction at that instant. Sample both ankles and contacts at each control tick after integration. Keep the stance foot fixed in world space. Feed the references to the local controller and report the measured trace. Calibrate minimum lift, maximum stance drift, swing time and final double support independently on each device. Hide the action when a driver cannot establish support.

Preflight the entire sequence for stance width, reach, time and resource conflicts. Repeat the geometric check using the actual pose before each step. A step owns the whole body through landing. On an instruction change, finish the admitted group and discard the old tail. Only advertise a new step from a fresh, stable reading. [The example](../examples/walk.py) exercises preflight, interruption and return.

For [index translation](SIMULATION.md#index-pad-motion), name the measured point on the distal link and disclose the local axes, range, tolerance and hand lock. Include a hand pose and a point in `scene.sites` so a client can check the displacement. Calibrate each finger separately, including the lower distance limit when needed. Check support, posture and joint limits again at group start. The [H1Hand adapter](../rcl/sim/fingertip.py) controls the knuckle and stabilizes the palm. A driver that can only measure curl should omit `move` on that finger.

To offer [finger direction names](COMPACT.md#a-direction-relative-to-the-finger), measure which enabled axis points to the palm, the back of the hand or away from the middle finger at group start. Expose only exact matches. Check both hands independently. For example, a sensor frame rotated by a quarter turn may put the palm on `forward`. A client cannot derive this from the path. Verify each name against its raw-axis program, then test that a changed mapping invalidates the previous snapshot. Omit a transverse name for a finger without a well-defined outward direction.

For [verified repeats](../rcl/pad_reference.py), expose the finger below a `hand` node. At the start report the hand rotation in body axes as `orientation_xyzw` and the body heading as `scene.body_yaw_rad`. Identify the same distal point in both world observations. Transform the receipt's three-component displacement from the initial hand axes into the world. The client checks the difference between that vector and the two measured positions to within 10⁻⁸ m. This is a consistency check on the same samples. Apply the actuator's tracking tolerance separately. Keep full precision in the evidence. Carry a reference across only verified waits in the same session.

### arm/0.2

Use `body` for a fixed base, `tool` for the tool center point (TCP) and `tool.gripper` for a gripper when fitted. Positive body axes are forward, left and up. The TCP node stores a body-frame position. The scene stores the corresponding world point. A device without an independently controlled gripper omits the child.

The [bench arm fixture](../examples/arm.py) maps one program to two fictional device interfaces. Their base and world frames coincide. The tool begins at `[0.30, 0, 0.25]` m. The program raises it 5 cm, reaches `[0.40, 0.05, 0.30]` m and closes to 60%.

| Native interface | Position encoding | Final native position | Final gap |
| --- | --- | --- | --- |
| `mm` | Right, forward, up in integer mm | `[-50, 400, 300]` | 32 of 80 mm |
| `counts` | Up, left, forward at 50 µm per count | `[6000, 1000, 8000]` | 480 of 1,200 counts |

These are deterministic fixtures for testing conversion and error handling. No arm dynamics or force sensing is simulated. The gap conversion is `fraction = (open − measured) / (open − closed)`. The inverse sets the requested native gap. Validate the calibration locally, including sign, zero, range and attainable rates.

For two tool frames and independent grippers, see [dual_arm/0.3](DUAL-ARM.md).

## 2. Write the driver

The Python [Adapter](../rcl/adapter.py) supplies parsing, preflight against the tree, snapshot handling, ID deduplication and goal-versus-measurement checks. Other languages can implement the [same wire contract](../SPEC.md) directly. Implement these three driver methods for the Python host.

| Method | Driver responsibility |
| --- | --- |
| `describe() -> dict` | Read coherent state, limits, frames, objects and clock. Return the tree without `snapshot`. Return stable measurements between meaningful state changes. The host creates the token. |
| `preflight(program) -> None` | Check the compiled program without motion. Reject infeasible plans with `RCLError(code, message, step=i)`. The host also calls it with one group immediately before dispatch. |
| `execute(group) -> Feedback` | Accept a `do` array or a `wait_ms` group. Start all members together, monitor locally, measure at group end and return elapsed milliseconds plus ordered measurements. |

`Feedback(elapsed_ms, actuals, fault=None)` contains a tuple with one measurement per action. Waits return the empty tuple. A native transport timeout can be reported with `fault="TIMEOUT"`. An early abort uses `"ABORTED"`. A missing measurement is `None`. The host invalidates the session after ambiguous feedback. Its last tree is only a diagnostic snapshot.

| Action | Element of `actuals` |
| --- | --- |
| `move` or `step` without `landing` | Measured **displacement**, three metres-valued components in the start frame. The gait driver must also verify support transitions. |
| `step` with `landing` | A dictionary with `yaw_rad` and `samples`. Return it as the single element of `Feedback.actuals`. The host computes the displacement, contact intervals, drift and success. |
| `rotate` | Measured relative unit quaternion `[x,y,z,w]` in the frozen body axes. |
| `curl` | Measured closure as a number in [0,1]. |
| `reach` | Measured **position** in world metres. |
| `path` | Ordered list of `{"actual_m":[x,y,z],"elapsed_ms":n}` per attempted segment. The driver stops immediately on excessive via deviation. |
| `stand` | Integer length in ms of the uninterrupted final stable interval. |
| `press` | Boolean switch state at onset and each tick end. Endpoints must match `state.switches[id]` in both trees. Release locally. The host checks for one activation and its [duration](CONTACT.md#measure-a-press-and-release). A [pair](CONTACT.md#press-two-switches-together) also needs contacts and a common clock for both edges. |
| `clamp` | Aperture in metres at onset and each tick end. Endpoints must match `gap_m` in the two trees. See [contact and mobility](CONTACT.md). |
| `go` | World XY in metres, matching the group-end body origin `body_origin_m[:2]`. |

A driver must never copy a command into its feedback field. If a controller advances by 40 mm on a 50 mm command, the host must see 40 mm. The following example intentionally stops before closing the gripper.

```python
from pathlib import Path
from examples.arm import BenchArm
from rcl.adapter import Adapter

driver = BenchArm("counts", gain=0.8)
host = Adapter(driver)
tree = host.observe()
source = Path("examples/arm.rcl").read_text(encoding="utf-8")
assert host.check(tree["snapshot"], source)["planned_ms"] == 1700
reply = host.run("lift-1", tree["snapshot"], source)
assert reply["error"]["code"] == "OUT_OF_TOLERANCE"
assert len(reply["reports"]) == 1 and driver.closure() == 0
assert host.run("lift-1", tree["snapshot"], source) == reply
```

## 3. Connect RUA

From the repository root run the following commands. The first four require only Python 3.10+. Run the rest after [installing the simulator](SIMULATION.md).

```bash
python3 -m examples.arm tree --model counts > arm-tree.json
python3 -m rcl.conformance arm-tree.json examples/arm.rcl
python3 -m examples.arm run examples/arm.rcl --model mm
python3 -m examples.arm run examples/arm.rcl --model counts
.venv/bin/python -m examples.rua --arm
.venv/bin/python -m examples.rua
```

Add `--schema` to the offline command for structural validation of the input tree and compiled program. Install `python3 -m pip install ".[schema]"` first. The [receipt schema](../schemas/receipt.schema.json) covers the response envelope. Compare each returned action with the actual program separately.

For compact clients, also [test your catalog](COMPACT.md#test-a-third-party-catalog) against the same snapshot. An integral part of the interface is the exact copyable name, such as `left.tool.move_mm(direction,distance)`. Publishing only a method suffix obscures which side and control point the agent should address.

The [rule-based RUA example](../examples/rua.py) selects an enabled `reach` capability and checks workspace, trajectory mode, duration and remaining time. Both endpoints use the same client code. Only the launch command changes. This example does not depend on a specific RUA runtime or a model API.

Use an absolute path to [the launcher](../scripts/rcl-mcp) in a client that accepts an `mcpServers` block. Replace the example checkout path. Use `["arm","--model","counts"]` for the fixture.

```json
{
  "mcpServers": {
    "rcl": {
      "command": "/absolute/path/to/rcl/scripts/rcl-mcp",
      "args": ["--task", "reach", "--robot", "h1hand", "--seed", "106", "--compensate"]
    }
  }
}
```

To expose a new driver, construct `host = Adapter(your_driver)` and call `server_for(host).run(transport="stdio")` from [rcl.mcp_server](../rcl/mcp_server.py). Keep stdout reserved for MCP. Serialize access to the driver and keep the same session across tools. `rcl_observe()` returns the tree, `rcl_check(snapshot, source)` validates a candidate and `rcl_run(request_id, snapshot, source)` executes it once. The tool binding uses the [Python MCP SDK](https://github.com/modelcontextprotocol/python-sdk).

### Three roles on one session

Set `access` at server construction. The host registers only these tools. [MCP annotations](https://modelcontextprotocol.io/specification/2026-07-28/schema#toolannotations) help clients display effects. Enforce access on the host and keep the launch arguments under the owner's control.

| Access | Tools available |
| --- | --- |
| `observe` | `rcl_observe`, `rcl_catalog`, `rcl_durations` |
| `plan` | All reads plus `rcl_check` and `rcl_compare` |
| `control` (default) | All of the above and `rcl_run` |

Use `server_for(robot, access="observe")` for one observer. Use `role_servers(robot)` to give three clients separate connections to the same robot. The returned mapping shares a single lock across observations, preflight and dispatch. With custom bindings pass the same `lock=` to every server. A supplied camera is visible on each binding that receives it. Keep each connection private to the assigned client. The binding does not authenticate clients.

The [example](../examples/roles.py) checks a valid request on the planning connection. It attempts dispatch through both restricted connections before letting the control client act. It then verifies the receipt against the next observation, repeats the request ID and checks the old plan has expired.

```bash
.venv/bin/python -m examples.roles --model h1hand
.venv/bin/python -m examples.roles --model counts
.venv/bin/python -m examples.roles --model mm
```

For a single stdio client, add `--access observe` or `--access plan` to the normal launcher arguments, e.g. `scripts/rcl-mcp arm --model counts --access plan`. Separate launcher processes create separate simulations. The optional package extra `pip install '.[mcp]'` uses Python 3.11+ and accepts compatible MCP 2.x updates from 2.4.1. The experiment setups record a tested SDK version.

### Offer compact syntax to the agent

[Compact RCL](COMPACT.md) can run on the same driver. Expose `rcl_catalog` so the agent can copy whole paths and use per-device timing. Support `check(..., preview=True)` for reviewing planned effects and `rcl_compare` for comparing a proposed program to a separately supplied one. Avoid handing a full schedule to a model by default. It reduced accuracy in the [review experiment](../results/rua/review.csv). For simultaneous requests compare group boundaries as well as final readings.

Verify the physical endpoints of every closure capability. A drive can deliberately command travel beyond the jaw stops. Measure the open and closed gaps independently and publish closure as `(open_gap - measured_gap) / (open_gap - closed_gap)`. Retain actuator-specific command ranges in the driver. For a gap outside calibration or an invalid sample, return a fault. Use a separate contact measurement for grasp claims. See the [X5 sweep](../integrations/rua/calibration.py).

An optional [snapshot camera](VISION.md#mcp-contract) can expose a PNG to a visual operator. Call `server_for(host, camera=read_png)` with a synchronous zero-argument callback that returns the image bytes. Use a frame sampled with the observed state. Invalidate the snapshot when the relevant image or state changes. The server checks the snapshot before and after the callback under the same lock as motion dispatch. This lock alone cannot synchronize a separate live camera. Omit the resource if the adapter cannot establish a coherent observation. The reference simulator pauses its clock between batches.

### Show the duration argument

The reference MCP server derives [`rcl_durations`](COMPACT.md#motion-duration-or-pause) from the same tree under the observation lock. A different transport can implement the same read-only operation. Set each action's `min_ms`, `max_ms` and optional `default_ms` under `actions` and include `scene.tick_ms` on scene profiles. Publish `scene.remaining_ms` when the episode has a deadline. The host never extends this deadline or rescales the requested time. A client that dispatches fixed-size groups may request a stricter grid through `window_ms`.

For a conformance check, compare the complete result with `rcl.usage.durations(tree, window_ms=...)` using the same observation. Include tests for a deadline shorter than one window and a device default that falls between windows. Always preflight the requested move. For instance the H1Hand index can advertise a duration while still needing a stable stance first.

Use `host.durations(window_ms=160)` or implement the [duration schema](../schemas/durations.schema.json) in another language. Save the tree and response from one paused session. Each standalone CLI invocation starts a new session. To try the validator locally, generate a reference first. Replace that file with the adapter's reply when testing a driver. Add `--schema` with the `schema` extra installed. The semantic check also compares every path, omission, signature, default and time against the original tree and window.

```bash
work=$(mktemp -d)
python3 -m rcl tree --json > "$work/tree.json"
python3 -m rcl.conformance "$work/tree.json" --window-ms 160 --emit-durations "$work/timing.json"
python3 -m rcl.conformance "$work/tree.json" --window-ms 160 --durations "$work/timing.json"
```

To check a planner's [independent clock](COMPACT.md#check-when-each-action-ends) for one program, reuse the tree above. The checker runs offline. A continuous 1,120 ms movement would fail this check even at the same total time.

```bash
printf '%s\n' 'left.hand.move_mm(up,20,800ms).wait_ms(320)' > "$work/raise.rclc"
printf '%s\n' '[{"do_ms":{"left.hand":800}},{"wait_ms":320}]' > "$work/clock.json"
python3 -m rcl.conformance "$work/tree.json" "$work/raise.rclc" \
  --syntax compact/0.4 --expect-clock "$work/clock.json"
```

In a client, `timeline.read_clock(text)` rejects duplicate JSON keys, malformed groups, noninteger durations and oversized input before `timeline.check_clock` compares the groups. This optional file belongs to the caller. No device change is required.

### Named points and body directions

For an enabled `reach` with a calibrated body yaw, a driver may add `"move_from_mm": true` **inside that node's reach capability**. Publish the world point under `scene.objects`. For a temporary start position, measure it when that group starts. Scope its ID to this robot and episode, expire it when the context changes and invalidate snapshots when an ID, point, transform or permission changes. Reject missing points. The host resolves the [body direction](COMPACT.md#a-displacement-from-a-named-point) before preflight. The driver receives one ordinary world reach and measures its endpoint. No extra actuator interface is required.

The same [program](../examples/from-point.rclc) reaches (400, 25, 300) mm on both encoders. Run it without `--move-from-mm` to check rejection.

```bash
python3 -m examples.arm catalog --move-from-mm
python3 -m examples.arm run examples/from-point.rclc --syntax compact/0.4 --move-from-mm --model mm
python3 -m examples.arm run examples/from-point.rclc --syntax compact/0.4 --move-from-mm --model counts
```

### Preserve the start of a hand or tool move

For [follow-up labels](COMPACT.md#repeat-a-hand-move-or-return-to-a-point), keep a stable `scene.sites[path].site` on a `hand` or `tool`. Measure `position_m` in the same world frame before and after each command. Report the 3-D displacement in the opening body frame. The client rotates the report by the opening `body_yaw_rad` and checks the difference between the world samples within 10 nm. Compute both from the same unrounded samples. This checks internal consistency. Device accuracy still has its own `tolerance_m`. If the origin changes, invalidate outstanding references. Advertise `reach` only where the driver can aim at a world point.

## 4. Verify an implementation

1. Validate a recorded tree with the [tree schema](../schemas/tree.schema.json) and `python3 -m rcl.conformance tree.json program.rcl`. The CLI is offline. It checks the declared contract and cannot prove physical feasibility.
2. Test a valid action, an unsupported part, a disabled action, invalid units, an out-of-bounds endpoint and a parent/child conflict. All preflight failures must have zero dispatches.
3. Verify measured positions and angles with known fixtures, including a rotated base, nonzero origin, one reversed axis and a gripper with nonzero minimum gap.
4. Inject an undershoot, a missing sample, a late result and a broken link after dispatch. Check retained effects, stopped tails and exact-ID retries. See [contract tests](../tests/test_adapter.py).
5. Use `python3 -m unittest discover -v`, then run the same scripts against a simulator. Compare physical task outcomes separately from action outcomes. A successful grip command alone cannot establish that an object was picked up.

For a ROS 2 bridge, the adapter can act as an [action client](https://design.ros2.org/articles/actions.html). Map one group to a locally synchronized controller, transform incoming measurements to the declared frame, and publish a receipt only after obtaining feedback. Shared controller locks must cover all coupled parts. The included [ROS 2 bag](../results/ros/push-102/) is offline telemetry. It does not connect to a ROS graph.

A hardware integration needs independent authorization, calibrated limits, local safety monitoring, loss-of-control handling and a site-specific risk assessment. This project includes no live motor driver, emergency-stop implementation or hardware certification. Review the [OSHA robotics guidance](https://www.osha.gov/otm/section-4-safety-hazards/chapter-4) for general system-integration hazards.

For a worked example, [check the reference controllers](../integrations/rua/contact/README.md#check-the-reference-controllers). Fixed routes, timed contacts and paired tabletop programs help isolate the cause of a mismatch. Calibrate each new implementation against its own observations.

### Check a completed batch without a robot

Record one request and its observations in **the same session**. The example uses an in-memory driver and writes three files to a new directory. The next command rechecks them offline. Pass the original ID from your dispatch ledger. A later call to `tree` would open another session.

```bash
tmp=$(mktemp -d)
python3 -m examples.arm run examples/arm.rcl --model counts --record "$tmp/arm"
python3 -m rcl.conformance "$tmp/arm/before.json" examples/arm.rcl \
  --request-id example --receipt "$tmp/arm/receipt.json" --after "$tmp/arm/after.json"
python3 -m integrations.rua.receipt_audit
```

For compact source pass `--syntax compact/0.4` on both commands. With the schema extra, add `--schema` to the conformance command to verify all four JSON structures. Only a reported success is eligible. The checker matches the request and snapshot pair, identity, total time (including waits and parallel groups), measured tick advance when available, report count, order, units, measurements, arithmetic and advertised tolerances. A wait contributes time and zero action reports.

In Python call [`verify_success(before, source, receipt, after, request_id=key, syntax="rcl")`](../rcl/receipt.py). It assumes the original advertised tolerances throughout the batch. References resolve at group start. If the second group reaches `goal`, the opening tree alone cannot establish its later position. The checker tests the arithmetic against the reported group goal and lists these points in `later_references` for review against group-start measurements. Group indices begin at zero.

A discrepancy raises `RCLError`. The ordinary compact command path in `transfer.dispatch` preserves the receipt and next observation and returns a failed result on a discrepancy. Keep any reported effects and reconcile before moving. This check cannot establish sensor authenticity, independent task success or permission to retry.

The final [archive check](../integrations/rua/receipt_audit.py) covers 10,067 reported successes across 3,280 lever, navigation and tabletop episodes. It checks 20,969 action reports and includes 2,203 wait-only receipts. It counts 153 failed receipts separately.

### Check for motion while waiting

Choose the site paths and limit independently of the reply. For a successful wait-only batch save `trace` with exactly `request_id`, `before` and `after` from the receipt and an array `samples`. Start just after the initial observation and include the final tick. An example row is `{"tick":141,"positions_m":{"left.hand":[0.1,0.2,0.9],"right.hand":[0.1,-0.2,0.9]}}`. Each entry covers the same 1 to 32 paths in world metres. Sample from the controller. A copy of the last observation cannot show a transient excursion.

```python
from rcl.receipt import verify_wait

result = verify_wait(before, "wait_ms(800)", receipt, after,
                     request_id="pause", syntax="compact/0.4",
                     paths=["left.hand", "right.hand"], max_drift_m=0.015,
                     trace=trace)
if not result["within_limit"]:
    print(result["peak_m"], result["peak_tick"])
```

The first tick at each maximum is retained, including the starting tick if displacement stays zero. Missing, reordered or unrelated samples, changed sites and disagreement with the final observation raise `RCLError`. An intact trace can fail the limit. This checks consistency at the control rate only. Sensor authenticity and movement between samples require independent checks. See the [four-device example](../integrations/rua/move_cues.py).

The [trace schema](../schemas/wait-trace.schema.json) is available with `--schema`. The command prints peaks in metres and their ticks. Exceeding the limit exits with status 2 and `OUT_OF_TOLERANCE`.

```bash
python -m rcl.conformance before.json pause.rclc --syntax compact/0.4 \
  --request-id pause --receipt receipt.json --after after.json \
  --wait-trace trace.json --wait-path left.hand --wait-path right.hand --max-drift-m 0.015
```

### Verify where the target was when the group started

A gripper moves for 400 ms, then reaches for `goal`. If the part has shifted, what should the second group aim at? For a named `reach` or `go`, use the measured point **at the start of that group**. Here the clock starts at zero and advances by 10 ms per tick. The recorder should bind `goal` to group 1 at tick 40.

```bash
tmp=$(mktemp -d)
python3 -m examples.arm run examples/arm.rcl --model counts --record "$tmp/arm" --with-references
python3 -m rcl.conformance "$tmp/arm/before.json" examples/arm.rcl \
  --request-id example --receipt "$tmp/arm/receipt.json" --after "$tmp/arm/after.json" \
  --reference-log "$tmp/arm/references.json"
```

For a clocked Python host call `host.enable_reference_log()` before submitting the request. After `run`, save `host.reference_log(key)` separately. Pass it to `verify_success` or `verify_revision` as `reference_log=log`. The reference host copies points from its existing observations, so it adds no sensor calls or simulator steps. This owner option adds no RUA permissions. Repeating the exact request preserves its original record. Save it before resetting a simulation. A late opt-in cannot recover an earlier observation.

Other drivers can write the [same structure](../schemas/reference-log.schema.json). Bind the request ID to the opening and closing snapshots, robot, profile and tick duration. In `groups` include just the later groups that ran and consumed a named point. Capture the zero-based step, absolute scene tick and one world XYZ position in metres per distinct name. Parallel moves share a sample. Advance the clock by the longest duration in a group and include all waits. A named `go` uses only XY. Literal coordinates and compact calls already expanded to literals need no entry.

The verifier rejects missing, surplus or mistimed samples and recomputes targets, bounds and errors. `sampled_references` lists the uses checked. Without the extra record, consult `later_references` as before. The [tests](../tests/test_reference_log.py) include a moving target, two tools at once, an interrupted batch and an optional MuJoCo run with H1 and H1Hand. This is a consistency check. An independent measurement is still needed to establish the accuracy of a sensor.

### Link sensor readings to peer nodes

The optional [`if_seen` selector](COMPACT.md#move-only-when-a-tag-is-present) is entirely client-side. A robot still advertises ordinary compact methods. The client supplies all of the following.

1. List 1–32 eligible paths with the same role and disjoint subtrees. Define the mapping from calibrated image regions or sensors to these paths independently of detections. Verify lateral orientation at setup and after a camera change. A mirrored camera can reverse the meaning of image left.
2. Choose 1–64 possible tags in advance, including tags that could be absent. Use lowercase identifiers of up to 64 characters, beginning with a letter. A present node can have several distinct tags.
3. Identify the exposure with 1–128 ASCII characters, starting with an alphanumeric character and continuing with those characters or `_.:-`. Change it whenever the sample, calibration or association changes. The client owns this identifier.
4. Supply a list of tags for **every** eligible path. Use `[]` only after a definite negative reading. Use `None` for unknown, occluded or missing data. Never remove a path from the eligible set to make a match unique.
5. Keep the original view with the pending reply. Recheck it against current inputs, then do normal preflight for a match. Invalidate pending work on a camera change even when the measured robot pose has not changed. A successful binding only identifies a node. It cannot validate the sensor itself or establish the user's intent.
6. Where the request fixes one condition, keep its `required_tag` separately from the sensor vocabulary. Supply the same tag at observation and resolution. Keep it even if the tag is missing. Send the entire conditional reply through this resolver. Do not fall back to a direct node command on any error. The constraint covers the tag only. Check the chosen method, arguments, and permission for the action separately.

When the condition matters more than a particular part name, the planner may [choose from a menu before receiving any labels](COMPACT.md#select-a-condition-before-looking-at-the-readings). Keep the method list and peer set independent of the measured tags. A second process can measure the scene without access to the instruction. Keep the plan with the client. Pass the current readings into the original plan, without letting later detections edit its tag, method or arguments. Discard it if the snapshot changes. A client can misread a condition even in this order. If the request already carries a structured tag, check it separately.

### Preflight the whole matching set

Use [`each_seen`](COMPACT.md#move-every-matching-part-together) only where the caller permits every match to act simultaneously. Restrict the eligible set to at most four paths and check all of their locks. Keep the entire proposal under one request ID and snapshot. Reject a conflict, a failed preflight or a changed exposure without dropping a member or splitting the group. Keep the device's normal collision, reach, support and timing checks. On a failed dispatch recover from the measured state. The two hands may have moved different distances.

For one simultaneous group of equal-duration body-frame translations, `rcl.move_reference.from_moves(before, source, receipt, after, request_id=key)` checks every reported displacement against its world endpoints using the initial body yaw. It returns the measured moves in command order. All must cover the full interval. A wait, unequal durations or missing feedback fails the check. Use `from_move` for a single translation. Endpoints alone cannot establish simultaneous motion throughout the interval. Record a synchronized trace when onset time matters.

### Carry a selected call across a measured height change

For a [HeightPlan](COMPACT.md#choose-a-response-before-moving), observe each eligible hand or tool at the same world site before and after the entire movement. Keep the world frame and site identifiers stable, including when the robot rotates. Report the actual displacement in the initial body frame for every part. The reader checks world endpoints against each displacement, then compares the signed world height change with the threshold. Report an interrupted group if the instruction changes. A late receipt for an earlier instruction must never start another action.

The host supplies the opening request ID, the stored plan and the immediate current observation. Only the host can grant a new dispatch on that snapshot. Recheck holds, collision clearance and any command restrictions for the selected set at that point. A skipped result takes zero time. Log a separate hold as a separate command if one is needed.

Set `delta_error_mm` when building the plan if the height change has a known absolute error bound. Use a bound on **the difference** for every eligible site. For example, with up to 0.1 mm of error per endpoint and no other uncertainty, 0.2 mm covers the difference. Include registration and timing uncertainty where applicable. A motion tracking tolerance alone does not establish sensor accuracy. If the application needs a bound that the device cannot supply, withhold this offer.

An interval that spans two possible labels, including a label and no change, makes the reading unknown. Return `UNOBSERVED` for the entire follow-up. Do not move the other parts or retry the completed opening. Obtain better evidence through a new observation procedure before proposing new work.

## When a request changes during a streamed action

Bind the plan and every buffered reference to the request that produced them. A transport can have a second queue on the receiving side. Returning a chunk to that queue does not mean the controller has applied it. Where the controller permits replacement between ticks, check the request and required observations again before consuming a cached reference. On a change, drop the unexecuted part in both places. Do this separately for each robot. Report any interrupted group without asserting that it reached its endpoint.

The [X5 simulation](../integrations/robodojo/README.md#changes-inside-an-action-chunk) checks the instruction and head view every 40 ms. While either is missing it commands a hold from measured state. A new valid request needs a new plan. The simulated tool can still move after the hold. Each implementation should document its actual cancellation boundary, observed settling and behavior under loss of input. A change to the request does not grant control or restore revoked access.

### Replace an instruction without ending the session

Assign each new instruction a strictly increasing revision, even when the speaker repeats earlier words. Store the text with that revision in the owner application. Call `host.revise(revision)` there. This thread-safe signal may arrive during execution. Keep it out of model tools. The tree carries only the number. Serialize ordinary host calls and pair the text with a view from the same revision **before** planning.

```python
host.revise(7)
view = host.observe()
assert view["instruction_revision"] == 7
host.revise(8)
late = host.run("late", view["snapshot"], source_for_7)
assert late["error"]["code"] == "STALE"
assert late["elapsed_ms"] == 0
```

The reference host ignores repeats and older numbers. On change, throw away queued programs and plan from a fresh view. Never attach an old program to a new token. A finished action still counts, and an exact retry reports the original outcome. Check the revision again before treating that outcome as progress on the new request. Revocation remains permanent.

Run `.venv/bin/python -m examples.revision` after the [simulator setup](SIMULATION.md). On H1Hand, a change after 20 ms of a parallel 800 ms movement still allows 780 ms of that group under the default policy. The subsequent curl never starts. A change before dispatch runs neither action. These times refer to the simulation clock.

### Check for replacement between references

An adapter can offer `move.revision_tick_ms` equal to `scene.tick_ms`. The compact call advertises the same value. The host checks for a new instruction before each reference when every group member is a `move` with that field and the durations match. All members share one check. Other groups retain the normal group boundary. The owner still controls revision numbers.

The [arm example](../examples/stream.py) implements `StreamingDriver.move_stream(group)`. Enter the context without moving. The function it yields advances exactly one scene tick, then returns `Feedback` with elapsed time and measured displacements **since group start** in source order. Check each sample. On exit, close the stream without advancing it or flushing buffered references into the robot. Keep device-specific control running locally. A missing sample, inconsistent clock or uncertain exit disables further dispatch. Keep using `execute` for ordinary groups.

A revision before the first reference starts no motion. A partial group returns `interrupted` for every member, including one already within tolerance. A change at the final tick leaves that group's reports intact. A reported driver fault takes precedence. This interface limits new references. The [index-pad experiment](SIMULATION.md#replacing-a-two-finger-command) measures subsequent motion separately.

```bash
python3 -m examples.stream
python3 -m unittest tests.test_stream
```

### Verify how far a superseded request got

For a clocked session, save the opening tree, source, receipt and next tree. Call `rcl.receipt.verify_revision(before, source, receipt, after, request_id=key, syntax=syntax)`. The offline command `python3 -m rcl.conformance` accepts `--superseded` with the same receipt arguments as the success check. Without the flag it still requires a full success.

The revision check requires a newer instruction, `STALE` and matching IDs, snapshots, clock, action order and measurements. `completed_groups` counts whole groups including waits. `interrupted_ms` counts only time inside a partially executed move. Both counts are zero for a rejection before the first action. Use `--reference-log` to check later named targets in the executed prefix. Verify physical evidence independently. Check completion of the replacement task against its own receipt.

## Withdrawing control

An application can explicitly end an operator's authority over a session. Connect an owner action such as a local **Cancel session** button to `host.revoke()` on the same host that runs the commands. Keep this control outside model-generated RCL and outside the model's MCP tool set. A natural-language request to stop still depends on the agent understanding it.

```python
from rcl.adapter import Adapter

host = Adapter(driver)
snapshot = host.observe()["snapshot"]
preview = host.check(snapshot, source, preview=True)
host.revoke()
receipt = host.run("pending", snapshot, source)
assert receipt["status"] == "rejected"
assert receipt["error"]["code"] == "CONTROL_REVOKED"
```

- The reference session uses a one-way flag. Calling `revoke()` again has no effect. New requests receive `CONTROL_REVOKED`, including waits and previously previewed programs. Observations and the capability catalog remain readable. Capability discovery alone does not authorize execution.
- The owner may set the flag from another thread. Keep normal observation, checking and execution serialized. A group already admitted by the host can complete, including all its parallel members. Before the next group, return `interrupted` with the measured work so far. A fully completed last group can still produce a successful receipt. An exact replay of an earlier ID returns the original receipt without dispatch.
- Discard pending scripts, bound menus and cached observations. Resetting the scene on the same host does not restore control. Only the application owner can establish a fresh session. This mechanism does **not** interrupt a device command in progress or provide a hardware emergency stop. Test the boundaries with `python3 -m unittest tests.test_revoke` and the [simulation check](../integrations/rua/tabletop/PROTOCOL.md#withdrawing-control-after-delivery).
