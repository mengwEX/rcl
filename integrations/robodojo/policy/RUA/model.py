"""One RUA Agent system for XPolicyLab. Operates only on official episode inputs."""

from pathlib import Path

import numpy as np
import torch
from XPolicyLab.model_template import ModelTemplate
from XPolicyLab.utils.checkpoint_resolver import resolve_checkpoint_root
from XPolicyLab.utils.process_data import (
    get_robot_action_dim_info,
    get_robot_state_schema,
    pack_robot_state,
    unpack_robot_state,
)

from .agent import CAMERAS, Episode, state_from_rows
from .vision import Operator

HERE = Path(__file__).resolve().parent


class Model(ModelTemplate):
    def __init__(self, model_cfg):
        super().__init__()
        self.robot = model_cfg["env_cfg_type"]
        self.mode = model_cfg["action_type"]
        if (self.robot, self.mode) != ("arx_x5", "ee"):
            raise ValueError("RUA requires arx_x5 with end-effector control")
        self.info = get_robot_action_dim_info(self.robot)
        self.schema = get_robot_state_schema(self.mode, self.info)
        required = {f"{s}_{key}": n for s in ("left", "right")
                    for key, n in (("ee_pose", 7), ("ee_joint_state", 1))}
        if list(self.schema.items()) != list(required.items()):
            raise ValueError("Unexpected end-effector state format")
        root = resolve_checkpoint_root(model_cfg, HERE / "checkpoints")
        self.operator = Operator(root, "cuda" if torch.cuda.is_available() else "cpu")
        self.reset()

    def reset(self):
        self.slots = {}
        self.current = 0

    def _observe(self, obs, idx):
        rows = pack_robot_state(obs, self.mode, self.info).reshape(len(self.info["arm_dim"]), -1)
        detail = (obs.get("extra_info") or {}).get("detailed_instruction")
        if not isinstance(detail, str):
            detail = ""
        images = {}
        for name in CAMERAS:
            if name in obs.get("vision", {}):
                rgb = np.asarray(obs["vision"][name]["color"])
                if rgb.dtype != np.uint8 or rgb.ndim != 3 or rgb.shape[-1] != 3:
                    raise ValueError("Expected a decoded RGB view")
                images[name] = rgb.copy()
        self.slots.setdefault(idx, Episode()).observe(state_from_rows(rows), detail.strip(), images)

    def update_obs(self, obs):
        self.current = int(obs.get("env_idx", 0))
        self._observe(obs, self.current)

    def update_obs_batch(self, obs_list):
        ids = [int(obs["env_idx"]) for obs in obs_list]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate environment")
        for obs, idx in zip(obs_list, ids):
            self._observe(obs, idx)

    def get_action(self):
        return self.get_action_batch([self.current])[0]

    def get_action_batch(self, env_idx_list=None):
        ids = sorted(self.slots) if env_idx_list is None else list(env_idx_list)
        if not ids:
            return []
        if len(set(ids)) != len(ids) or any(i not in self.slots for i in ids):
            raise ValueError("Unknown or duplicate environment")
        active = [self.slots[i] for i in ids]
        for episode in active:
            episode.plan_next(self.operator)
        # Equal-length action chunks with a persistent per-environment remainder.
        length = min(8, min(len(slot.pending) for slot in active))
        return [unpack_robot_state(np.stack([slot.pending.popleft() for _ in range(length)]),
                                   self.mode, self.info) for slot in active]
