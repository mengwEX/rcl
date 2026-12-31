# Dual-arm profile 0.3

[简体中文](DUAL-ARM.zh-CN.md) · [Core contract](../SPEC.md) · [Driver API](ADAPTER.md) · [Source](../examples/dual.rcl)

`dual_arm/0.3` is an opt-in extension for two arms in one calibrated world frame. It inherits the Core 0.2 session, timing, lock, measurement and error rules. It adds one verb, `pose`. Earlier versions must reject the new verb. The original `reach` still constrains only a point.

## Names and control points

`body` is the gravity-aligned workcell origin. `left` and `right` identify the installed arms, from the robot’s perspective. Each arm may advertise a `tool` with position and orientation, and a sibling `gripper` with a closure fraction. A device must publish where the tool frame lies. The X5 example controls the origin and axes of link6, offset from the physical fingertips.

- `scene.sites["left.tool"].position_m` and the corresponding tool state give the world position. `state.orientation_xyzw` is the unit quaternion rotating tool coordinates into world coordinates. An adapter converting `wxyz` must permute the components in both directions.
- A fully open gripper has closure 0. A fully closed one has closure 1. With normalized openness `g` the RCL closure is `1 - g`. If only a commanded aperture is available, expose it as a command reference in the application. A measured motion receipt requires sensor feedback.
- A tool lock and a gripper lock can be independent only if a driver supports simultaneous control. Shared drives must lock their common parent. Coordinated grasping of one rigid object can impose further kinematic constraints. The driver checks these in `preflight`.

## Syntax

`pose` accepts a world point, orientation and duration.

```ebnf
pose = 'pose', '(', xyz, ',', 'xyzw', '(', decimal, ',', decimal, ',', decimal, ',', decimal, ')', ',', 'world', ',', duration, ')' ;
```

Use the Core decimal format with at most six fractional digits and no units for quaternion components. Reject a quaternion if its norm differs from one by more than 0.000002. Normalize at compile time. The compiled action carries `op`, `target`, `frame`, `position_m`, `orientation_xyzw` and `ms`.

```rcl
rcl("dual_arm/0.3")
  .parallel(
    left.tool.pose(-20cm,0m,1m,xyzw(0,0,0.707107,0.707107),world,800ms),
    left.gripper.curl(60%,800ms),
    right.tool.pose(20cm,0m,1m,xyzw(0,0,-0.707107,0.707107),world,800ms),
    right.gripper.curl(60%,800ms)
  )
```

The capability contains `frame="world"`, inclusive `low_m` and `high_m`, `tolerance_m` and `tolerance_rad` in addition to the shared fields. The capability box is only a coarse filter. The robot adapter still owns IK, motion limits, collision checks, local feedback and interruption.

## Execution and feedback

Use straight-line translation and shortest-arc spherical interpolation from the starting orientation. For a negative quaternion dot product negate the destination before interpolating. At exactly zero use the supplied sign. Interpolate closure linearly. Hold shorter commands until their group ends. The endpoint is sampled on the last tick of the requested duration. Four actions per group and 32 actions per batch allow eight synchronized waypoints.

For a live `Adapter`, start each group at the measured state. A measured pose is a dictionary of `position_m` and `orientation_xyzw`. The report uses `unit="pose"`. Both `error` and `tolerance` are dictionaries with keys `m` and `rad`. The errors are Euclidean distance and `2 × acos(clamp(abs(dot(q_actual, q_goal)), 0, 1))`. Both must be within tolerance. Invalid feedback stops dispatch.

Some simulators ask for a whole sequence of references before the next observation. [`rcl.dual.plan`](../rcl/dual.py) validates an entire program and samples its nominal trajectory, starting from the supplied snapshot, then from each previous commanded endpoint. It returns setpoints only. A caller must not issue successful motion receipts from these references alone. For execution with per-group measurements, use [`Adapter`](../rcl/adapter.py). Test the distinction with `python3 -m unittest tests.test_dual`.

The low-level `sample_group` accepts `pose`, `curl` and `wait`. The [`cartesian_group` resolver](../rcl/dual.py) and `plan` also handle advertised `reach`, body-frame `move` and body-frame `rotate`. The resolver holds orientation for translations as a local controller choice. It rotates body axes by the published yaw and applies a rotation around the current tool origin. The X5 bridge faces world +Y, so body left maps to world −X. Resolve references at each real group boundary. The nominal sampler assumes a static scene. Drivers with additional modes must implement their own trajectories and checks.

Check component order, handedness, tool offsets, timing, gripper calibration, limits and workspace on each new device. [Compact RCL](COMPACT.md) expands directly into this profile.

## Repeating a gripper target

A driver can start each group from its measured state. When the fingers meet an object, an observed closure of 55% can differ from the requested 60%. Reusing that reading as the next setpoint can let the load slip even if tool tracking remains accurate.

After checking the grasp, a client can offer [`with_curl_pct`](../rcl/grip.py) for one arm. This form repeats an explicit closure target for a bounded chain of tool moves. Use the same observation to bind the answer and run the regular preflight.

```python
from rcl import grip
from rcl.compact import expand

form = grip.offer(tree, "left")
options = form.public()
reply = "with_curl_pct(60,left.tool.move_mm(up,60).left.tool.move_mm(forward,90,640ms))"
source = form.bind(reply, tree)
canonical = expand(source, tree)
```

On an arm with an 800 ms default this produces two groups.

```text
parallel(left.tool.move_mm(up,60),left.gripper.curl_pct(60,800ms))
parallel(left.tool.move_mm(forward,90,640ms),left.gripper.curl_pct(60,640ms))
```

- Offer only the selected arm’s enabled tool moves with independent locks and a shared duration range. If `default_ms` is null, supply an explicit duration on that move.
- Use dots between moves. The form occupies a whole batch. Each move costs two actions. The ordinary clock, workspace, rate and remaining time checks still apply. No nested group, arm change, implicit release or persistent mode is allowed.
- Send only the expanded program through the normal driver. Each closure is interpolated from the current measurement over its paired move. This controls position. It supplies no force command or proof of grasp. Reobserve before release and verify the object after it settles.

Run `python3 -m unittest tests.test_grip` for equivalence, conflict, stale observation and limit checks.
