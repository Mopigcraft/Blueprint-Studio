"""A small stand-in for OR-Tools CP-SAT, solved by HiGHS: only the part of `cp_model` Blueprint Studio uses.

OR-Tools does not run in the browser; HiGHS does (highs-js, WebAssembly). Every model of the program is linear with
whole numbers (yes/no and integer variables, sums, <=, >=, ==, at least one of, minimise or maximise), so it is
written out in the CPLEX LP format and handed to `SOLVE(lp_text, options_json) -> result_json`, which `bp_studio.web`
sets to highs-js. On the desktop the program keeps OR-Tools; this module is used only when it is put in its place.
"""

from __future__ import annotations

import json
import math
from types import SimpleNamespace
from typing import Any, Callable, Iterable

UNKNOWN, MODEL_INVALID, FEASIBLE, INFEASIBLE, OPTIMAL = 0, 1, 2, 3, 4

SOLVE: Callable[[str, str], str] | None = None


class LinearExpr:
    __slots__ = ("terms", "const")

    def __init__(self, terms: dict[int, float] | None = None, const: float = 0.0) -> None:
        self.terms = terms or {}
        self.const = const

    @staticmethod
    def of(v: Any) -> "LinearExpr":
        return v if isinstance(v, LinearExpr) else LinearExpr({}, float(v))

    def _join(self, other: Any, k: float) -> "LinearExpr":
        o = LinearExpr.of(other)
        terms = dict(self.terms)
        for i, c in o.terms.items():
            terms[i] = terms.get(i, 0.0) + k * c
        return LinearExpr(terms, self.const + k * o.const)

    def __add__(self, other: Any) -> "LinearExpr":
        return self._join(other, 1.0)

    __radd__ = __add__

    def __sub__(self, other: Any) -> "LinearExpr":
        return self._join(other, -1.0)

    def __rsub__(self, other: Any) -> "LinearExpr":
        return LinearExpr.of(other)._join(self, -1.0)

    def __mul__(self, k: Any) -> "LinearExpr":
        if isinstance(k, LinearExpr):
            raise TypeError("only linear models")
        return LinearExpr({i: c * k for i, c in self.terms.items()}, self.const * k)

    __rmul__ = __mul__

    def __neg__(self) -> "LinearExpr":
        return self * -1

    def __le__(self, other: Any) -> "Constraint":  # type: ignore[override]
        return Constraint(self - other, None, 0.0)

    def __ge__(self, other: Any) -> "Constraint":  # type: ignore[override]
        return Constraint(self - other, 0.0, None)

    def __eq__(self, other: Any) -> "Constraint":  # type: ignore[override]
        return Constraint(self - other, 0.0, 0.0)

    __hash__ = object.__hash__


class IntVar(LinearExpr):
    __slots__ = ("index", "lb", "ub", "boolean", "name")

    def __init__(self, index: int, lb: int, ub: int, boolean: bool, name: str) -> None:
        super().__init__({index: 1.0}, 0.0)
        self.index, self.lb, self.ub, self.boolean, self.name = index, lb, ub, boolean, name


class Constraint:
    """lo <= expr <= hi (None: no limit on that side)."""

    def __init__(self, expr: LinearExpr, lo: float | None, hi: float | None) -> None:
        self.expr, self.lo, self.hi = expr, lo, hi

    def only_enforce_if(self, *_: Any) -> "Constraint":
        raise NotImplementedError("only_enforce_if is not supported")

    OnlyEnforceIf = only_enforce_if


class CpModel:
    def __init__(self) -> None:
        self.vars: list[IntVar] = []
        self.cons: list[Constraint] = []
        self.objective = LinearExpr()
        self.maximise = False

    def new_int_var(self, lb: int, ub: int, name: str = "") -> IntVar:
        v = IntVar(len(self.vars), int(lb), int(ub), False, name)
        self.vars.append(v)
        return v

    def new_bool_var(self, name: str = "") -> IntVar:
        v = IntVar(len(self.vars), 0, 1, True, name)
        self.vars.append(v)
        return v

    def add(self, con: Constraint) -> Constraint:
        if isinstance(con, bool):  # a comparison Python worked out itself, e.g. two numbers
            if not con:
                self.cons.append(Constraint(LinearExpr({}, 1.0), None, 0.0))  # 1 <= 0: cannot be met
            return Constraint(LinearExpr(), None, None)
        self.cons.append(con)
        return con

    def add_bool_or(self, literals: Iterable[LinearExpr]) -> Constraint:
        return self.add(sum(literals, LinearExpr()) >= 1)

    def minimize(self, expr: Any) -> None:
        self.objective, self.maximise = LinearExpr.of(expr), False

    def maximize(self, expr: Any) -> None:
        self.objective, self.maximise = LinearExpr.of(expr), True

    def add_hint(self, *_: Any) -> None:
        pass

    NewIntVar, NewBoolVar, Add, AddBoolOr = new_int_var, new_bool_var, add, add_bool_or
    Minimize, Maximize, AddHint = minimize, maximize, add_hint

    def lp(self) -> str:
        """The model in the CPLEX LP format."""

        def side(terms: dict[int, float]) -> str:
            out = [f"{'-' if c < 0 else '+'} {abs(c):.12g} x{i}" for i, c in terms.items() if c != 0]
            return " ".join(out) if out else "0 x0"

        lines = ["Maximize" if self.maximise else "Minimize", f" obj: {side(self.objective.terms)}", "Subject To"]
        n = 0
        for con in self.cons:
            body, k = side(con.expr.terms), -con.expr.const
            if con.lo is not None and con.hi is not None and con.lo == con.hi:
                lines.append(f" c{n}: {body} = {con.lo + k:.12g}")
                n += 1
                continue
            if con.lo is not None:
                lines.append(f" c{n}: {body} >= {con.lo + k:.12g}")
                n += 1
            if con.hi is not None:
                lines.append(f" c{n}: {body} <= {con.hi + k:.12g}")
                n += 1
        if n == 0:
            lines.append(" c0: 0 x0 >= 0")
        lines.append("Bounds")
        lines += [f" {v.lb} <= x{v.index} <= {v.ub}" for v in self.vars if not v.boolean]
        ints = [f"x{v.index}" for v in self.vars if not v.boolean]
        bins = [f"x{v.index}" for v in self.vars if v.boolean]
        if ints:
            lines += ["General", " " + " ".join(ints)]
        if bins:
            lines += ["Binary", " " + " ".join(bins)]
        lines.append("End")
        return "\n".join(lines)


class CpSolver:
    def __init__(self) -> None:
        self.parameters = SimpleNamespace(max_time_in_seconds=60.0, num_workers=1, random_seed=0)
        self.values: dict[int, float] = {}
        self.status = UNKNOWN

    def solve(self, model: CpModel) -> int:
        if SOLVE is None:
            raise RuntimeError("no solver: bp_studio.milp.SOLVE is not set")
        if not model.vars:
            model.new_int_var(0, 0)
        options = {"time_limit": float(max(0.05, self.parameters.max_time_in_seconds)), "output_flag": False,
                   "random_seed": int(self.parameters.random_seed) % 2_147_483_647}
        try:
            result = json.loads(SOLVE(model.lp(), json.dumps(options)))
        except Exception:  # noqa: BLE001  a model HiGHS cannot read counts as one with no answer
            self.status = MODEL_INVALID
            return self.status
        columns = result.get("Columns") or {}
        values = {int(name[1:]): col.get("Primal") for name, col in columns.items() if name.startswith("x")}
        found = bool(values) and all(isinstance(v, (int, float)) and math.isfinite(v) for v in values.values())
        status = str(result.get("Status", ""))
        if status == "Optimal":
            self.status = OPTIMAL
        elif "nfeasible" in status:
            self.status = INFEASIBLE
        elif found and "limit" in status.lower() and math.isfinite(float(result.get("ObjectiveValue") or math.inf)):
            self.status = FEASIBLE
        else:
            self.status = UNKNOWN
        self.values = {i: float(v) for i, v in values.items()} if self.status in (OPTIMAL, FEASIBLE) else {}
        return self.status

    def value(self, expr: Any) -> int:
        e = LinearExpr.of(expr)
        return int(round(e.const + sum(c * self.values.get(i, 0.0) for i, c in e.terms.items())))

    Solve, Value = solve, value
