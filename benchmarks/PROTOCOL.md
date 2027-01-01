# HumanoidBench experiment protocol

The unit is one complete Gymnasium episode. Use the upstream defaults for H1 and H1Hand on Stand, Reach and Push. Do not edit XML files, rewards, start states, goal distributions, limits or termination. Both configurations use the same H1 body. H1Hand adds Shadow hands. This is a test of privileged-state planners in simulation.

- Development seeds 0–31. Evaluation seeds 100–199 inclusive. Pair by robot, task and seed. Seed both Gymnasium and NumPy as the upstream code uses both.
- Use the published single-hand checkpoint for all Reach and Push cases. Use its actual Gym wrapper, including action bounds. For Stand use the original position actuators. All cases issue RCL source to the same compiler, session and environment adapter.
- One control tick is 20 ms. Use all 1,000 ticks on Stand and Reach or 500 on Push, unless the upstream environment terminates sooner. Waiting continues the local controller. No manual retries of an episode, state restoration, per-seed changes or cherry-picking.
- Each row passes if cumulative reward reaches the upstream task class's success_bar. Stand uses 800, Reach 12,000 and Push 700. Also report independent physical diagnostics and the RCL result. An individual command can miss its tolerance in a passing episode.
- Stand compares a fixed joint setpoint against ankle feedback, then adds a concurrent motion routine. This measures controller effects. Count routine success only if all moves and, where available, finger commands pass. Track every omitted action as missing when a batch stops.
- Reach compares 1 s relative single-axis replanning with 10 s absolute scene targets under the same policy. Then enable local bounded integral correction. Count the time fraction under 5 cm and report number of submissions. The first comparison changes the planner and the language together.
- Push compares a direct path with a staged approach and with at most two replanned attempts around the observed box. Count the original bar, initial overlap, sampled contact, and falls off the table separately. A stricter diagnostic excludes initial overlap and requires at least one hand/forearm contact sample on a passing rollout.
- Record low head height (<0.5 m) as a fall proxy. Record low box center (<0.85 m) as a drop proxy. Contact is sampled at 50 Hz. These are diagnostics, not upstream termination rules.
- The evaluation uses deterministic scripted agents. The planner receives the same task goal and measured positions on both profiles. It does not use simulator state restoration or rewards to choose actions. No inference about general LLM capabilities or real hardware is intended.

## Follow-up after inspecting the first evaluation

Run a separate paired experiment on **Push only** using seeds **300–399**. The first evaluation informed this change and is no longer unseen data for this experiment. Keep the original 100–199 results intact.

1. `recover` is the same per-waypoint planner as in the first evaluation.
2. `packed` groups each linear approach and recovery route into one `path` call. Re-anchor at the measured pose for each segment, and abort a path if an intermediate endpoint exceeds the new 18 cm deviation bound. This is a test of both batching and intermediate-point semantics.
3. `guarded` also skips recovery from outside a central tabletop region. In the bare H1 configuration, adjust approach distance and sweep duration for the shorter contact geometry. H1Hand keeps its original approach and timing. Parameters were explored on development seeds 0–31. Both configurations keep the terminal tolerance of 5 cm and original benchmark scoring.

Run `python -m benchmarks.run --suite paths --start 300 --count 100 --workers 7 --out results/paths`.

## Cross-model script transfer

Use two additional Stand suites, each with seeds **500–599** inclusive. The
controllers and time limits were developed on seeds 0–31. The new question
is whether a byte-identical program transfers to different robot models,
including the torque-controlled G1. This is a within-vendor test. Do not
compare rewards between robots as a ranking of physical precision.

- `portable` runs [one program](../examples/sim/portable.rcl) on H1Hand, H1 and G1.
  It contains a 2 s standing action, six 8 cm moves and two pairs of simultaneous
  10 cm moves. Require all 11 reports to pass, as well as the episode bar.
- `fingers` runs [one program](../examples/sim/fingers.rcl) on H1Hand and G1.
  It tests both hands and four fingers concurrently, including reopening them.
  Require all 13 reports to pass, as well as the episode bar. H1 lacks finger
  control, so it must reject the entire program before simulation advances.
  Test that separately as a contract check.
- Keep the 15 mm movement tolerance, 0.08 closure tolerance and 200 ms final
  settling window. The G1 head-height criterion in the RCL controller is
  1.20 m. The original G1 reward calculation uses its own 1.28 m reference.
  Keep original rewards and continue local standing control to the time limit.
  Report both success counts, mean and nearest-rank P95 command errors.
- Preserve all 500 rollouts. Enforce a single first-batch source across all
  robots and seeds in each suite. No changes to the upstream XML, poses,
  action spaces, time steps or reward functions. G1 Stand must be isolated
  from simultaneous H1 Stand episodes because HB writes module globals.

## Superseding an H1Hand index movement

This is a short controlled experiment on H1Hand Stand. It measures the local
controller on the simulation clock. It does not score a planner or an upstream
episode. Compare default group admission and optional checks between 20 ms
references for a group containing only equally long pad movements.

- Use fresh starts. Develop on seeds 63700–63705. Then freeze the candidate
  and run seeds 63720–63737 once. Cycle through three directions by offset
  within each split. Move the left index up and right down by 10 mm, then the
  reverse, then both 6 mm away from the middle finger in the palm frame.
- Settle for 2,000 ms. Request 800 ms of parallel movement followed by an
  800 ms left index curl to 40%. For each policy and seed include the original
  program unchanged and one case each with a new instruction after ticks
  1, 8, 16, 24, 32 and 40 of the movement. Advance to 1,600 ms after the start
  with a new wait in changed cases. Do not restore state or replay old targets.
- Match both measured world pad trajectories and support through the change
  with the unmodified control. Keep the full movement and its reports when
  the signal arrives on tick 40. Earlier changes must interrupt both members
  together under the new policy. Check elapsed time and the measured reports
  independently. No changed case should start the curl.
- Report the extra time spent on the superseded program and the maximum 3D
  distance either pad travels from its measured position at the change over
  the next 800 ms. Give the median, maximum, and number of pairs within 1.5 mm
  throughout, by policy. Count loss of double support. Prefer the new option
  only if it preserves both controls, eliminates extra streamed references
  after the signal, improves the paired threshold count and introduces no
  support losses. Keep missed tolerances and other failures visible.

## Holding a completed pad movement

The preceding comparison left the final 800 ms boundary unchanged. On those
18 starts both controllers kept only 2 pairs within 1.5 mm. Test whether an
explicit controller option to keep the **measured** terminal pad positions
during subsequent waits reduces this residual motion. Keep instruction checks
enabled on both sides. No blending with requested endpoints after a change.

- Inspect seeds 63700–63705 during development. Freeze before measuring
  63740–63757. Cross every start with three direction pairs (up/down,
  down/up and both away from middle), three durations (600, 800 and 1,600 ms)
  and both policies. Use 10 mm for up/down and 6 mm outward.
- After the standard 2,000 ms stand, replace the instruction on the final
  tick of the pair. The old 40% curl must never start. Wait 200 ms, observe
  again and wait another 1,400 ms. Issue a new left 40% curl for 800 ms
  under a new request ID and verify actual closure. Keep its result separate.
- Match both trajectories through the signal, both motion reports and the
  measured time. Require the same results on an unmodified command with an
  immediate curl for each direction at 800 ms, without a signal or wait.
- Use the same paired 3D threshold during the first 800 ms after the change.
  Report the complete 1,600 ms hold too. Include peak and median deviations,
  gains, losses, support failures, and later curl failures. Count any failed
  movement as a miss. Prefer the option only with at least one gain, no losses
  at 800 ms and no new support or curl failures. No policy changes on the
  new starts. These are short simulations, with no official task score.

## Stabilize both hands on G1 Stand

A position target alone leaves wrist rotation unconstrained. The four development
seeds 65200–65203 come from the [height-change study](../integrations/rua/PROTOCOL.md#act-on-one-measured-rise-or-fall).
On those starts we varied the rotational weight, damping and gain. Freeze 0.045 m
per radian, 0.0005 damping and gain 2.8 for a damped least-squares update of the
same five arm joints during waits. Keep the original balance controller, position
targets and per-update joint limits. A pose objective need not be achievable.

Use `python -m benchmarks.hand_wait run` with `--development`, then without.
The 96 new starts 65440–65535 cross both hands, all six body directions, 16 or
32 mm, 640 or 1,000 ms and waits of 800 or 2,400 ms. Each starts with a 2,000 ms
stand and one movement. Compare ordinary waiting, anchoring both positions and
anchoring both positions and rotations. Each wait is two consecutive groups
split at 400 ms. Finish with a 12 mm reversal over 800 ms. Count a failed
movement as a miss. Do not continue after a failed initial command.

Require matching initial receipts, scenes and starting attitudes for all three
controllers. Sample the two world-space hand sites every 20 ms. Measure distance
from the start and the shortest angle between site orientations. For this local
comparison require both hands within 15 mm and 3 degrees on every tick, double
support, head height at least 1.20 m and torso upright at least 0.9 throughout
the wait, and a successful next command. These limits belong to this experiment.
They do not change RCL wait semantics.

Report successes and paired losses, worst and median peak errors, maximum time-step
changes and excess path length (total travel minus endpoint separation) to detect
unnecessary movement. Break out both wait lengths. Prefer the pose option for
these exercises only with a gain in complete cases and no losses versus either
alternative, lower median peak displacement and angle than the position option,
and no new balance or follow-up failures. Keep the default. Use `audit` to check
the stored samples and `replay` for a full fresh simulation. These runs end
after the final command and do not score the full upstream horizon.
