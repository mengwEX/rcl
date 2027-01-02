# Body RCL · body/draft

[简体中文](BODY.zh-CN.md) · [Other profiles](../SPEC.md)

This experimental profile lets RUA mix joint space, motion of a named site and tendon closure in one timed pose. It works with the standalone MuJoCo Stand adapter for H1, H1Hand and G1. Each program binds to one measured body snapshot. A controller owns the physics loop. The caller chooses what to try and when to ask for more observations.

## Try a pose

From a full checkout, run `bash scripts/setup-sim.sh` once. Each CLI command opens a fresh simulation, including two seconds of stabilization.

```bash
.venv/bin/python -m rcl.sim.body --robot h1hand tree
.venv/bin/python -m rcl.sim.body --robot h1hand check examples/sim/paired.body
.venv/bin/python -m rcl.sim.body --robot h1hand run examples/sim/paired.body
.venv/bin/python -m rcl.sim.body --robot g1 run examples/sim/flex.body
```

The [first example](../examples/sim/paired.body) has three simultaneous goals. The palm controller needs the arm, leaving the middle finger available.

```body
pose(1000, shift_mm(left.hand, up, 40), curl_pct(left.hand.middle, 45), by_deg(right.elbow.pitch, 10))
```

The [second example](../examples/sim/flex.body) uses the knee hinges that move the shins. The G1 adapter maps positive flexion to positive knee pitch on both sides. Its left and right index hinges have opposite flexion signs.

```body
l = angle_deg(left.knee.pitch)
r = angle_deg(right.knee.pitch)
for _ in range(2):
    pose(800, flex_deg(left.knee.pitch, 5), flex_deg(right.knee.pitch, 5))
    require_deg(left.knee.pitch, l + 5, 2)
    require_contact(right.foot)
    hold(300)
    pose(800, to_deg(left.knee.pitch, l), to_deg(right.knee.pitch, r))
```

## Program semantics

| Form | Meaning |
| --- | --- |
| `x = angle_deg(joint)` | Bind an immutable entry measurement in degrees before any groups. |
| `pose(ms, target, ...)` | Start all targets from the same measured group entry with a shared duration. |
| `to_deg(joint, a)` / `by_deg(joint, d)` | Absolute device angle / signed change relative to the current group entry. |
| `flex_deg(joint, d)` | Add `flexion_sign * d` degrees. Positive bends, negative extends. Requires calibration. |
| `shift_mm(site, direction, distance)` | Move along a published direction by a positive number of millimetres in the site's advertised frame. |
| `curl_pct(finger, percent)` | Set absolute closure along calibrated travel. This can drive multiple joints. |
| `hold(ms)` | Continue simulation with active controllers and their existing setpoints. |
| `require_deg(joint, a, tolerance)` / `require_contact(foot)` | Check measured angle or contact at this boundary. Failure cancels the remaining groups. |
| `require_gap_mm(sensor, lo, hi)` | Require a current signed gap in the inclusive interval, for advertised sensors only. |
| `for _ in range(n):` | Repeat an indented block 1–8 times, up to two levels deep. |

Use bare capability paths and direction names. Numeric expressions support literals, signs, addition and subtraction. Captured angles are valid only in degree expressions. Durations and loop counts are integer literals. The parser accepts a bounded subset of Python notation as data. There is no Python execution, arbitrary attribute access, recursion or unbounded loop. Limits per program are 8,192 ASCII characters, 1,024 syntax nodes, depth 64, 32 expanded groups including guards, 32 targets per pose and 10 seconds within the session budget. Stand uses 20 ms ticks and a 100 ms minimum. Site limits may be stricter.

H1Hand publishes `right.hand.thumb_index` and `left.hand.thumb_index` in `gaps_mm`. Each value is the minimum signed distance between thumb and index distal collision geometries. Negative values indicate overlap. Receipt `measurements` include the end gap and `gap_ranges_mm` sampled at group entry and every 20 ms. These measurements cannot establish grip force or grasp success. Shift receipts preserve both `requested_direction` and resolved `direction`. A resource diagnostic lists the resources and their owners under `conflicts`. A timing diagnostic offers `next_grid_ms` subject to the other limits.

Optional `gap_slopes_mm_per_deg` estimates how many millimetres a gap changes per positive degree of device angle near the current pose. The adapter projects the difference of the closest points’ translation Jacobians onto the separation direction. It reports writable joints with absolute slope at least 0.001 and omits estimates near contact. This local geometry changes with pose and closest points. It excludes loads and tendon dynamics.

## Implement a device

1. Expose a fresh snapshot like [Body.observe](../rcl/sim/body.py). Include syntax, robot, tick and duration limits, remaining time, contacts and link poses. `links_world` uses world XYZ in mm and unit quaternions in XYZW order. Joint records include native ID, parent and child links, local hinge axis, measured degrees and degrees/s, permitted interval, average travel rate, tolerance, write access and reason. Publish a flexion sign only after verifying direction on the device. Joint numbers may differ across hands.
2. Associate sites with measurements and available operations. For each operation publish its range, timing, frame and direction map where applicable, tolerance and exclusive resources in `locks`. Palm shifts use the horizontal body frame at group entry. Index pad shifts use the hand frame at group entry. `toward_palm` maps to hand-local negative Z on H1Hand. A hand site can expose both world coordinates in `world_mm` and body-relative `state.position_m`. The shin exposes a link and hinge. Its position follows the kinematics.
3. Use [compile_body and preview_angles](../rcl/body.py) to reject invalid programs before motion. Validate the snapshot and account for shared actuators across joint and site controls. Reject conflicts atomically. Preview propagates nominal angles only. Reachability, support, contact and tracking still depend on live state.
4. Recheck each group with `resolve_angles` against its measured start. Plan every target before the first tick. Apply a common clock, supervise support and interrupt on failure. The device owns interpolation, inverse kinematics, actuator limits and local protections. The average travel limit checks the requested change divided by duration. Instantaneous speed can differ.
5. Return a receipt with request ID, before/after snapshots, status, elapsed time, source line and measurements. Joint reports include start, actual and delta in degrees. Site reports retain SI metres or fractional closure with explicit units. Compare the measurements to the user's goal separately. Within one live single-writer session, replay an identical request ID and payload from cache. Reject a reused ID with a changed payload. Reconcile any interrupted or unknown dispatch before retrying.

For a persistent session, call `Body(robot, seed)` as a context manager. `observe()` is read-only, `check(snapshot, source)` is an optional preview, and `run(request_id, snapshot, source)` validates on every dispatch. A rejected program consumes no physics time. An accepted program advances the snapshot even when a live guard fails. A failure after motion preserves the partial result. The caller can read the new snapshot and choose a different program.

**Scope.** The simulator requires standing on both feet. H1 and H1Hand reserve the legs for balance. G1 permits bounded pitch targets at the hip, knee and ankle within the joint limits intersected with ±12°. Coupled hinges remain readable. World orientation is observable, with no general six-axis pose solver, collision planner or hardware safety certification in this profile. The existing compact and core protocols remain separate.
