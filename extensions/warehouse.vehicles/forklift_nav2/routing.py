"""Candidate routes and geometric travel-time estimates for built-in Nav2 missions."""

import math


def route_options(start, step):
    options = []
    for candidate, target in enumerate(step["transit"]):
        alternatives = [("direct", [target])]
        if math.dist(start[:2], target[:2]) > 20.0:
            midpoint = [(start[i] + target[i]) / 2 for i in range(2)]
            midpoint.append(math.atan2(target[1] - start[1], target[0] - start[0]))
            alternatives.append(("midpoint", [midpoint, target]))
        if step["via"] is not None:
            x, y, _ = step["via"]
            alternatives.append(("h2", [[x, y, math.atan2(target[1] - y, target[0] - x)], target]))
        for route, poses in alternatives:
            points = [start, *poses]
            options.append({
                "candidate": candidate, "route": route, "poses": poses,
                "lower_bound": sum(math.dist(a[:2], b[:2]) for a, b in zip(points, points[1:])) / 1.5,
            })
    return sorted(options, key=lambda option: option["lower_bound"])


def path_cost(poses):
    if len(poses) < 2 or not all(math.isfinite(v) for pose in poses for v in pose):
        raise ValueError("Nav2 returned an empty or nonfinite transit path")
    duration = turns = distance = 0.0
    for a, b in zip(poses, poses[1:]):
        length = math.dist(a[:2], b[:2])
        heading = abs((b[2] - a[2] + math.pi) % (2 * math.pi) - math.pi)
        if length < 1e-8:
            if heading > 1e-4:
                raise ValueError("Transit path requires an unsupported in-place turn")
            continue
        # Match the transit controller's cruise, curvature scaling and minimum speed.
        speed = max(0.15, 1.5 * min(1.0, length / (5.0 * heading))) if heading else 1.5
        duration += length / speed
        distance += length
        turns += heading
    if distance <= 0:
        raise ValueError("Nav2 returned a zero-length transit path")
    return duration, turns, distance
