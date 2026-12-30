"""One frozen RGB, language and proprioception policy for RoboDojo EE control."""

import hashlib
import json
from collections import deque
from pathlib import Path

import numpy as np
import torch
from safetensors.torch import load_file
from XPolicyLab.model_template import ModelTemplate
from XPolicyLab.utils.checkpoint_resolver import resolve_checkpoint_root
from XPolicyLab.utils.process_data import (
    get_batch_size,
    get_robot_action_dim_info,
    get_robot_state_schema,
    pack_robot_state,
    unpack_robot_state,
)

from .features import (
    FIELDS,
    HORIZON,
    LAGS,
    SIDES,
    image_features,
    proprioception,
    text_features,
)
from .motion import align, predict_programs
from .network import Policy

HERE = Path(__file__).resolve().parent


def load_policy(root, device):
    cfg = json.loads((root / "config.json").read_text(encoding="utf-8"))
    if (cfg["architecture"] != "dyadic" or cfg["horizon"] != HORIZON or
            cfg["manifest_sha256"] != hashlib.sha256((HERE / "data_manifest.json").read_bytes()).hexdigest()):
        raise ValueError("Incompatible checkpoint configuration")
    path = root / "weights.safetensors"
    if hashlib.sha256(path.read_bytes()).hexdigest() != cfg["weights_sha256"]:
        raise ValueError("Checkpoint digest mismatch")
    policy = Policy()
    policy.load_state_dict(load_file(str(path), device="cpu"), strict=True)
    return policy.eval().to(device)


class Model(ModelTemplate):
    def __init__(self, model_cfg):
        super().__init__()
        self.model_cfg = model_cfg
        self.env_cfg_type = model_cfg["env_cfg_type"]
        self.action_type = model_cfg["action_type"]
        if self.action_type != "ee" or self.env_cfg_type != "arx_x5":
            raise ValueError("RCL currently supports arx_x5 ee only")
        self.robot_action_dim_info = get_robot_action_dim_info(self.env_cfg_type)
        self.schema = get_robot_state_schema(self.action_type, self.robot_action_dim_info)
        self.action_dim = sum(self.schema.values())
        expected = {f"{side}_{key}": dim for side in SIDES
                    for key, dim in (("ee_pose", len(FIELDS)-1), ("ee_joint_state", 1))}
        if self.schema != expected or list(self.schema) != list(expected):
            raise ValueError(f"Unsupported EE packing order {self.schema}")
        self.batch_size = get_batch_size(self.env_cfg_type)
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        root = resolve_checkpoint_root(model_cfg, HERE / "checkpoints")
        self.model = load_policy(root, self.device)
        self.reset()

    def reset(self):
        self.history = {}
        self.latest = {}
        self.last_programs = {}
        self.single_id = 0

    def _update(self, obs, env_idx):
        raw = pack_robot_state(obs, self.action_type, self.robot_action_dim_info)
        state = align(raw.reshape(len(SIDES), len(FIELDS)))
        self.history.setdefault(env_idx, deque(maxlen=max(LAGS)+1)).append(state)
        # Only current RGB is needed when the next chunk is requested.
        text = (obs.get("extra_info") or {}).get("detailed_instruction") or obs.get("instruction", "")
        rgb = np.asarray(obs["vision"]["cam_head"]["color"])
        self.latest[env_idx] = (rgb, text)

    def update_obs(self, obs):
        self.single_id = int(obs.get("env_idx", 0))
        self._update(obs, self.single_id)

    def update_obs_batch(self, obs_list):
        ids = [int(obs["env_idx"]) for obs in obs_list]
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate environment in a single observation batch")
        for index, obs in zip(ids, obs_list):
            self._update(obs, index)

    def get_action(self):
        return self.get_action_batch([self.single_id])[0]

    @torch.inference_mode()
    def get_action_batch(self, env_idx_list=None):
        ids = list(range(self.batch_size)) if env_idx_list is None else list(env_idx_list)
        if not ids:
            return []
        if len(set(ids)) != len(ids) or any(i not in self.history for i in ids):
            raise ValueError("Every requested environment needs a distinct current observation")
        starts, images, states, language = [], [], [], []
        for i in ids:
            history = np.stack(self.history[i])
            starts.append(history[-1])
            rgb, text = self.latest[i]
            images.append(image_features(rgb))
            states.append(proprioception(history, [len(history)-1])[0])
            language.append(text_features(text))
        inputs = [torch.as_tensor(np.stack(rows), device=self.device) for rows in (images, states, language)]
        delta = self.model(*inputs)[0].cpu().numpy()
        result = []
        for index, (source, chunk) in zip(ids, predict_programs(np.stack(starts), delta)):
            self.last_programs[index] = source
            result.append(unpack_robot_state(chunk.reshape(HORIZON, self.action_dim), self.action_type,
                                             self.robot_action_dim_info))
        return result
