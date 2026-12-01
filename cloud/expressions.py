"""GitHub Actions expression language (${{ ... }}), enough to run this repo's workflows
outside GitHub.

Covers literals, property/index access, ! < <= > >= == != && ||, parentheses and the
functions the workflows use. Comparison follows GitHub's rules: strings compare
case-insensitively, and values of different types are compared as numbers
(null -> 0, true -> 1, '' -> 0), so `inputs.dry_run != true` is true on a scheduled
run where `inputs` is empty.
"""
import json
import math
import re

_TOKEN = re.compile(r"""
    (?P<ws>\s+)
  | (?P<str>'(?:[^']|'')*')
  | (?P<num>-?(?:0x[0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][-+]?\d+)?))
  | (?P<op>&&|\|\||==|!=|<=|>=|[!<>()\[\].,*])
  | (?P<ident>[A-Za-z_][A-Za-z0-9_-]*)
""", re.VERBOSE)

STATUS_FUNCTIONS = ("success", "failure", "always", "cancelled")


class ExpressionError(ValueError):
    pass


def tokenize(text):
    tokens, pos = [], 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise ExpressionError(f"bad character at {pos} in {text!r}")
        pos = m.end()
        kind = m.lastgroup
        if kind == "ws":
            continue
        value = m.group(kind)
        if kind == "str":
            value = value[1:-1].replace("''", "'")
        elif kind == "num":
            value = int(value, 16) if value.lower().startswith(("0x", "-0x")) else float(value)
        tokens.append((kind, value))
    return tokens


def to_number(v):
    if v is None:
        return 0.0
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        s = v.strip()
        if s == "":
            return 0.0
        try:
            return float(int(s, 16)) if s.lower().startswith("0x") else float(s)
        except ValueError:
            return math.nan
    return math.nan


def truthy(v):
    if v is None or v is False or v == "":
        return False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return not (v == 0 or math.isnan(v))
    return True


def to_str(v):
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return str(int(v)) if v.is_integer() else repr(v)
    if isinstance(v, (dict, list)):
        return json.dumps(v)
    return str(v)


def _compare(a, b, op):
    if isinstance(a, str) and isinstance(b, str):
        x, y = a.lower(), b.lower()
    elif type(a) is type(b) and isinstance(a, (dict, list)):
        if op == "==":
            return a is b
        if op == "!=":
            return a is not b
        return False
    else:
        x, y = to_number(a), to_number(b)
        if isinstance(x, float) and math.isnan(x) or isinstance(y, float) and math.isnan(y):
            return op == "!="
    return {"==": x == y, "!=": x != y, "<": x < y, "<=": x <= y, ">": x > y, ">=": x >= y}[op]


def _format(fmt, *args):
    def repl(m):
        if m.group(0) == "{{":
            return "{"
        if m.group(0) == "}}":
            return "}"
        return to_str(args[int(m.group(1))])
    return re.sub(r"\{\{|\}\}|\{(\d+)\}", repl, fmt)


def _contains(search, item):
    if isinstance(search, list):
        return any(_compare(x, item, "==") for x in search)
    return to_str(item).lower() in to_str(search).lower()


class _Parser:
    def __init__(self, tokens, context, functions):
        self.t, self.i, self.ctx, self.fn = tokens, 0, context, functions

    def peek(self):
        return self.t[self.i] if self.i < len(self.t) else (None, None)

    def take(self, value=None):
        tok = self.peek()
        if value is not None and tok[1] != value:
            raise ExpressionError(f"expected {value!r}, got {tok[1]!r}")
        self.i += 1
        return tok

    def parse(self):
        v = self.or_()
        if self.i != len(self.t):
            raise ExpressionError(f"unexpected {self.peek()[1]!r}")
        return v

    def or_(self):
        v = self.and_()
        while self.peek() == ("op", "||"):
            self.take()
            rhs = self.and_()
            v = v if truthy(v) else rhs
        return v

    def and_(self):
        v = self.eq()
        while self.peek() == ("op", "&&"):
            self.take()
            rhs = self.eq()
            v = rhs if truthy(v) else v
        return v

    def eq(self):
        v = self.rel()
        while self.peek()[1] in ("==", "!=") and self.peek()[0] == "op":
            op = self.take()[1]
            v = _compare(v, self.rel(), op)
        return v

    def rel(self):
        v = self.unary()
        while self.peek()[1] in ("<", "<=", ">", ">=") and self.peek()[0] == "op":
            op = self.take()[1]
            v = _compare(v, self.unary(), op)
        return v

    def unary(self):
        if self.peek() == ("op", "!"):
            self.take()
            return not truthy(self.unary())
        return self.postfix()

    def postfix(self):
        v = self.primary()
        while True:
            kind, val = self.peek()
            if (kind, val) == ("op", "."):
                self.take()
                name = self.take()[1]
                v = _member(v, "*" if name == "*" else name)
            elif (kind, val) == ("op", "["):
                self.take()
                key = self.or_()
                self.take("]")
                v = _member(v, key)
            else:
                return v

    def primary(self):
        kind, val = self.take()
        if kind in ("str", "num"):
            return val
        if (kind, val) == ("op", "("):
            v = self.or_()
            self.take(")")
            return v
        if kind == "ident":
            low = val.lower()
            if low == "true":
                return True
            if low == "false":
                return False
            if low == "null":
                return None
            if self.peek() == ("op", "("):
                self.take()
                args = []
                if self.peek() != ("op", ")"):
                    args.append(self.or_())
                    while self.peek() == ("op", ","):
                        self.take()
                        args.append(self.or_())
                self.take(")")
                fn = self.fn.get(low)
                if fn is None:
                    raise ExpressionError(f"unknown function {val}()")
                return fn(*args)
            return _member(self.ctx, val)
        raise ExpressionError(f"unexpected {val!r}")


def _member(obj, key):
    if isinstance(obj, dict):
        if isinstance(key, str):
            for k, v in obj.items():
                if isinstance(k, str) and k.lower() == key.lower():
                    return v
            return None
        return obj.get(key)
    if isinstance(obj, list) and isinstance(key, (int, float)) and not isinstance(key, bool):
        idx = int(key)
        return obj[idx] if 0 <= idx < len(obj) else None
    return None


def base_functions(status=None):
    """Functions available to every expression; `status` answers success()/failure()."""
    status = status or (lambda: "success")
    return {
        "contains": _contains,
        "startswith": lambda s, p: to_str(s).lower().startswith(to_str(p).lower()),
        "endswith": lambda s, p: to_str(s).lower().endswith(to_str(p).lower()),
        "format": lambda fmt, *a: _format(to_str(fmt), *a),
        "join": lambda arr, sep=",": to_str(sep).join(to_str(x) for x in arr) if isinstance(arr, list) else to_str(arr),
        "tojson": lambda v: json.dumps(v, indent=2),
        "fromjson": lambda s: json.loads(to_str(s)),
        "hashfiles": lambda *a: "",
        "success": lambda: status() == "success",
        "failure": lambda: status() == "failure",
        "always": lambda: True,
        "cancelled": lambda: False,
    }


def evaluate(expr, context, status=None):
    """Value of one expression (the text between ${{ and }})."""
    return _Parser(tokenize(expr), context, base_functions(status)).parse()


_TEMPLATE = re.compile(r"\$\{\{(.*?)\}\}", re.DOTALL)


def render(text, context, status=None):
    """Replace every ${{ ... }} in `text` with its string value. A non-string YAML value
    (number, bool) is returned as its string form."""
    if not isinstance(text, str):
        return to_str(text)
    return _TEMPLATE.sub(lambda m: to_str(evaluate(m.group(1), context, status)), text)


def render_value(value, context, status=None):
    """Like render(), but a value that is exactly one ${{ }} keeps its type."""
    if isinstance(value, str):
        m = _TEMPLATE.fullmatch(value.strip())
        if m:
            return evaluate(m.group(1), context, status)
        return render(value, context, status)
    return value


def condition(cond, context, status):
    """Whether a step's `if:` passes. Without a status function GitHub adds success()."""
    if cond is None:
        return status() == "success"
    if isinstance(cond, bool):
        return cond and status() == "success"
    text = str(cond).strip()
    m = _TEMPLATE.fullmatch(text)
    if m:
        text = m.group(1).strip()
    has_status = any(re.search(rf"\b{f}\s*\(", text, re.IGNORECASE) for f in STATUS_FUNCTIONS)
    if not has_status:
        text = f"success() && ({text})"
    return truthy(evaluate(text, context, status))
