"""RCL grammar families. A host accepts only its explicitly bound profile."""

import re

PROFILE = "humanoid/0.1"  # Original mock and benchmark baseline.
SCENE_PROFILE = "humanoid/0.2"
ARM_PROFILE = "arm/0.2"
CONTACT_PROFILE = "contact_arm/0.2"  # Opt-in gripper measurements.
MOBILE_PROFILE = "mobile/0.2"  # Measured base translation in the world XY plane.
DUAL_PROFILE = "dual_arm/0.3"
CORE_OPS = frozenset({"move", "rotate", "curl", "reach", "path", "press"})
HUMANOID_OPS = CORE_OPS | {"stand", "step"}
LEGACY_OPS = frozenset({"move", "rotate", "curl", "step"})
PROFILE_NAME = re.compile(r"[a-z][a-z0-9_]*/0\.2")


def operations(profile):
    """Recognize the language version without granting any robot capabilities."""
    if profile == PROFILE:
        return LEGACY_OPS
    if profile == DUAL_PROFILE:
        return CORE_OPS | {"pose"}
    if profile == CONTACT_PROFILE:
        return CORE_OPS | {"clamp"}
    if profile == MOBILE_PROFILE:
        return CORE_OPS | {"go"}
    if profile == SCENE_PROFILE:
        return HUMANOID_OPS
    if isinstance(profile, str) and PROFILE_NAME.fullmatch(profile):
        return CORE_OPS
    return frozenset()
