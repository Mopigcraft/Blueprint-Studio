"""Static item-flow check: does every ingredient reach every machine, and every product its consumers?

Follows belts, undergrounds, splitters and inserters the way Factorio moves items. It answers "is it connected",
not "is it fast enough" (that is the oracle's job), but takes milliseconds, so the search can reject broken layouts.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from bp_studio.catalog import BELTS, FUEL_ITEM, MACHINES, PIPE_TUNNEL_REACH, get_fluidbox_ports, get_recipe, port_fluids
from bp_studio.models import PlacedEntity

Tile = tuple[int, int]
Spot = tuple[int, int, int]  # x, y, lane (0 = left, 1 = right, seen along the belt; machines use 0)
VEC = {0: (0, -1), 4: (1, 0), 8: (0, 1), 12: (-1, 0)}
BELT_NAMES = {b.belt_name for b in BELTS.values()}
SPLITTER_NAMES = {b.splitter_name for b in BELTS.values()}
UNDERGROUND_SPAN = {b.underground_name: b.max_underground_gap + 1 for b in BELTS.values()}


def check_flow(
    entities: list[PlacedEntity], raw_entries: dict[str, list[Tile]], allow_side_entry: bool = False, lanes: tuple[int, ...] | dict[Tile, tuple[int, ...]] = (0, 1),
    made: dict[tuple[int, int, int], dict[str, float]] | None = None,
    routes: dict[str, Any] | None = None, mixed: set[frozenset[str]] | None = None, leaves: dict[str, list[Tile]] | None = None,
) -> tuple[float, list[str]]:
    """Return `(share, problems)`.

    `share` is the part of the weakest stage that can run (1.0 = everything is connected, 0.0 = nothing comes out).
    `problems` names every machine type that cannot run: what it never receives, or that its output leads nowhere.
    The two lanes of a belt are followed separately, with the rules measured in Factorio: an inserter fills only the far
    lane (the right one when the belt runs along the inserter), and a tunnel fed from the side takes only one lane.
    With `allow_side_entry` off such a tunnel counts as blocked. `lanes` are the ones filled at the entries, the same for all or by entry.
    `made` is filled with the amounts of every product on every lane, when each machine makes 1.
    `routes` ({"exits": tiles}) is filled with "machines" and, by product, which machines each producer's output gets to
    (`routes["by_item"][item][producer] = (consumers, reaches an exit)`): what `even_supply` needs.
    `leaves` are the exits by item: stone from lava may leave there while other machines get stone from outside.
    `mixed` is filled with the items that share a lane somewhere: there the one that nobody takes in time blocks the other.
    """
    carrier: dict[Tile, PlacedEntity] = {}
    machine_at: dict[Tile, int] = {}
    machines: list[PlacedEntity] = []
    inserters: list[PlacedEntity] = []
    for e in entities:
        tiles = [(x, y) for x in range(e.x, e.x2) for y in range(e.y, e.y2)]
        if e.name in BELT_NAMES or e.name in SPLITTER_NAMES or e.name in UNDERGROUND_SPAN:
            carrier.update(dict.fromkeys(tiles, e))
        elif e.recipe:
            machine_at.update(dict.fromkeys(tiles, len(machines)))
            machines.append(e)
        elif e.role == "inserter" and "spoilage" not in e.filters:  # arms that only clear away what spoiled carry no product
            inserters.append(e)

    def outlets(t: Tile) -> list[Tile]:
        e = carrier[t]
        dx, dy = VEC[e.direction.value]
        if e.name in UNDERGROUND_SPAN and e.io_type == "input":
            for k in range(1, UNDERGROUND_SPAN[e.name] + 1):
                n = (t[0] + dx * k, t[1] + dy * k)
                o = carrier.get(n)
                if o is not None and o.name == e.name and o.direction == e.direction:
                    return [n] if o.io_type == "output" else []
            return []
        sources = [(x, y) for x in range(e.x, e.x2) for y in range(e.y, e.y2)] if e.name in SPLITTER_NAMES else [t]
        out = []
        for sx, sy in sources:
            n = (sx + dx, sy + dy)
            o = carrier.get(n)
            if o is None:
                continue
            ox, oy = VEC[o.direction.value]
            from_behind = (ox, oy) == (dx, dy)
            head_on = (ox, oy) == (-dx, -dy)
            if o.name in SPLITTER_NAMES:
                ok = from_behind
            elif o.name in UNDERGROUND_SPAN and o.io_type == "input":
                ok = from_behind or (allow_side_entry and not head_on)
            elif o.name in UNDERGROUND_SPAN:
                ok = not from_behind and not head_on
            else:
                ok = not head_on
            if ok:
                out.append(n)
        return out

    ahead = {t: outlets(t) for t in carrier}
    behind: set[Tile] = set()  # belts that something enters from behind
    beside: dict[Tile, set[Tile]] = defaultdict(set)  # belt -> tiles that run into it from the side
    for t, following in ahead.items():
        for n in following:
            (behind.add(n) if carrier[n].direction == carrier[t].direction else beside[n].add(t))

    def follow(t: Tile, lane: int) -> list[Spot]:
        """Where one lane of a belt goes on."""
        e = carrier[t]
        out = []
        for n in ahead[t]:
            o = carrier[n]
            turn = (o.direction.value - e.direction.value) % 16
            if turn == 0:
                out.append((*n, lane))
                continue
            near = 1 if turn == 4 else 0  # the lane on the side it comes from
            if o.name in UNDERGROUND_SPAN:
                # half of the tile is covered: an entrance takes the lane at its tail, an exit the one at its head
                tail = 0 if turn == 4 else 1
                if lane == (tail if o.io_type == "input" else 1 - tail):
                    out.append((*n, near))
            elif n in behind or len(beside[n]) > 1 or o.name in SPLITTER_NAMES:
                out.append((*n, near))
            else:
                out.append((*n, lane))  # a curve keeps the lanes
        return out

    picks_from: dict[Tile, list[Spot]] = defaultdict(list)  # belt tile -> where inserters taking from it drop
    takes_output: dict[int, list[Spot]] = defaultdict(list)  # machine -> where inserters emptying it drop
    for i in inserters:
        dx, dy = VEC[i.direction.value]  # points towards the pickup side
        reach = 2 if i.name == "long-handed-inserter" else 1
        pick, onto = (i.x + dx * reach, i.y + dy * reach), (i.x - dx * reach, i.y - dy * reach)
        lane = 0
        if onto in carrier:
            turn = (carrier[onto].direction.value - (i.direction.value + 8)) % 16
            lane = 0 if turn == 4 else 1
        drop = (*onto, lane)
        if pick in machine_at:
            takes_output[machine_at[pick]].append(drop)
        else:
            picks_from[pick].append(drop)

    if made is not None:
        for m, drops in takes_output.items():
            name = get_recipe(machines[m].recipe or "").results[0][0]
            flowing = [(d, 1.0 / len(drops), 0) for d in drops if d[:2] in carrier]
            while flowing:
                spot, rate, steps = flowing.pop()
                amounts = made.setdefault(spot, {})
                amounts[name] = amounts.get(name, 0.0) + rate
                after = follow(spot[:2], spot[2])
                # What goes round in circles gets less at every splitter. A ring without one never ends: it is known by a way
                # longer than all lanes there are
                if rate > 0.002 and steps < 2 * len(carrier):
                    flowing += [(n, rate / len(after), steps + 1 if len(after) == 1 else 0) for n in after]

    def lets(t: Tile, n: Tile, item: str) -> bool:
        """A splitter with a filter sends that item out on one side only, and everything else on the other."""
        e = carrier[t]
        rules = e.splitter if e.name in SPLITTER_NAMES else None
        if not rules or not rules.get("filter") or n not in ahead[t]:
            return True
        first = n[0] - VEC[e.direction.value][0] == e.x and n[1] - VEC[e.direction.value][1] == e.y  # the half further west or north
        left_first = e.direction.value in (0, 4)
        chosen = (rules.get("output_priority") == "left") == left_first
        return (item == rules["filter"]) == (first == chosen)

    needs = [{n for n, _, kind in get_recipe(m.recipe or "").ingredients if kind == "item"} | ({"nutrients"} if m.name == "biochamber" else set()) for m in machines]
    got: list[set[str]] = [set() for _ in machines]
    running = [False] * len(machines)
    seen: set[tuple[Spot, str]] = set()
    todo: list[tuple[Spot, str]] = [((*t, lane), item) for item, tiles in raw_entries.items() for t in tiles for lane in (lanes.get(t, (0, 1)) if isinstance(lanes, dict) else lanes)]
    next_spots: dict[Spot, list[Spot]] = {}
    came_from: dict[tuple[Spot, str], list[Spot]] = defaultdict(list)
    useful: set[tuple[Spot, str]] = set()  # places from which an item reaches a machine that needs it

    def start_if_fed(m: int) -> None:
        if running[m] or not needs[m] <= got[m] | set(machines[m].start):
            return
        running[m] = True
        for name, _, kind in get_recipe(machines[m].recipe or "").results:
            if kind == "item":
                todo.extend((t, name) for t in takes_output[m])

    for m in range(len(machines)):
        start_if_fed(m)
    while todo:
        spot, item = todo.pop()
        t = spot[:2]
        if t in machine_at:
            m = machine_at[t]
            if item in needs[m]:
                useful.add((spot, item))
                if item not in got[m]:
                    got[m].add(item)
                    start_if_fed(m)
            continue
        if t not in carrier or (spot, item) in seen:
            continue
        seen.add((spot, item))
        if spot not in next_spots:
            next_spots[spot] = follow(t, spot[2]) + picks_from.get(t, [])
        for n in next_spots[spot]:
            if not lets(t, n[:2], item):
                continue
            came_from[(n, item)].append(spot)
            todo.append((n, item))

    if mixed is not None:
        on_lane: dict[Spot, set[str]] = defaultdict(set)
        for spot, item in seen:
            on_lane[spot].add(item)
        mixed |= {frozenset(items) for items in on_lane.values() if len(items) > 1}

    if routes is not None:
        exits = set(routes.get("exits", ()))
        by_item: dict[str, dict[int, tuple[set[int], bool]]] = defaultdict(dict)
        for m, drops in takes_output.items():
            if not running[m]:
                continue
            for name, _, kind in get_recipe(machines[m].recipe or "").results:
                if kind != "item":
                    continue
                users: set[int] = set()
                out, walk, been = False, list(drops), set()
                while walk:
                    spot = walk.pop()
                    if spot in been:
                        continue
                    been.add(spot)
                    t = spot[:2]
                    if t in machine_at:
                        if name in needs[machine_at[t]]:
                            users.add(machine_at[t])
                        continue
                    if t not in carrier:
                        continue
                    out |= t in exits
                    if spot not in next_spots:
                        next_spots[spot] = follow(t, spot[2]) + picks_from.get(t, [])
                    walk += [n for n in next_spots[spot] if lets(t, n[:2], name)]
                by_item[name][m] = (users, out)
        routes["machines"], routes["by_item"] = machines, dict(by_item)

    useful |= {((x, y, lane), item) for item, tiles in (leaves or {}).items() for x, y in tiles for lane in (0, 1)}
    back = list(useful)
    while back:
        t, item = back.pop()
        for p in came_from.get((t, item), []):
            if (p, item) not in useful:
                useful.add((p, item))
                back.append((p, item))
    # Fuel comes from outside: chambers that make nutrients do not have to reach the ones that burn them
    consumed = {n for m in machines for n, _, kind in get_recipe(m.recipe or "").ingredients if kind == "item"}

    def is_cut_off(m: int) -> bool:
        if not takes_output[m]:
            return False  # a spare machine the Rust engine left unconnected; the others cover the demand
        products = [n for n, _, kind in get_recipe(machines[m].recipe or "").results if kind == "item" and n in consumed]
        return any(not any((t, n) in useful for t in takes_output[m]) for n in products)

    for m, e in enumerate(machines):  # what was put in by hand has to come back too, or it stands after the first craft
        running[m] = running[m] and needs[m] <= got[m]
    total: Counter[str] = Counter(m.recipe or "" for m in machines)
    idle: Counter[str] = Counter()
    missing: dict[str, set[str]] = defaultdict(set)
    cut_off: Counter[str] = Counter()
    for i, m in enumerate(machines):
        if not running[i]:
            idle[m.recipe or ""] += 1
            missing[m.recipe or ""] |= needs[i] - got[i]
        elif is_cut_off(i):
            cut_off[m.recipe or ""] += 1
    share = min((1.0 - (idle[r] + cut_off[r]) / total[r] for r in total), default=1.0)
    return share, [
        *(f"{n}x {r} never receives {', '.join(sorted(missing[r]))}" for r, n in idle.items()),
        *(f"{n}x {r} has an output that leads nowhere" for r, n in cut_off.items()),
    ]


def in_and_out(raw: dict[str, float], byproducts: dict[str, float], entities: list[PlacedEntity]) -> list[str]:
    """For the engines that lead every item on one net: a thing that is brought in and also left over (stone, with lava) would
    share a belt. The belt fills up from outside, the machines cannot put theirs on it, and everything stands."""
    solid = {n for e in entities if e.recipe for n, _, kind in get_recipe(e.recipe).results if kind == "item"}
    return [f"{n} from outside blocks the {n} that has to leave" for n in sorted(raw.keys() & byproducts.keys() & solid - {FUEL_ITEM, "spoilage"})]


def one_lane_entries(entities: list[PlacedEntity], entries: dict[str, list[Tile]]) -> set[Tile]:
    """Entries of which only one lane feeds every machine, for a tunnel that is entered from the side takes the other one out.

    Several of them on one belt share that lane: such a belt brings them half of what it can carry.
    """
    tiles = [t for at in entries.values() for t in at]
    if check_flow(entities, entries, True)[0] < 1.0:
        return set()
    return {t for t in tiles if any(check_flow(entities, entries, True, {t: (lane,)})[0] < 1.0 for lane in (0, 1))}


def check_fluids(entities: list[PlacedEntity]) -> list[str]:
    """Pipes that mix two fluids, and machines that never get a fluid made in this layout.

    With only one fluid on a side of its recipe, a machine uses all its connections on that side for it (measured in
    Factorio), unless the recipe names one (`catalog.port_fluids`). A pipe for something else must not touch any of them.
    """
    pipes = {(e.x, e.y): e for e in entities if e.name in ("pipe", "pipe-to-ground")}
    parent: dict[tuple[int, ...], tuple[int, ...]] = {}

    def root(t: tuple[int, ...]) -> tuple[int, ...]:
        parent.setdefault(t, t)
        while parent[t] != t:
            parent[t] = parent[parent[t]]
            t = parent[t]
        return t

    def opens(t: Tile, d: int) -> bool:
        return t in pipes and (pipes[t].name == "pipe" or pipes[t].direction.value == d)

    for t, e in pipes.items():
        for d, (dx, dy) in VEC.items():
            n = (t[0] + dx, t[1] + dy)
            if opens(t, d) and opens(n, (d + 8) % 16):
                parent[root(t)] = root(n)
        if e.name == "pipe-to-ground":
            d = e.direction.value
            dx, dy = VEC[d]
            for k in range(1, PIPE_TUNNEL_REACH + 1):
                other = pipes.get((t[0] - dx * k, t[1] - dy * k))
                if other is None or other.name == "pipe" or other.direction.value % 8 != d % 8:
                    continue
                if other.direction.value != d:
                    parent[root(t)] = root((other.x, other.y))
                break

    # (machine, its tile at the connection, direction, fluid, comes out)
    ports: list[tuple[PlacedEntity, Tile, int, str, bool]] = []
    for e in entities:
        if not e.recipe or e.name not in MACHINES:
            continue
        for side in ("input", "output"):
            carried = port_fluids(e.recipe, side)
            if not carried:
                continue
            for k, (x, y, d) in enumerate(get_fluidbox_ports(e.name, e.x, e.y, e.direction.value, side, getattr(e, "mirror", False))):
                if fluid := carried.get(k):
                    dx, dy = VEC[d]
                    ports.append((e, (x - dx, y - dy), d, fluid, side == "output"))
    inside = {(t, d): (*t, d) for _, t, d, _, _ in ports}
    for (t, d), node in inside.items():
        n = (t[0] + VEC[d][0], t[1] + VEC[d][1])
        if opens(n, (d + 8) % 16):
            parent[root(node)] = root(n)
        elif (n, (d + 8) % 16) in inside:
            parent[root(node)] = root(inside[(n, (d + 8) % 16)])

    carries: dict[tuple[int, ...], set[str]] = defaultdict(set)
    made: dict[tuple[int, ...], set[str]] = defaultdict(set)
    for t, e in pipes.items():
        if e.fluid_name:
            carries[root(t)].add(e.fluid_name)
    for _, t, d, fluid, out in ports:
        carries[root((*t, d))].add(fluid)
        if out:
            made[root((*t, d))].add(fluid)
    problems = [f"a pipe mixes {' and '.join(sorted(f))}" for f in carries.values() if len(f) > 1]
    brought = {e.icon_name for e in entities if e.role == "signpost" and e.icon_type == "fluid"}
    inner = set().union(*made.values()) - brought if made else set()
    fed: dict[tuple[int, str], bool] = defaultdict(bool)
    for e, t, d, fluid, out in ports:
        if not out and fluid in inner:
            fed[(id(e), fluid)] |= fluid in made[root((*t, d))]
    dry = Counter(fluid for (_, fluid), ok in fed.items() if not ok)
    return problems + [f"{n}x machines never receive {fluid}" for fluid, n in dry.items()]


def even_supply(entities: list[PlacedEntity], raw_entries: dict[str, list[Tile]], exits: list[Tile]) -> tuple[float, list[str]]:
    """Can every user of a product get its share, given which producers' belts reach which users? A product split over
    belts that each serve only some of its users starves some of them while the others back up, even when every machine
    is connected (SeezoCode's SPLIT_OUTPUT). Returns the share of the demand that can be met (1.0 = all) and what falls short.
    Rates follow the machines' speed and recipes; modules are the same everywhere and leave the shares as they are."""
    routes: dict[str, Any] = {"exits": exits}
    check_flow(entities, raw_entries, True, routes=routes)
    machines = routes.get("machines", [])

    def rate(m: PlacedEntity, item: str, side: str) -> float:
        r = get_recipe(m.recipe or "")
        speed = MACHINES[m.name].crafting_speed if m.name in MACHINES else 1.0
        amount = sum(a for n, a, _ in (r.results if side == "out" else r.ingredients) if n == item)
        return speed * amount / r.energy_required

    worst, short = 1.0, []
    for item, producers in routes.get("by_item", {}).items():
        users = sorted({u for us, _ in producers.values() for u in us})
        supply = {p: rate(machines[p], item, "out") for p in producers}
        demand = {u: rate(machines[u], item, "in") for u in users}
        need = sum(demand.values())
        if need <= 0:
            continue
        spare = sum(supply.values()) - need
        if spare < -1e-6:
            continue  # short in total: a matter of machine counts, not of belts
        # The exit takes what is left; producers that reach no user and no exit are wasted
        sink = {p for p, (_, out) in producers.items() if out}
        got = _max_flow(supply, demand, {p: us for p, (us, _) in producers.items()}, sink, spare)
        share = got / need
        if share < worst:
            worst = share
        if share < 0.97:
            short.append(f"{item}: its belts let only {share:.0%} of what its users need through")
    return worst, short


def _max_flow(supply: dict[int, float], demand: dict[int, float], links: dict[int, set[int]], to_exit: set[int], exit_room: float) -> float:
    """Flow from producers to users along the belts that join them (Edmonds-Karp on a few dozen nodes): what the users get."""
    src, dst, exit_node = -1, -2, -3
    cap: dict[int, dict[int, float]] = defaultdict(lambda: defaultdict(float))
    for p, s in supply.items():
        cap[src][("p", p)] += s  # type: ignore[index]
        for u in links.get(p, ()):
            cap[("p", p)][("u", u)] += float("inf")  # type: ignore[index]
        if p in to_exit:
            cap[("p", p)][exit_node] += float("inf")  # type: ignore[index]
    for u, d in demand.items():
        cap[("u", u)][dst] += d  # type: ignore[index]
    got = 0.0
    while True:
        parent: dict[Any, Any] = {src: None}
        queue = [src]
        while queue and dst not in parent:
            a = queue.pop(0)
            for b, c in cap[a].items():
                if c > 1e-9 and b not in parent:
                    parent[b] = a
                    queue.append(b)
        if dst not in parent:
            return got
        path, b = [], dst
        while parent[b] is not None:
            path.append((parent[b], b))
            b = parent[b]
        push = min(cap[a][b] for a, b in path)
        for a, b in path:
            cap[a][b] -= push
            cap[b][a] += push
        got += push


def inserter_share(entities: list[PlacedEntity], need: dict[str, float], speed: dict[str, float]) -> float:
    """The part of the planned work that the inserters can bring in: 1.0 when every machine gets enough.

    `need`: solid items per second that one machine of each recipe takes, as planned. `speed`: items per second of
    each kind of inserter. An inserter that takes from a belt with two items carries both, so only the sum is compared.
    The free engine leaves out an inserter it has no room for; then a chemical plant making sulfuric acid gets one arm
    for five sulfur a second and makes 44% of the plan (2026-12-16).
    """
    machine_at: dict[Tile, int] = {}
    machines: list[PlacedEntity] = []
    for e in entities:
        if e.recipe:
            for x in range(e.x, e.x2):
                for y in range(e.y, e.y2):
                    machine_at[(x, y)] = len(machines)
            machines.append(e)
    brought = [0.0] * len(machines)
    for i in entities:
        if i.role != "inserter":
            continue
        dx, dy = VEC[i.direction.value]  # points towards the pickup side
        reach = 2 if i.name == "long-handed-inserter" else 1
        onto = (i.x - dx * reach, i.y - dy * reach)
        if onto in machine_at:
            brought[machine_at[onto]] += speed.get(i.name, 0.0)
    share = 1.0
    for k, m in enumerate(machines):
        want = need.get(m.recipe or "", 0.0)
        if want > 1e-9:
            share = min(share, brought[k] / want)
    return min(1.0, share)
