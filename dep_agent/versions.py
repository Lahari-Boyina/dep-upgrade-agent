"""Version helpers: classify a bump as patch / minor / major."""
from __future__ import annotations

import re
from typing import Tuple


def _parts(v: str) -> Tuple[int, int, int]:
    nums = [int(x) for x in re.findall(r"\d+", v.split("-")[0].split("+")[0])[:3]]
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2]


def bump_type(current: str, target: str) -> str:
    c, t = _parts(current), _parts(target)
    if t[0] != c[0]:
        return "major"
    if t[1] != c[1]:
        return "minor"
    return "patch"


def is_newer(current: str, target: str) -> bool:
    try:
        from packaging.version import Version
        return Version(target) > Version(current)
    except Exception:
        return _parts(target) > _parts(current)
