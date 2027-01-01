# Adapted deployment loop from XPolicyLab demo_policy (Apache-2.0).
"""Bind each unexecuted reference to the instruction and head-view availability."""

from collections import deque
from numbers import Integral
from types import SimpleNamespace

from XPolicyLab.utils.action_chunks import validate_action_batch, validate_action_chunk


def env_index(value):
    """Validate before lookup. A bool or truncated float can alias a live slot."""
    if isinstance(value, bool) or not isinstance(value, Integral) or value < 0:
        raise ValueError("Expected a nonnegative integer environment index")
    return int(value)


def _validation_env(env):
    """Supply RUA's EE mode when the simulator omits it from deploy_cfg."""
    cfg = getattr(env, "deploy_cfg", None) or {}
    modes = (getattr(env, "action_type", None), cfg.get("action_type"))
    if any(mode and mode != "ee" for mode in modes):
        raise ValueError("RUA requires end-effector actions")
    dims = getattr(env, "robot_action_dim_info", None)
    if not isinstance(dims, dict) or any(modes):
        return env
    # The upstream validator otherwise assumes joint control. Keep the
    # simulator's dimensions and leave its shared configuration untouched.
    return SimpleNamespace(action_type="ee", robot_action_dim_info=dims, deploy_cfg=cfg)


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
        scope = (env_index(obs.get("env_idx", 0)), _scope(obs))
        if previous is not None and previous[0] != scope[0]:
            raise ValueError("Changing the single environment requires reset")
        model_client.call(func_name="update_obs", obs=obs)
        if scope != previous:
            pending.clear()
        previous = scope
        if not pending:
            chunk = model_client.call(func_name="get_action")
            validate_action_chunk(chunk, _validation_env(TASK_ENV))
            pending.extend(chunk)
        TASK_ENV.take_action(pending.popleft())


def eval_one_episode_batch(TASK_ENV, model_client):
    model_client.call(func_name="reset")
    pending, previous = {}, {}
    retired = set()
    while not TASK_ENV.is_episode_end():
        active = [env_index(i) for i in TASK_ENV.get_running_env_idx_list()]
        if not active:
            break
        if len(set(active)) != len(active):
            raise ValueError("Duplicate active environment")
        # The running list excludes completed episodes. Their remote model
        # slots can still hold a tail, even when the client queue is empty.
        retired.update(previous.keys() - set(active))
        if retired.intersection(active):
            raise ValueError("A completed environment cannot return before reset")
        observations = TASK_ENV.get_obs_batch(active)
        scopes = {env_index(obs["env_idx"]): _scope(obs) for obs in observations}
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
            validate_action_batch(chunks, len(needed), _validation_env(TASK_ENV))
            for idx, chunk in zip(needed, chunks, strict=True):
                pending[idx].extend(chunk)
        TASK_ENV.take_action_batch([pending[idx].popleft() for idx in active], active)
