# Adapted deployment loop from XPolicyLab demo_policy (Apache-2.0).
"""Bind each unexecuted reference to the instruction and head-view availability."""

from collections import deque

from XPolicyLab.utils.action_chunks import validate_action_batch, validate_action_chunk


def instruction(obs):
    detail = (obs.get("extra_info") or {}).get("detailed_instruction")
    return detail.strip() if isinstance(detail, str) else ""


def color(obs, camera):
    return ((obs.get("vision") or {}).get(camera) or {}).get("color")


def _scope(obs):
    # The server handles image decoding. A new exposure of the same view
    # does not invalidate a trajectory. Losing or regaining the view does.
    return instruction(obs), color(obs, "cam_head") is not None


def eval_one_episode(TASK_ENV, model_client):
    model_client.call(func_name="reset")
    pending = deque()
    previous = None
    while not TASK_ENV.is_episode_end():
        obs = TASK_ENV.get_obs()
        scope = (obs.get("env_idx", 0), _scope(obs))
        model_client.call(func_name="update_obs", obs=obs)
        if scope != previous:
            pending.clear()
        previous = scope
        if not pending:
            chunk = model_client.call(func_name="get_action")
            validate_action_chunk(chunk, TASK_ENV)
            pending.extend(chunk)
        TASK_ENV.take_action(pending.popleft())


def eval_one_episode_batch(TASK_ENV, model_client):
    model_client.call(func_name="reset")
    pending, previous = {}, {}
    while not TASK_ENV.is_episode_end():
        active = list(TASK_ENV.get_running_env_idx_list())
        if not active:
            break
        observations = TASK_ENV.get_obs_batch(active)
        scopes = {int(obs["env_idx"]): _scope(obs) for obs in observations}
        if len(observations) != len(active) or len(scopes) != len(active) or scopes.keys() != set(active):
            raise ValueError("Expected one observation per active X5")
        model_client.call(func_name="update_obs_batch", obs=observations)
        # Each slot owns two queues. The model discards its unsent tail.
        # Here, discard steps already returned by the model but not applied.
        pending = {idx: pending[idx] if previous.get(idx) == scopes[idx] else deque() for idx in active}
        previous = scopes
        needed = [idx for idx in active if not pending[idx]]
        if needed:
            chunks = model_client.call(func_name="get_action_batch", obs=needed)
            validate_action_batch(chunks, len(needed), TASK_ENV)
            for idx, chunk in zip(needed, chunks, strict=True):
                pending[idx].extend(chunk)
        TASK_ENV.take_action_batch([pending[idx].popleft() for idx in active], active)
