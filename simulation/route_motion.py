"""Distance-conserving ALV travel with a stop at the end of each leg (SI units)."""
from math import isfinite, sqrt


def exit_caps(route, loaded, motion, mode):
    """Plan backwards. The cap at a boundary depends on all downstream segments.

    'flexsim' keeps the entry-based response to intermediate speed changes.
    'anticipate' also enforces the next segment's speed limit at its entrance.
    In both modes the last exit speed is zero.
    """
    caps = [0.0] * len(route)
    cap2 = 0.0
    for i in range(len(route) - 1, -1, -1):
        seg = route[i]
        caps[i] = sqrt(cap2)
        cap2 += 2 * motion["dec"] * seg.distance
        if mode == "anticipate" and seg.distance > 0:
            limit = min(motion["max_speed"], seg.speed_limit(loaded))
            cap2 = min(cap2, limit * limit)
    return caps


def segment_phases(distance, entry, limit, exit_cap, acc, dec):
    """Return (seconds, initial speed, final speed) for each constant-acceleration phase.

    An isolated segment can be too short to reach the requested speed. In that
    case return the physically reachable speed, never time beyond the segment.
    """
    if not all(map(isfinite, (distance, entry, limit, exit_cap, acc, dec))):
        raise ValueError("Non-finite motion input")
    if min(distance, entry, exit_cap) < 0 or min(acc, dec) <= 0:
        raise ValueError("Invalid distance, speed or acceleration")
    if distance == 0:
        return ()
    if limit <= 0:
        raise ValueError("Positive distance requires a positive speed limit")

    phases = []
    target = min(limit, exit_cap)
    if entry > target:
        braking = (entry**2 - target**2) / (2 * dec)
        if braking >= distance - 1e-12:
            end = target if braking <= distance + 1e-12 else sqrt(entry**2 - 2 * dec * distance)
            return ((2 * distance / (entry + end), entry, end),)

    # A slow segment may be entered above its limit in the reference model.
    if entry > limit:
        phases.append(((entry - limit) / dec, entry, limit))
        distance -= (entry**2 - limit**2) / (2 * dec)
        entry = limit

    reachable = sqrt(entry**2 + 2 * acc * distance)
    end = min(target, reachable)
    peak2 = (2 * acc * dec * distance + dec * entry**2 + acc * end**2) / (acc + dec)
    peak = max(entry, end, min(limit, sqrt(peak2)))
    cruise = distance - (peak**2 - entry**2) / (2 * acc) - (peak**2 - end**2) / (2 * dec)
    if peak > entry:
        phases.append(((peak - entry) / acc, entry, peak))
    if cruise > 0:
        phases.append((cruise / peak, peak, peak))
    if peak > end:
        phases.append(((peak - end) / dec, peak, end))
    return tuple(phases)


def segment_time(distance, entry, limit, exit_cap, acc, dec):
    phases = segment_phases(distance, entry, limit, exit_cap, acc, dec)
    return sum(dt for dt, _, _ in phases), phases[-1][2] if phases else entry
