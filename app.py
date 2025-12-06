import ast
import re
from typing import Any, List, Tuple, Union

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator


MAX_EXPR_LENGTH = 3000


class ConvertRequest(BaseModel):
    expression: str

    @field_validator("expression")
    @classmethod
    def validate_expression(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Expression cannot be empty.")
        if len(v) > MAX_EXPR_LENGTH:
            raise ValueError("Expression is too long.")
        lowered = v.lower()
        forbidden = ["import ", "__", "exec", "eval", "lambda"]
        if any(w in lowered for w in forbidden):
            raise ValueError("Expression contains forbidden patterns.")
        return v.strip()


class ConvertResponse(BaseModel):
    xml_style: str
    pretty: str


COMPARE_OPS = {
    ast.Eq: "=",
    ast.NotEq: "!=",
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.In: "in",
    ast.NotIn: "not in",
}

CondExpr = Union[list, tuple]
Condition = Tuple[str, str, Any]


def to_literal(node: ast.AST) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.List):
        return [to_literal(elt) for elt in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(to_literal(elt) for elt in node.elts)
    raise ValueError("Unsupported literal in expression.")


def to_field(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        if re.match(r"^__.*__$", node.id):
            raise ValueError("Invalid field name.")
        return node.id
    raise ValueError("Unsupported field expression.")


def convert_compare(node: ast.Compare) -> Condition:
    if len(node.ops) != 1 or len(node.comparators) != 1:
        raise ValueError("Chained comparisons are not supported.")
    op = node.ops[0]
    op_str = None
    for k, v in COMPARE_OPS.items():
        if isinstance(op, k):
            op_str = v
            break
    if op_str is None:
        raise ValueError("Unsupported comparison operator.")
    field = to_field(node.left)
    value = to_literal(node.comparators[0])
    return (field, op_str, value)


def fold_boolop(symbol: str, parts: List[CondExpr]) -> CondExpr:
    if not parts:
        raise ValueError("Empty boolean expression.")
    if len(parts) == 1:
        return parts[0]
    result: CondExpr = parts[-1]
    for cond in reversed(parts[:-1]):
        result = [symbol, cond, result]
    return result


def convert_expr(node: ast.AST) -> CondExpr:
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            symbol = "&"
        elif isinstance(node.op, ast.Or):
            symbol = "|"
        else:
            raise ValueError("Unsupported boolean operator.")
        values = [convert_expr(v) for v in node.values]
        return fold_boolop(symbol, values)

    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return ["!", convert_expr(node.operand)]

    if isinstance(node, ast.Compare):
        return convert_compare(node)

    raise ValueError("Unsupported expression construct.")


def expression_to_condition(expr: str) -> CondExpr:
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        raise ValueError(f"Invalid syntax: {e}") from e
    return convert_expr(tree.body)


def is_condition(node: CondExpr) -> bool:
    return isinstance(node, tuple) and len(node) == 3


def flatten_and(node: CondExpr) -> List[CondExpr]:
    if isinstance(node, list) and node and node[0] == "&":
        left = flatten_and(node[1])
        right = flatten_and(node[2])
        return left + right
    return [node]


def collect_or_terms(node: CondExpr) -> List[CondExpr]:
    if isinstance(node, list) and node and node[0] == "|":
        return collect_or_terms(node[1]) + collect_or_terms(node[2])
    return [node]


def split_or_groups(node: CondExpr) -> List[CondExpr]:
    return collect_or_terms(node)


def format_or_group(node: CondExpr) -> List[Any]:
    """
    Flatten an OR group into ['|', cond1, cond2, ...] or similar.
    Each term inside OR can be:
      - a simple condition
      - an AND group (formatted via format_and_group)
    """
    terms = collect_or_terms(node)
    flat: List[Any] = []

    # Collect each term as a "mini group"
    groups: List[List[Any]] = []
    for t in terms:
        if is_condition(t):
            groups.append([t])
        elif isinstance(t, list) and t and t[0] == "&":
            groups.append(format_and_group(t))
        else:
            # Fallback: keep raw
            groups.append([t])

    if len(groups) == 1:
        return groups[0]

    # n groups -> n-1 '|' at start
    for _ in range(len(groups) - 1):
        flat.append("|")
    for g in groups:
        flat.extend(g)
    return flat


def format_and_group(node: CondExpr) -> List[Any]:
    """
    Format an AND group into flat XML-style:
      - Pure AND of conditions: ['&', cond1, cond2, ...]
      - AND with OR-block(s): ['&', conds..., '|', conds..., ...]
      - Single condition: [cond]
      - Otherwise: [node] (fallback).
    """
    if is_condition(node):
        return [node]

    if isinstance(node, list) and node and node[0] == "&":
        terms = flatten_and(node)
        flat: List[Any] = ["&"]
        for term in terms:
            if is_condition(term):
                flat.append(term)
            elif isinstance(term, list) and term and term[0] == "|":
                # OR inside AND: flatten into flat OR group
                flat_or = format_or_group(term)
                flat.extend(flat_or)
            else:
                flat.append(term)

        # If after '&' hanya 1 elemen, kembalikan sebagai single
        if len(flat) == 2:
            return [flat[1]]
        return flat

    return [node]


def to_xml_flat(condition: CondExpr) -> List[Any]:
    """
    Build XML-style flat list.

    OR at top:
      - Split into groups.
      - Each group formatted as AND-group (format_and_group).
      - Combine as: ['|','|', ..., group1..., group2..., ...]
    AND at top:
      - Delegate to format_and_group.
    Others:
      - [condition]
    """
    if isinstance(condition, list) and condition and condition[0] == "|":
        groups_raw = split_or_groups(condition)
        groups_flat: List[List[Any]] = [format_and_group(g) for g in groups_raw]

        if len(groups_flat) == 1:
            return groups_flat[0]

        flat_or: List[Any] = []
        for _ in range(len(groups_flat) - 1):
            flat_or.append("|")
        for g in groups_flat:
            flat_or.extend(g)
        return flat_or

    if isinstance(condition, list) and condition and condition[0] == "&":
        return format_and_group(condition)

    return [condition]


def to_xml_style_repr(condition: CondExpr) -> str:
    flat = to_xml_flat(condition)
    return repr(flat)


def format_pretty(condition: CondExpr, indent: int = 0) -> str:
    prefix = "  " * indent
    if isinstance(condition, list) and condition and condition[0] in ("&", "|"):
        op = "AND" if condition[0] == "&" else "OR"
        left = format_pretty(condition[1], indent + 1)
        right = format_pretty(condition[2], indent + 1)
        return f"{prefix}{op}\n{left}\n{right}"
    if isinstance(condition, list) and condition and condition[0] == "!":
        inner = format_pretty(condition[1], indent + 1)
        return f"{prefix}NOT\n{inner}"
    if is_condition(condition):
        field, op, value = condition
        return f"{prefix}{field} {op} {value!r}"
    return prefix + repr(condition)


app = FastAPI(title="Odoo Expression Helper Tool", version="1.0.0")


@app.post("/convert", response_model=ConvertResponse)
async def convert(req: ConvertRequest):
    try:
        condition = expression_to_condition(req.expression)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    xml_style = to_xml_style_repr(condition)
    pretty = format_pretty(condition)

    return ConvertResponse(xml_style=xml_style, pretty=pretty)


app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def root():
    return FileResponse("static/index.html")