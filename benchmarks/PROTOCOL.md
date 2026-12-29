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
