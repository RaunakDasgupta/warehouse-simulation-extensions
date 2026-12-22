"""Who waits for whom (architecture slides 32 and 100): a circle in it is a deadlock, whatever its length. Pure Python."""


def circles(waits):
    """The circles in {vehicle: the vehicles it waits for}, each as [a, b, ...]: a waits for b, ..., the last one for a. Of the circles
    through one vehicle the shortest is given; breaking it uncovers any other."""
    found = {}
    for start in sorted(waits):
        paths, seen = [[start]], {start}
        while paths:
            path = paths.pop(0)
            ahead = waits.get(path[-1], ())
            if start in ahead:
                found.setdefault(frozenset(path), path)
                break
            for other in sorted(set(ahead) - seen):
                seen.add(other)
                paths.append([*path, other])
    return list(found.values())
