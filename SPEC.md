# Robot Control Language specification

**English** · [简体中文](SPEC.zh-CN.md) · [Adapter guide](docs/ADAPTER.md) · [Back to README](README.md)

**RCL Core 0.2 · public draft.** RUA uses a small program to request physical effects from a robot. A profile gives the robot's parts stable names and defines the control points. A device advertises the subset it can execute. Its adapter owns trajectory generation, feedback control and local constraints.

The words **must**, **should** and **may** describe requirements, recommendations and options. The text defines behavior. JSON Schemas define structural checks. An implementation must enforce both. The reference transport is local stdio. No particular robot middleware, joint layout or model provider is required.

For two arms, the separate [dual_arm/0.3 extension](docs/DUAL-ARM.md) adds `pose` for simultaneous position and orientation constraints. [Compact RCL 0.4](docs/COMPACT.md) defines an optional spelling of existing actions, including named offsets, timing defaults, a catalog, previews and structural comparison. The following text specifies Core 0.2.

## 1. Session

A session binds one robot, one profile and one writer. An implementation must serialize writes. It must expose three operations. An MCP binding prefixes their names with `rcl_`.

| Operation | Inputs | Output |
| --- | --- | --- |
| `observe` | None | A coherent [capability tree](schemas/tree.schema.json) and opaque `snapshot` |
| `check` | `snapshot, source` | `{"status":"valid","planned_ms":800}` or `rejected` with an error |
| `run` | `request_id, snapshot, source` | A receipt containing measured results or a rejection |

`observe` and `check` must not dispatch motion. A successful check reserves no resources. A live device may change while the caller is thinking. The host must invalidate the snapshot on a relevant change, recheck at dispatch and reject stale input. A simulator may pause between batches.

`request_id` matches `[A-Za-z0-9_-]{1,64}`. Check the session's ID history before checking freshness. Repeating the exact ID, snapshot and source returns a copy of the original receipt, including a prior rejection. Reusing an ID with changed input returns `ID_CONFLICT`. Never substitute a new ID on a transport timeout. Memory-backed deduplication ends with the session. A new session cannot resolve an ambiguous earlier physical action.

The optional [compact binding](docs/COMPACT.md#bindings-and-checks) adds `syntax`, defaulting to `rcl`. Include that field in retry identity. Hosts accepting this extension must check the original source and expanded program against the same snapshot and apply the full Core rules to both input paths.

The owner may bind an instruction to a session. If used, `instruction_revision` in the tree is a host-assigned integer from 1 through 9007199254740991. A strictly newer revision must invalidate earlier snapshots even when all measurements and the wording match. Ignore duplicates and older revisions. Before dispatch reject obsolete programs with `STALE`. After motion starts, finish at most the admitted group, report any partial work and interrupt the remaining program with `STALE`. A fully completed last group retains its result. See [instruction changes](docs/ADAPTER.md#replace-an-instruction-without-ending-the-session).

## 2. Tree and profiles

The tree contains `robot`, `profile`, `snapshot`, `nodes` and a `scene`. A node has a unique dot-delimited `path`, a `role`, measured `state` and an `actions` map. `body` is the single root. A top-level path such as `tool` or `left` is its child. All other parents must be present. Tree order is insignificant.

Every action lists `enabled`, `locks`, `min_ms`, `max_ms` and operation-specific bounds. A disabled action must give a `reason`. An absent node, an absent action and a disabled action mean different things. A client must inspect the tree before using a capability. Each lock names a node. At least one must cover the target. Two paths conflict when equal, when one is an ancestor of the other, or when one is `body`. Compare whole segments.

| Layer | Contract |
| --- | --- |
| Core 0.2 | Session, grammar, scheduling, measurements, errors, `move`, `rotate`, `curl`, `reach` and `path`, plus optional measured `press` |
| `humanoid/0.2` | Left and right body parts, `stand` and `step`. A hand can expose independent fingers. Read the [body mapping](docs/ADAPTER.md#humanoid02). |
| `arm/0.2` | Fixed base, a tool center point at `tool` and an optional `tool.gripper`. Read the [arm mapping](docs/ADAPTER.md#arm02). |
| `contact_arm/0.2` | Arm paths with optional [measured clamp](docs/CONTACT.md) on a gripper. |
| `mobile/0.2` | Optional [planar travel](docs/CONTACT.md) with measured body position. |
| Other `kind/0.2` | A documented set of paths, roles, control points and supported core operations. The compiler can parse the core syntax. A host must bind the exact profile explicitly. |
| `humanoid/0.1` | [Legacy contract](docs/LEGACY.zh-CN.md) with no scene, `reach`, `path` or `stand`. No implicit upgrade. |

A new profile may omit any optional capability. Adding a new verb or reinterpreting an existing verb requires an explicit grammar or profile revision. A robot model, firmware revision or end-effector change usually needs only a new capability declaration.

### Scene and coordinates

Use metres, radians and integer milliseconds in the wire format. Spatial vectors use `[x,y,z]`. Planar `go` goals and results use `[x,y]`. The right-handed `body` frame uses +X forward, +Y left and +Z up. The horizontal origin and heading are calibrated per profile. `world` is fixed for the session. `hand` is a calibrated local frame on the addressed side. Matrices below act on column vectors.

- `scene.frame` is `world`. `body_origin_m` and `body_yaw_rad` give the gravity-aligned base transform. For a point `p_world = body_origin_m + Rz(body_yaw_rad) × p_body`. A displacement uses the rotation only.
- `scene.sites[path]` identifies the adapter's physical reference `site` and its measured world `position_m`. Node positions use the profile's local frame. A hand site can differ from the actual contact surface.
- `scene.objects[name]` gives a `role` of `target` or `object` and a world `position_m`. A name is an opaque reference for this scene. Resolve it at **group start**, then freeze the goal. Reread it after motion if the object can move.
- `tick_ms` is the time quantum. `tick` is the current count. `remaining_ms` is the available window, `null` for an open session or zero for an ended one. The humanoid scene also exposes `head_height_m`.
- Freeze relative axes at group start. Use that same frame to compare the two measured poses even if the base moved. Unit quaternions use `[x,y,z,w]`. Opposite signs encode the same orientation.
- On `move` and `step`, distance is positive and at most `max_m`. If the capability declares `min_m`, it must be positive and at most `max_m`. The lower bound is inclusive. Reject a shorter command with `LIMIT`. Never round a request up to the minimum. `tolerance_m` limits the measured error, independently of these bounds.
- For a humanoid finger moving in `hand`, the adapter identifies the control point, palm origin and local axes. When it supplies the hand pose, the hand node's `orientation_xyzw` rotates local vectors into `body` and the finger node's `position_m` is relative to the hand site in hand axes. Compute displacement from the control point in world coordinates, expressed in the opening hand axes. Subtracting two local offsets would hide movement of the palm.

## 3. Source and compiled form

Use UTF-8 source, a `.rcl` suffix and no byte order mark. Identifiers are case-sensitive ASCII. Whitespace and `//` line comments are allowed between tokens. All quantities and quoted profile IDs are indivisible tokens. The EBNF uses single quotes for literals, braces for repetition and brackets for optional parts.

```ebnf
program     = 'rcl', '(', profile, ')', chain, { chain } ;
profile     = '"', name, '/0.2"' ;
chain       = '.', ( action | parallel | wait ) ;
parallel    = 'parallel', '(', action, ',', action, { ',', action }, ')' ;
wait        = 'wait', '(', duration, ')' ;
action      = target, '.', ( translation | rotation | closure | reach | route | stand | clamp | press | go ) ;
target      = name, { '.', name } ;
translation = ( 'move' | 'step' ), '(', direction, ',', length, ',', frame, ',', duration, ')' ;
rotation    = 'rotate', '(', axis, ',', angle, ',', frame, ',', duration, ')' ;
closure     = 'curl', '(', fraction, ',', duration, ')' ;
reach       = 'reach', '(', ( name | xyz, ',', 'world' ), ',', [ 'linear', ',' ], duration, ')' ;
route       = 'path', '(', 'world', ',', via, { ',', via }, ',', 'to', point, ')' ;
via         = 'via', point ;
point       = '(', xyz, ',', duration, ')' ;
xyz         = length, ',', length, ',', length ;
stand       = 'stand', '(', duration, ')' ;
clamp       = 'clamp', '(', duration, ')' ;
press       = 'press', '(', name, ',', duration, ',', duration, ')' ;
go          = 'go', '(', ( name | length, ',', length, ',', 'world' ), ',', duration, ')' ;
direction   = 'forward' | 'back' | 'left' | 'right' | 'up' | 'down' ;
axis        = 'x' | 'y' | 'z' ;
frame       = 'body' | 'hand' ;
length      = decimal, ( 'mm' | 'cm' | 'm' ) ;
angle       = decimal, ( 'rad' | 'deg' ) ;
fraction    = decimal, '%' ;
duration    = digits, 'ms' ;
decimal     = [ '-' ], digits, [ '.', digits ] ;
```

`name` matches `[a-z][a-z0-9_]*`. Each `digits` has 1–6 ASCII digits. Distance must be positive. Coordinates allow zero and signed values. Angles must satisfy `0 < abs(angle) ≤ π` radians. Closure ranges from 0% to 100%. Durations are 1–10000 ms inclusive, further constrained by the tree. There are no loops, variables, expressions, nested parallel groups or arbitrary host calls.

```rcl
rcl("arm/0.2")
  .tool.move(up, 5cm, body, 400ms)
  .tool.reach(goal, 800ms)
  .tool.gripper.curl(60%, 500ms)
```

The [compiled program](schemas/program.schema.json) uses SI units, fractions in [0,1] and one `do` array per group. A delay uses `{"wait_ms":200}`. The example compiles to the following value.

```json
{
  "profile": "arm/0.2",
  "steps": [
    {"do": [{"target":"tool","op":"move","direction":"up","distance_m":0.05,"frame":"body","ms":400}]},
    {"do": [{"target":"tool","op":"reach","ref":"goal","frame":"world","mode":"track","ms":800}]},
    {"do": [{"target":"tool.gripper","op":"curl","fraction":0.6,"ms":500}]}
  ]
}
```

The reference host accepts source text. A host accepting serialized programs must also reject duplicate keys, non-finite numbers, extra fields and any disagreement between segment durations and total time. Never evaluate RCL as a host language.

## 4. Action semantics

| Verb | Meaning and minimum acceptance criteria |
| --- | --- |
| `move(direction,distance,frame,ms)` | Translate the advertised control point by the requested displacement. Compare measured displacement in the frozen frame with the requested vector. Use Euclidean error ≤ `tolerance_m`. |
| `rotate(axis,angle,body,ms)` | Relative right-handed rotation about a body axis through the control point. Compare relative unit quaternions using `2 acos(min(1,abs(dot(q_goal,q_actual))))` ≤ `tolerance_rad`. |
| `curl(fraction,ms)` | Absolute calibrated closure. 0% is open and 100% is the closed reference. Absolute fractional error must be ≤ `tolerance_fraction`. It makes no claim of a secure grasp. |
| `press(id,hold,total)` | Activate a registered switch once. Give explicit units for the hold and for the full motion through release. Check the [switch samples](docs/CONTACT.md#measure-a-press-and-release). Run alone unless both tools advertise [paired presses](docs/CONTACT.md#press-two-switches-together). |
| `gripper.clamp(ms)` | Only on `contact_arm/0.2`. Close in place and measure aperture every tick. Report the [final stable gap interval](docs/CONTACT.md) in ms. |
| `body.go(id,ms)` or `body.go(x,y,world,ms)` | Only on `mobile/0.2`. Measure the body origin against the requested world [x,y] destination with Euclidean tolerance in metres. |
| `reach(goal,ms)` or `reach(x,y,z,world,ms)` | Reach a frozen world point. The default `track` sends the final setpoint. Optional `linear` immediately before duration requests linearly interpolated setpoints. The actual endpoint must be within `tolerance_m`. |
| `path(world,via(…),to(…))` | 1–7 intermediate points and exactly one terminal point, each with a duration. Interpolate each line from the measured segment start. Stop on any via error above `max_via_error_m`. Apply `tolerance_m` to the endpoint. Record every attempted point. |
| `wait(ms)` | Continue active local control for the stated interval. No motion report. |
| `body.stand(ms)` | Humanoid only. End with at least `settle_ms` continuously meeting the advertised head-height and upright thresholds with both feet supported. Report stable milliseconds and any shortfall. |
| `foot.step(direction,distance,body,ms)` | Humanoid only, on a side-qualified foot. Own `body`, start with valid support, move the ankle reference and verify landing and stable support. The physical adapters here omit this capability. |

A reference and an explicit point are mutually exclusive. `linear` describes setpoints, not a collision guarantee. A route compiles to ordered `points` of `position_m` and `ms`, with the last entry always terminal.

```rcl
rcl("humanoid/0.2")
  .left.hand.path(world,
    via(65cm, -20cm, 1.06m, 1000ms),
    to(69cm, 16cm, 1.06m, 1300ms))
```

### Measured foot placement

A `humanoid/0.2` driver can opt in to `step.landing` on `left.foot` or `right.foot`. This requires both foot sites in the world scene, boolean `contact` on each foot, a `body` lock, double support when enabled and a horizontal direction in the starting body frame. The declared `min_m` must exceed twice `tolerance_m`. Positive `min_swing_ms` and `settle_ms` are multiples of a device tick. They must fit inside `min_ms` with two additional ticks for contact transitions. Both `min_lift_m` and `max_drift_m` must be positive.

Return `foot_trace` with `yaw_rad` at group start and `samples` from onset through every tick, inclusive. Each sample contains the two world site positions `left_m` and `right_m` and two floor readings `left_contact` and `right_contact`. Recompute the following measures from these samples.

- Keep contact on the stance side throughout. Its maximum 3D distance from onset must stay within `max_drift_m`.
- In one uninterrupted airborne interval, reach the minimum duration, rise by at least `min_lift_m` from onset, and carry the moving site by at least the requested distance minus tolerance along the requested axis. Measure travel **between the first and last airborne readings**.
- End with both feet in contact and the 3D displacement within tolerance continuously for `settle_ms`. A run of N valid readings covers N−1 intervals. Sample durations never include a transition tick.

The report includes the raw `foot_trace`, `landing` with `supported`, `drift_m`, `settle_ms` and `swings`, and the usual body-relative displacement and error. The host checks both scene boundaries. Offline checks link adjacent traces and compare to the outer observations where available. They cannot reconstruct unrecorded intermediate scenes or detect motion between samples. See [driver requirements](docs/ADAPTER.md#humanoid02).

## 5. Scheduling and feedback

1. A batch is at most 16,384 bytes, 32 items and 10,000 ms. Count a wait or an ordinary action once, and every point of a path once. `parallel` takes 2–4 actions. All durations, including waits and path segments, must fit the device time grid. A group costs the longest member duration. A path costs the sum of its segment times.
2. Before **any** dispatch, validate the whole program against the same snapshot, including profile, limits, locks, references, time budget and local feasibility. Reject the entire batch on a known violation.
3. Recheck each group against the latest state. Start its actions together. Hold earlier finishers to group end and measure each member. Reject unsupported synchronization. Never substitute a different part, drop a member, relax a tolerance or silently serialize.
4. On a failure, start no further groups. Preserve earlier effects. On acceptance issue a new snapshot token, even if the first group subsequently fails. Return measurements in source order. Reobserve before replanning.
5. A receipt contains `request_id`, `before`, `after`, `status`, `elapsed_ms` and `reports`. Each started action has `step` (zero-based), `action`, `goal`, `actual`, `unit`, `error`, `tolerance` and `status`. Path samples add `measurements` with zero-based `index`, `actual_m`, `error_m` and segment `elapsed_ms`. Missing feedback uses null measurements and errors. Never copy goals into missing measurements.

| Status | Effect |
| --- | --- |
| `rejected` | No dispatch. Zero elapsed time and no reports. |
| `succeeded` | Every requested action passed, and all waits completed. |
| `failed` | Execution or a runtime recheck failed. Some motion may have occurred. |
| `interrupted` | The environment ended, the instruction changed or the owner withdrew control. The host reports available measurements. |

An optional `episode` describes the external task separately. `episode.passed` remains null until termination or truncation. A successful push can interrupt the hand trajectory when the box enters the goal. A successful movement may also leave the task incomplete. See the [MCP trace](results/manual/push-805.jsonl).

### Optional evidence for later references

In a clocked batch, the opening observation binds group 0. A named `reach` or `go` in any later group uses the point at that group's start. The host may retain a [reference log](schemas/reference-log.schema.json) separately from the receipt. Record the absolute scene tick and all distinct points used by each such group, in execution order. When an instruction is superseded, exclude the unstarted tail. A wait advances time without a reference sample. A literal endpoint remains fixed.

The [implementation guide](docs/ADAPTER.md#verify-where-the-target-was-when-the-group-started) shows how to check this evidence. An exact request retry must keep the original measurements. No new control action or snapshot is needed.

### Optional evidence for a wait

A successful wait accounts for elapsed time. An application may also require selected sites to stay within a world-space displacement limit. Choose the sites and limit before the check. For a wait-only batch on a clocked profile, bind the request and both snapshots to a separate [sample trace](docs/ADAPTER.md#check-for-motion-while-waiting). Measure every selected site at each tick end. Use the first observation as the fixed origin through consecutive waits. Compare the largest Euclidean distance with the inclusive limit. A threshold violation leaves the original execution receipt intact.

### Errors

A top-level `error` has a stable `code` and a human-readable `message`. It may locate `step`, `point`, `target`, `op` or 1-based `line` and `column`. Branch on codes.

| Codes | Client response |
| --- | --- |
| `INPUT`, `PROFILE`, `SYNTAX`, `UNIT`, `RANGE`, `OP` | Correct the envelope, version, syntax or quantity. |
| `BAD_ID`, `ID_CONFLICT`, `STALE` | Resolve request identity and refresh observations. |
| `NO_TARGET`, `UNSUPPORTED`, `DISABLED`, `NO_REFERENCE` | Inspect capabilities and current scene. |
| `ROLE`, `PLANE`, `BATCH` | Check point roles, working heights and single-call requirements. |
| `FRAME`, `DIRECTION`, `AXIS`, `LIMIT`, `TIME_GRID`, `BUDGET`, `CONFLICT` | Revise the plan within advertised limits. |
| `UNREACHABLE`, `OUT_OF_TOLERANCE`, `PATH_DEVIATION` | Reobserve. Recompute remaining work only when appropriate. |
| `EPISODE_ENDED`, `TIMEOUT`, `ABORTED`, `FEEDBACK_LOST` | Stop. Resolve the task or driver state before further commands. |
| `CONTROL_REVOKED` | The owner closed this session to new actions. Do not retry under a new ID or reopen from the agent. See [withdrawal](docs/ADAPTER.md#withdrawing-control). |

This draft does not define authorization, physical emergency stops, network cancellation, durable recovery or a safety certification scheme. The robot-side controller retains authority to refuse motion. See the [implementation checklist](docs/ADAPTER.md) before writing an adapter.
