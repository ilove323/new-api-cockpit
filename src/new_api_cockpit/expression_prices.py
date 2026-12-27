"""Static tariff extraction. Parse the price structure, never run an expression."""

import ast
import json
import re
from decimal import Decimal, DecimalException

# Preserve API and spreadsheet order. Keep the total cache write count separate.
DIMENSIONS = {
    "p": ("input_price", "input_tokens", "输入"),
    "c": ("output_price", "output_tokens", "输出"),
    "cr": ("cache_price", "cache_read_tokens", "缓存读"),
    "cc": ("write_price", "write_short_tokens", "普通缓存写入"),
    "cc1h": ("write_1h_price", "write_1h_tokens", "1小时缓存写入"),
    "cc12h": ("write_12h_price", "write_12h_tokens", "12小时缓存写入"),
    "img": ("image_input_price", "image_input_tokens", "图片输入"),
    "img_cr": ("image_cache_price", "image_cache_tokens", "图片缓存读"),
    "img_o": ("image_output_price", "image_output_tokens", "图片输出"),
    "ai": ("audio_input_price", "audio_input_tokens", "音频输入"),
    "ao": ("audio_output_price", "audio_output_tokens", "音频输出"),
}
PRICE_VARS = {k: v[0] for k, v in DIMENSIONS.items()}
PRICE_FIELDS = tuple(PRICE_VARS.values())
EXTRA_COUNTS = tuple(v[1] for v in list(DIMENSIONS.values())[3:]) + ("image_count",)
NUMBER = r"(?:\d+(?:\.\d*)?|\.\d+)"
STRING = r'"(?:[^"\\]|\\.)*"'
PART = re.compile(STRING + r"|[()?:*,]")
LIMIT = 48


class Unsupported(ValueError):
    pass


def _operators(s):
    depth = 0
    for match in PART.finditer(s):
        symbol = match[0]
        if symbol == "(":
            depth += 1
        elif symbol == ")":
            depth -= 1
            if depth == 0:
                yield match.start(), ")"
        elif depth == 0 and symbol[0] != '"':
            yield match.start(), symbol
        if not 0 <= depth <= LIMIT:
            raise Unsupported("括号层级异常")
    if depth:
        raise Unsupported("括号未闭合")


def _trim(s):
    s = s.strip()
    while s.startswith("(") and next(_operators(s), None) == (len(s) - 1, ")"):
        s = s[1:-1].strip()
    return s


def _linear(s):
    """Symbolic coefficients only: no calls, indexing, attributes or executable code."""
    if len(s) > 4096 or not re.fullmatch(r"[a-zA-Z_0-9.\s+*/()-]+", s):
        raise Unsupported("动态价格，不能归为固定单价")
    s = " ".join(s.split())

    def visit(node, level):
        if level > LIMIT:
            raise Unsupported("价格项过多")
        if isinstance(node, ast.Name):
            if node.id not in PRICE_VARS:
                raise Unsupported("未知计价变量：" + node.id[:48])
            return {node.id: Decimal(1)}
        if isinstance(node, ast.Constant):
            raw = ast.get_source_segment(s, node)
            if len(raw) <= 48 and re.fullmatch(NUMBER, raw):
                return {"": Decimal(raw)}
        if isinstance(node, ast.BinOp):
            a, b = visit(node.left, level + 1), visit(node.right, level + 1)
            if isinstance(node.op, (ast.Add, ast.Sub)):
                for k, v in b.items():
                    a[k] = a.get(k, Decimal(0)) + (
                        v if isinstance(node.op, ast.Add) else -v
                    )
                return a
            if isinstance(node.op, ast.Mult) and set(a) == {""}:
                a, b = b, a
            if set(b) == {""} and isinstance(node.op, (ast.Mult, ast.Div)):
                factor = b[""] if isinstance(node.op, ast.Mult) else 1 / b[""]
                return {k: x * factor for k, x in a.items()}
        raise Unsupported("非线性计价，不能归为固定单价")

    values = visit(ast.parse(s, mode="eval").body, 0)
    if "" in values or any(
        x < 0 or x.adjusted() > 48 or x.adjusted() < -64 for x in values.values()
    ):
        raise Unsupported("含常数费用或无效单价")
    return {PRICE_VARS[k]: v for k, v in values.items()}


def _inverse(cond):
    m = re.fullmatch(r"(len|\w+)\s*(<=|>=|>|<|==|!=)\s*(\d+)", cond)
    if not m:
        return f"!({cond})"
    return (
        f"{m[1]} "
        + {"<=": ">", "<": ">=", ">=": "<", ">": "<=", "==": "!=", "!=": "=="}[m[2]]
        + f" {m[3]}"
    )


def _branches(s, conditions=(), rules=(), depth=0):
    if depth > 24:
        raise Unsupported("档位嵌套过深")
    s = _trim(s)
    ops = list(_operators(s))
    ternary = 0
    for index, op in ops:
        if op == "?":
            if not ternary:
                split = index
            ternary += 1
        elif op == ":" and ternary:
            ternary -= 1
            if not ternary:
                cond = s[:split].strip()
                if not cond:
                    raise Unsupported("档位条件缺失")
                yield from _branches(
                    s[split + 1 : index], conditions + (cond,), rules, depth + 1
                )
                yield from _branches(
                    s[index + 1 :], conditions + (_inverse(cond),), rules, depth + 1
                )
                return
    if ternary:
        raise Unsupported("档位条件不完整")
    # New API's request multipliers wrap the base tariff. The actual decision
    # comes from request_rules in the log, not a replay of the request.
    stars = [i for i, op in ops if op == "*"]
    if stars and "?" in s:
        i = stars[-1]
        tail = _trim(s[i + 1 :])
        if "?" in tail and not re.search(r"\btier\s*\(", tail):
            yield from _branches(s[:i], conditions, (tail,) + rules, depth + 1)
            return
    image = False
    if stars and s[stars[-1] + 1 :].strip() == "image_count":
        image = True
        s = _trim(s[: stars[-1]])
    name = ""
    t = re.match(r"^tier\s*\(\s*(" + STRING + r")\s*,", s)
    if t:
        if not s.endswith(")") or any(
            op == ")" and i < len(s) - 1 for i, op in _operators(s)
        ):
            raise Unsupported("档位外还有其他计算")
        name = json.loads(t[1])
        s = _trim(s[t.end() : -1])
        name.encode("utf-8")
        if not name or len(name) > 256 or "\x00" in name:
            raise Unsupported("档位名称无效")
    row = dict.fromkeys(PRICE_FIELDS)
    condition = " && ".join(f"({x})" if "||" in x else x for x in conditions) or None
    row.update(
        name=name,
        condition=condition,
        billing_unit="token",
        rule=" × ".join(rules),
        fixed_price=None,
    )
    fixed = re.fullmatch(r"fixed\(\s*(" + NUMBER + r")\s*\)", s)
    if fixed and t and len(fixed[1]) <= 48:
        row.update(
            billing_unit="image" if image else "request", fixed_price=Decimal(fixed[1])
        )
    elif re.search(r"\bfixed\s*\(", s) or image:
        raise Unsupported("按次和 Token 单价不能混用")
    elif re.search(r"\bu\s*\(", s):
        row.update(billing_unit="task", task_expression=s)
        # An additive task formula has independent prices per declared fact.
        rates = {}
        for term in s.split("+"):
            m = re.fullmatch(
                r'\s*u\(\s*"([\w.:-]{1,96})"\s*\)\s*\*\s*(' + NUMBER + r")\s*", term
            )
            if not m or len(m[2]) > 48 or m[1] in rates:
                rates = {}
                break
            rates[m[1]] = Decimal(m[2])
        row["task_rates"] = rates
    elif "?" in s or re.search(
        r"\b(?:max|min|ceil|floor|abs|param|header|hour|minute|weekday|month|day|has)\s*\(",
        s,
    ):
        row.update(billing_unit="dynamic", dynamic_rule=s)
    else:
        row.update(_linear(s))
    yield row


def parse_prices(expression):
    if not isinstance(expression, str) or not expression.strip():
        return [], "缺少价格表达式"
    if len(expression) > 65536:
        return [], "价格表达式过长"
    try:
        tiers = []
        for tier in _branches(expression.strip().removeprefix("v1:")):
            if len(tiers) >= 128:
                raise Unsupported("超过 128 个档位")
            tiers.append(tier)
        return tiers, ""
    except Unsupported as exc:
        return [], str(exc)
    except (
        DecimalException,
        SyntaxError,
        ValueError,
        TypeError,
        OverflowError,
        RecursionError,
    ):
        return [], "价格表达式格式异常"


def extract_prices(expression):
    return parse_prices(expression)[0] or None
