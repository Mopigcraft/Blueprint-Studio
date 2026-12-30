"""The way that works for big networks: splitters in columns one behind another, belts only in the strips between them.

A column holds the splitters of one step, the belts that only pass it (`>`), and the ones on their way back to an
earlier step (`<`). Every strip is a small routing problem of its own, so the whole grows with the size, not the trouble.
"""

from __future__ import annotations

from bp_studio.balancers import clock
from bp_studio.balancers.net import Net
from bp_studio.balancers.place import _depths, cleaned, route
from bp_studio.balancers.tiles import Layout

# what stands in a column: ("s", splitter), ("e", link) a belt passing east, ("w", link) one going back west
Item = tuple[str, int]


def _columns(net: Net) -> list[list[Item]]:
    depth = _depths(net)
    steps = max(depth, default=-1) + 1
    made = {l: depth[k] for k, s in enumerate(net.splitters) for l in s[2:] if l >= 0}
    used = {l: depth[k] for k, s in enumerate(net.splitters) for l in s[:2] if l >= 0}
    columns: list[list[Item]] = [[("s", k) for k in range(len(net.splitters)) if depth[k] == x] for x in range(steps)]
    for link in range(net.links):
        start = made.get(link, -1 if link in net.inputs else None)
        end = used.get(link, steps if link in net.outputs else None)
        if start is None or end is None:
            continue
        if end > start:
            for x in range(start + 1, end):
                columns[x].append(("e", link))
        else:  # round again: back past every step between
            for x in range(end, start + 1):
                columns[x].append(("w", link))
    return columns


def _links(net: Net, item: Item, side: int) -> list[int]:
    """Links of an item on its west (0) or east (1) side."""
    kind, k = item
    if kind == "s":
        return [l for l in net.splitters[k][2 * side:2 * side + 2] if l >= 0]
    return [k]


def _order(net: Net, columns: list[list[Item]]) -> None:
    """Puts neighbours next to each other, so that belts cross little: every item goes to the middle of its neighbours."""
    where: dict[int, float] = {l: float(k) for k, l in enumerate(net.inputs)}
    for turn in range(8):
        forward = turn % 2 == 0
        side = 0 if forward else 1
        if not forward:
            where = {l: float(k) for k, l in enumerate(net.outputs)}
        for column in columns if forward else reversed(columns):
            def middle(item: Item) -> tuple[int, float]:
                mine = [where[l] for l in _links(net, item, side) if l in where]
                return (0 if item[0] == "w" else 1, sum(mine) / len(mine) if mine else 99.0)

            column.sort(key=middle)
            y = 0
            for item in column:
                for k, l in enumerate(_links(net, item, 1 - side)):
                    where[l] = y + (k if item[0] == "s" else 0)
                y += 2 if item[0] == "s" else 1


def build(net: Net, reach: int, spare: int = 0, seconds: float = 8.0, workers: int = 4, longest: int = 24) -> Layout | None:
    """`spare`: rows more than the columns need, room for the belts to get past one another."""
    columns = _columns(net)
    _order(net, columns)
    tall = max([sum(2 if i[0] == "s" else 1 for i in c) for c in columns] + [net.n, net.m])
    width = tall + spare
    west: list[dict[int, int]] = []  # column -> link -> row, on the side the link enters it from the west
    east: list[dict[int, int]] = []
    drawn: list[list[str]] = []
    unused: list[list[int]] = []  # rows of a column whose splitter side gives nothing: the tile in front stays free
    unfed: list[list[int]] = []  # the same for sides that get nothing: the tile behind stays free
    swaps: list[dict[int, int]] = []
    for column in columns:
        used = sum(2 if i[0] == "s" else 1 for i in column)
        y = (width - used + 1) // 2
        left, right, chars, free, hungry = {}, {}, ["."] * width, [], []
        for kind, k in column:
            if kind == "s":
                chars[y], chars[y + 1] = "P", "p"
                for half in (0, 1):
                    a, c = net.splitters[k][half], net.splitters[k][2 + half]
                    if a >= 0:
                        left[a] = y + half
                    else:
                        hungry.append(y + half)
                    if c >= 0:
                        right[c] = y + half
                    else:
                        free.append(y + half)
                y += 2
            else:
                chars[y] = ">" if kind == "e" else "<"
                key = k if kind == "e" else ("w", k)  # the way back is a belt of its own beside the splitter it serves
                left[key] = right[key] = y
                y += 1
        west.append(left)
        east.append(right)
        drawn.append(chars)
        unused.append(free)
        unfed.append(hungry)
        swaps.append({})
    in_row = {l: (width - net.n) // 2 + k for k, l in enumerate(net.inputs)}
    out_row = {l: (width - net.m) // 2 + k for k, l in enumerate(net.outputs)}
    parts: list[list[str]] = []
    for strip in range(len(columns) + 1):
        before = east[strip - 1] if strip else in_row
        after = west[strip] if strip < len(columns) else out_row
        terminals = []
        for key, row in before.items():
            # a belt going back goes west: it leaves the strip through this side; anything else comes in here
            link, back = (key[1], True) if isinstance(key, tuple) else (key, False)
            terminals.append((link, "out" if back else "in", 0, row))
        for key, row in after.items():
            link, back = (key[1], True) if isinstance(key, tuple) else (key, False)
            terminals.append((link, "in" if back else "out", 1, row))
        count = {l: sum(t[0] == l for t in terminals) for l, *_ in terminals}
        if any(v != 2 for v in count.values()):
            return None
        behind = unused[strip - 1] if strip else []
        ahead = unfed[strip] if strip < len(columns) else []
        for length in range(1, longest + 1):
            clock.check()
            free = [(0, y) for y in behind] + [(length - 1, y) for y in ahead]
            done = route(width, length, terminals, free, reach, seconds=seconds, workers=workers, straight=strip == 0)
            if done is not None:
                break
        else:
            return None
        parts.append(done)
        if strip < len(columns):
            parts.append(drawn[strip])  # type: ignore[arg-type]
    rows = []
    for y in range(width):
        rows.append("".join(part[y] for part in parts))
    ins = tuple(in_row[l] for l in net.inputs)
    outs = tuple(out_row[l] for l in net.outputs)
    try:
        layout = cleaned([list(r) for r in rows], ins, outs)
        layout.network()
    except ValueError:
        return None
    return _tighter(layout)


def _tighter(layout: Layout) -> Layout:
    """Takes out columns that only carry straight belts: they add length and nothing else."""
    x = 1
    while x < layout.length - 1:
        if all(row[x] in ".>" and (row[x] == "." or row[x - 1] != "." and row[x + 1] != ".") for row in layout.rows):
            cut = Layout(tuple(r[:x] + r[x + 1:] for r in layout.rows), layout.ins, layout.outs)
            try:
                net = cut.network()
                cut.mirrored().network()  # a belt drawn up to a free side of a splitter is fine one way and not the other
                if net.splitters == layout.network().splitters and net.outputs == layout.network().outputs and cut.gap <= layout.gap:
                    layout = cut
                    continue
            except ValueError:
                pass
        x += 1
    return layout
