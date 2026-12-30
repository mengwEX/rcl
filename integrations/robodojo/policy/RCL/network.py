"""A shared vision-language policy that predicts dyadic pose corrections."""

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from .features import HORIZON, IMAGE_WH, SCALE, SIDES, STATE_WIDTH, TEXT_WIDTH

OUT = len(SIDES) * len(SCALE)
NODES = [(8, 8), (4, 4), (2, 2), (6, 2), (1, 1), (3, 1), (5, 1), (7, 1)]
# Physical scales for mid-segment deviations at each refinement level.
UNITS = {8: (0.05, 0.2, 0.2), 4: (0.01, 0.04, 0.06),
         2: (0.003, 0.012, 0.025), 1: (0.001, 0.004, 0.012)}


def basis():
    """Map hierarchical endpoint and midpoint coefficients to uniform 25 Hz targets."""
    ticks = np.arange(1, HORIZON + 1)
    hats, scale = [], []
    for center, radius in NODES:
        hats.append(np.maximum(0, 1 - abs(ticks-center)/radius))
        xyz, rot, grip = UNITS[radius]
        scale.append([xyz]*3 + [rot]*3 + [grip])
    return np.stack(hats, axis=1).astype(np.float32), np.array(scale, np.float32)


def coefficients(deltas):
    """Ground truth at a node depends only on its own and its two parent knots."""
    x = np.concatenate([np.zeros_like(deltas[:, :1]), deltas], axis=1)
    parts = [x[:, HORIZON]]
    for tick, stride in NODES[1:]:
        parts.append(x[:, tick] - (x[:, tick-stride]+x[:, tick+stride])*0.5)
    return np.stack(parts, axis=1) / basis()[1][:, None, :]


def block(inp, out, kernel, stride):
    return nn.Sequential(nn.Conv2d(inp, out, kernel, stride, padding=kernel//2, bias=False),
                         nn.BatchNorm2d(out), nn.SiLU())


class Residual(nn.Module):
    def __init__(self, size):
        super().__init__()
        self.layers = nn.Sequential(nn.LayerNorm(size), nn.Linear(size, size*2),
                                    nn.SiLU(), nn.Linear(size*2, size))

    def forward(self, x):
        return x + self.layers(x)


class Policy(nn.Module):
    """One set of weights across instructions. No lookup or task routing."""

    def __init__(self, dense_ablation=False):
        super().__init__()
        self.dense_ablation = dense_ablation
        self.visual = nn.Sequential(
            block(3, 32, 5, 3), block(32, 48, 3, 2), block(48, 64, 3, 2),
            block(64, 64, 3, 1), block(64, 24, 1, 1),
            nn.Flatten(), nn.Linear(24*(IMAGE_WH[0]//12)*(IMAGE_WH[1]//12), 192),
            nn.LayerNorm(192), nn.SiLU())
        self.text = nn.Sequential(nn.Linear(TEXT_WIDTH, 96), nn.LayerNorm(96), nn.SiLU())
        self.proprio = nn.Sequential(nn.Linear(STATE_WIDTH, 256), nn.LayerNorm(256), nn.SiLU(),
                                     Residual(256))
        self.fusion = nn.Sequential(nn.Linear(192+96+256, 384), Residual(384), Residual(384),
                                    nn.LayerNorm(384), nn.SiLU())
        self.coarse = nn.Linear(384, OUT * 2)
        self.refine = nn.Sequential(nn.Linear(384 + OUT*2, 256), nn.SiLU(),
                                    nn.Linear(256, OUT * (HORIZON-2)))
        hats, scale = basis()
        self.register_buffer("hats", torch.tensor(hats), persistent=False)
        self.register_buffer("units", torch.tensor(scale[:, None]), persistent=False)
        self.register_buffer("scale", torch.tensor(SCALE), persistent=False)

    def forward(self, rgb, state, text):
        vision = self.visual(rgb.permute(0, 3, 1, 2).float() / 127.5 - 1)
        context = self.fusion(torch.cat([vision, self.text(text), self.proprio(state)], dim=1))
        coarse = self.coarse(context)
        detail = self.refine(torch.cat([context, coarse], dim=1))
        raw = torch.cat([coarse, detail], dim=1).float().view(-1, HORIZON, len(SIDES), len(SCALE))
        if self.dense_ablation:
            return raw * self.units[0], raw
        knots = raw * self.units
        # Keep the geometric reconstruction in full precision during mixed precision training.
        with torch.autocast(device_type=rgb.device.type, enabled=False):
            curve = torch.matmul(self.hats, knots.flatten(2)).view_as(raw)
        return curve, raw

    def loss(self, prediction, target, knots):
        curve, raw = prediction
        diff = F.smooth_l1_loss(curve / self.units[0], target / self.units[0],
                                beta=0.06, reduction="none")
        # Keep the supervision present on stationary arms, up-weight movement onset.
        motion = ((target[:, -1] / self.scale).abs().amax(dim=2) > 0.04).float()
        dense_loss = (diff * (1 + motion[:, None, :, None])).mean()
        labels = target / self.units[0] if self.dense_ablation else knots
        refinement_loss = F.smooth_l1_loss(raw, labels, beta=0.1)
        return dense_loss + 0.15 * refinement_loss
