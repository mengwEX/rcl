"""Metrics from Gymnasium observations and contacts. Never influence scoring."""

import numpy as np


class Episode:
    def __init__(self, task, u, obs, seed, limit, *, two_hands=False):
        self.seed, self.task, self.limit = seed, task, limit
        self.threshold = u.task.unwrapped.success_bar
        self.total = 0.0
        self.ticks = self.inside = self.longest = self.streak = self.hand_contacts = 0
        self.terminated = self.truncated = False
        self.min_head = float(u.robot.head_height())
        self.first_hit = None
        self.goal = self.box = self.initial_box = None
        self.distance = self.best = self.initial_distance = None
        self.dropped = False
        self.contacts = self._indices(u)
        self.two_hands = two_hands
        self.left_ticks = self.right_ticks = 0
        if task == "reach":
            self.goal = obs[-3:].copy()
            self.distance = float(np.linalg.norm(obs[-6:-3] - self.goal))
        elif task == "push":
            self.goal = obs[-9:-6].copy()
            self.box = self.initial_box = obs[-6:-3].copy()
            self.distance = float(np.linalg.norm(self.box - self.goal))
        self.initial_distance = self.best = self.distance

    @staticmethod
    def _indices(u):
        ids = {}
        for i, body in enumerate(u.model.geom_bodyid):
            name = u.model.body(body).name
            if name in ("left_ankle_link", "right_ankle_link", "left_ankle_roll_link", "right_ankle_roll_link"):
                ids[i] = name.split("_")[0]
            elif name.startswith(("lh_", "left_elbow", "left_hand")):
                ids[i] = "hand"
            elif name.startswith(("rh_", "right_elbow", "right_hand")):
                ids[i] = "right_hand"
            elif name == "object":
                ids[i] = "box"
            elif u.model.geom(i).name == "floor":
                ids[i] = "ground"
        return ids

    def touching(self, u, element):
        # Sample contact pairs at the end of each 20 ms control interval.
        return {self.contacts.get(int(other)) for pair in u.data.contact.geom
                for own, other in (pair, pair[::-1]) if self.contacts.get(int(own)) == element}

    def support(self, u):
        floor = self.touching(u, "ground")
        sides = floor & {"left", "right"}
        return "both" if len(sides) == 2 else next(iter(sides), "unknown")

    @property
    def done(self):
        return self.terminated or self.truncated

    def update(self, u, obs, reward, terminated, truncated, info):
        self.ticks += 1
        self.terminated, self.truncated = bool(terminated), bool(truncated)
        self.total += float(reward)
        self.min_head = min(self.min_head, float(u.robot.head_height()))
        if self.task == "stand":
            return
        if self.task == "push":
            self.box = obs[-6:-3].copy()
            self.dropped |= bool(self.box[2] < 0.85)
            touched = self.touching(u, "box")
            self.left_ticks += int("hand" in touched)
            self.right_ticks += int("right_hand" in touched)
            self.hand_contacts += int("hand" in touched or (self.two_hands and "right_hand" in touched))
        key = "hand_dist" if self.task == "reach" else "target_dist"
        self.distance = float(info[key])
        self.best = min(self.best, self.distance)
        if self.distance < 0.05:
            self.inside += 1
            self.streak += 1
            self.longest = max(self.longest, self.streak)
            if self.first_hit is None:
                self.first_hit = self.ticks
        else:
            self.streak = 0

    def summary(self):
        data = dict(
            task=self.task, seed=self.seed, ticks=self.ticks, elapsed_ms=self.ticks * 20,
            terminated=self.terminated, truncated=self.truncated,
            episode_return=self.total, success_bar=self.threshold,
            passed=self.total >= self.threshold if self.done else None,
            min_head_m=self.min_head, low_head=self.min_head < 0.5,
        )
        if self.task != "stand":
            data.update(
                goal_m=self.goal.tolist(), initial_m=self.initial_distance, final_m=self.distance,
                best_m=self.best, within_5cm_ticks=self.inside, longest_5cm_ticks=self.longest,
                first_5cm_tick=self.first_hit, started_in_goal=self.initial_distance < 0.05,
            )
        if self.task == "push":
            data.update(
                initial_box_m=self.initial_box.tolist(), final_box_m=self.box.tolist(),
                box_travel_m=float(np.linalg.norm(self.box - self.initial_box)),
                hand_contact_ticks=self.hand_contacts, dropped=self.dropped,
            )
            if self.two_hands:
                data.update(left_contact_ticks=self.left_ticks, right_contact_ticks=self.right_ticks)
        return data
