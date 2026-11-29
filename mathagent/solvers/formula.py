"""Restricted scalar expressions with vectorized evaluation and reverse-mode derivatives."""

from __future__ import annotations
import ast
import keyword
from collections.abc import Mapping
from dataclasses import dataclass
import numpy as np
from mathagent.core.lp_types import FloatArray


class FormulaError(ValueError):
    def __init__(self, message: str, position: int = 0):
        super().__init__(message)
        self.position = position


@dataclass(frozen=True, slots=True)
class Node:
    op: str
    position: int
    left: int = -1
    right: int = -1
    number: float = 0.0
    name: str = ""


@dataclass(frozen=True, slots=True)
class Formula:
    nodes: tuple[Node, ...]
    symbols: tuple[str, ...]

    @classmethod
    def compile(cls, source: str, symbols: tuple[str, ...]) -> Formula:
        funcs = {"exp", "log", "sin", "cos"}
        if len(set(symbols)) != len(symbols) or any(
            not s.isidentifier() or keyword.iskeyword(s) or s in funcs for s in symbols
        ):
            raise FormulaError("变量名必须是互异的合法标识符，且不能占用函数名")
        if len(source) > 32768 or "\n" in source:
            raise FormulaError("公式须为单行且不超过 32768 字符")
        try:
            root = ast.parse(source, mode="eval").body
        except (SyntaxError, RecursionError, ValueError) as exc:
            raise FormulaError(
                "公式语法错误", max(0, (getattr(exc, "offset", 1) or 1) - 1)
            ) from exc
        nodes: list[Node] = []
        encoded = source.encode()

        def visit(n: ast.expr, depth: int) -> int:
            pos = len(encoded[: n.col_offset].decode())
            if depth > 192 or len(nodes) > 4096:
                raise FormulaError("公式过于复杂", pos)
            if isinstance(n, ast.Name) and n.id in symbols:
                item = Node("var", pos, name=n.id)
            elif isinstance(n, ast.Constant) and type(n.value) in (int, float):
                try:
                    value = float(n.value)
                except OverflowError as exc:
                    raise FormulaError("常量超出范围", pos) from exc
                if not np.isfinite(value):
                    raise FormulaError("常量超出范围", pos)
                item = Node("num", pos, number=value)
            elif isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.USub, ast.UAdd)):
                item = Node(
                    "scale",
                    pos,
                    visit(n.operand, depth + 1),
                    number=-1 if isinstance(n.op, ast.USub) else 1,
                )
            elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Pow):
                power = n.right
                sign = 1
                if isinstance(power, ast.UnaryOp) and isinstance(
                    power.op, (ast.USub, ast.UAdd)
                ):
                    sign = -1 if isinstance(power.op, ast.USub) else 1
                    power = power.operand
                if (
                    not isinstance(power, ast.Constant)
                    or type(power.value) not in (int, float)
                    or abs(power.value) > 1e6
                ):
                    raise FormulaError("幂指数须为有限常数且绝对值不超过一百万", pos)
                item = Node(
                    "pow",
                    pos,
                    visit(n.left, depth + 1),
                    number=sign * float(power.value),
                )
            elif isinstance(n, ast.BinOp) and isinstance(
                n.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)
            ):
                item = Node(
                    type(n.op).__name__,
                    pos,
                    visit(n.left, depth + 1),
                    visit(n.right, depth + 1),
                )
            elif (
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Name)
                and n.func.id in funcs
                and len(n.args) == 1
                and not n.keywords
            ):
                item = Node(n.func.id, pos, visit(n.args[0], depth + 1))
            else:
                raise FormulaError("未知符号或不支持的运算", pos)
            nodes.append(item)
            return len(nodes) - 1

        visit(root, 0)
        return cls(tuple(nodes), symbols)

    def evaluate(
        self,
        values: Mapping[str, float | FloatArray],
        *,
        differentiate: tuple[str, ...],
    ) -> tuple[FloatArray, FloatArray]:
        results: list[FloatArray] = []
        edges: list[list[tuple[int, FloatArray | float]]] = []
        try:
            shape = np.broadcast_shapes(*(np.shape(values[s]) for s in self.symbols))
        except (KeyError, ValueError) as exc:
            raise FormulaError("变量未绑定或形状不兼容") from exc
        node = self.nodes[0]
        try:
            with np.errstate(over="raise", invalid="raise", divide="raise"):
                for node in self.nodes:
                    da: float | FloatArray
                    db: float | FloatArray
                    d: float | FloatArray
                    op = node.op
                    links: list[tuple[int, FloatArray | float]] = []
                    if op == "var":
                        v = np.asarray(values[node.name], dtype=float)
                    elif op == "num":
                        v = np.asarray(node.number)
                    else:
                        a = results[node.left]
                        if node.right >= 0:
                            b = results[node.right]
                            if op == "Add":
                                v = a + b
                                da = 1.0
                                db = 1.0
                            elif op == "Sub":
                                v = a - b
                                da = 1.0
                                db = -1.0
                            elif op == "Mult":
                                v = a * b
                                da = b
                                db = a
                            else:
                                v = a / b
                                da = 1.0 / b
                                db = -v / b
                            links = [(node.left, da), (node.right, db)]
                        else:
                            if op == "scale":
                                v = a * node.number
                                d = node.number
                            elif op == "pow":
                                v = a**node.number
                                d = (
                                    0.0
                                    if node.number == 0
                                    else node.number * a ** (node.number - 1)
                                )
                            elif op == "exp":
                                v = np.exp(a)
                                d = v
                            elif op == "log":
                                v = np.log(a)
                                d = 1.0 / a
                            elif op == "sin":
                                v = np.sin(a)
                                d = np.cos(a)
                            else:
                                v = np.cos(a)
                                d = -np.sin(a)
                            links = [(node.left, d)]
                    results.append(v)
                    edges.append(links)
                adj: list[FloatArray] = [np.asarray(0.0) for _ in results]
                adj[-1] = np.asarray(1.0)
                gradient = np.zeros((*shape, len(differentiate)))
                slots = {name: i for i, name in enumerate(differentiate)}
                for i in reversed(range(len(results))):
                    node = self.nodes[i]
                    if node.op == "var" and node.name in slots:
                        gradient[..., slots[node.name]] += adj[i]
                    for j, dv in edges[i]:
                        adj[j] = adj[j] + adj[i] * dv
                value = np.broadcast_to(results[-1], shape)
                if not np.isfinite(value).all() or not np.isfinite(gradient).all():
                    raise FloatingPointError()
                return value, gradient
        except (FloatingPointError, OverflowError) as exc:
            raise FormulaError("公式值或导数超出定义域", node.position) from exc
