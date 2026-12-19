"""Safe recursive-descent Excel formula grammar. Never send provider expressions verbatim."""
import math
import operator
import re
from openpyxl.utils import get_column_letter, column_index_from_string
from openpyxl import load_workbook

PROMPT = """Return only a JSON matrix with a header. Use JSON numbers for amounts, counts and prices.
Only if requested, use formulas as strings (exact English Excel names, uppercase):
- Arithmetic over prior numeric cells: =B2-C2, =B2/$B$5, =(B2-C2)/B2, =B2/SUM($B$2:$B$5)
- Aggregations over earlier ranges: =SUM(B2:B5), =AVERAGE(B2:B5), =MIN(B2:B5), =MAX(B2:B5), =COUNT(B2:B5)
- Conditional aggregations: =SUMIF(A2:A5,"Еда",B2:B5), =SUMIFS(C2:C10,A2:A10,"Расход",B2:B10,"Еда"), =COUNTIF(A2:A5,"Еда"), =COUNTIFS(A2:A10,"Расход",B2:B10,"Еда"), =AVERAGEIF(A2:A5,"Еда",B2:B5)
- Rounding / abs: =ROUND(B2/$B$5,4), =ABS(B2-C2)
For percentages use ratios like =B2/$B$5 (do not add bare numeric constants like +1).
For budgets include balance formulas per month and totals. No external links or other functions."""

REF = r"(\$?[A-Z]{1,2}\$?[1-9][0-9]{0,2})"
_CELL_RE = re.compile(r"\$?([A-Z]{1,2})\$?([1-9][0-9]{0,2})")
_TOKEN_RE = re.compile(
    r'\s*(?:'
    r'(?P<STRING>"(?:[^"]|"")*")'
    r'|(?P<REF>\$?[A-Z]{1,2}\$?[1-9][0-9]{0,2})(?![A-Z0-9_!])'
    r'|(?P<FUNC>[A-Z]+)(?=\s*\()'
    r'|(?P<NUM>\d+(?:\.\d+)?)'
    r'|(?P<OP>[-+*/:(),])'
    r'|(?P<BAD>.)'
    r')'
)
_OPS = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}
_ALLOWED_RANGE_FUNCS = {"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "COUNTA"}
_ALLOWED_COND_FUNCS = {"SUMIF", "SUMIFS", "COUNTIF", "COUNTIFS", "AVERAGEIF"}
_ALLOWED_SCALAR_FUNCS = {"ROUND", "ABS"}


def _norm_ref(tok):
    return tok.replace("$", "")


def _expand_range(start_ref, end_ref):
    m1 = _CELL_RE.fullmatch(start_ref)
    m2 = _CELL_RE.fullmatch(end_ref)
    if not m1 or not m2:
        raise ValueError("Invalid range")
    c1, r1 = column_index_from_string(m1.group(1)), int(m1.group(2))
    c2, r2 = column_index_from_string(m2.group(1)), int(m2.group(2))
    if c1 != c2 or r1 > r2 or r2 - r1 > 500:
        raise ValueError("Invalid range")
    col = get_column_letter(c1)
    return [f"{col}{r}" for r in range(r1, r2 + 1)]


def _match_criteria(val, crit):
    if isinstance(crit, str):
        if crit.startswith((">=", "<=", "<>", ">", "<", "=")):
            for sym, fn in (
                (">=", operator.ge),
                ("<=", operator.le),
                ("<>", operator.ne),
                (">", operator.gt),
                ("<", operator.lt),
                ("=", operator.eq),
            ):
                if crit.startswith(sym):
                    rhs = crit[len(sym):].strip()
                    try:
                        rhs_num = float(rhs.replace(",", "."))
                        return isinstance(val, (int, float)) and not isinstance(val, bool) and fn(val, rhs_num)
                    except ValueError:
                        return isinstance(val, str) and fn(val.casefold(), rhs.casefold())
        if isinstance(val, str):
            return val.casefold() == crit.casefold()
        try:
            return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isclose(val, float(crit.replace(",", ".")))
        except ValueError:
            return False
    if isinstance(crit, (int, float)) and not isinstance(crit, bool):
        return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isclose(val, crit)
    return False


def _tokenize(expr):
    if not isinstance(expr, str) or not expr.startswith("=") or len(expr) > 400:
        raise ValueError("Unsupported expression")
    # Preserve quoted string literals; reject sheet references '!' and external links.
    tokens = []
    pos = 1
    while pos < len(expr):
        m = _TOKEN_RE.match(expr, pos)
        if not m or m.lastgroup == "BAD":
            raise ValueError("Unsupported expression")
        pos = m.end()
        kind = m.lastgroup
        raw = m.group(kind)
        if kind == "OP" and raw == ",":
            tokens.append(("COMMA", raw))
        elif kind == "OP" and raw == ":":
            tokens.append(("COLON", raw))
        elif kind == "OP" and raw in "()":
            tokens.append((raw, raw))
        elif kind == "OP":
            tokens.append(("OP", raw))
        elif kind == "STRING":
            tokens.append(("STRING", raw[1:-1].replace('""', '"')))
        elif kind == "REF":
            tokens.append(("REF", raw))
        elif kind == "FUNC":
            tokens.append(("FUNC", raw.upper()))
        elif kind == "NUM":
            tokens.append(("NUM", raw))
    if not tokens:
        raise ValueError("Unsupported expression")
    return tokens


def evaluate(expr, known, cells=None):
    """Safely validate and evaluate an Excel formula against prior numeric `known`
    and optional `cells` (dict of coord -> str|int|float) for conditional functions."""
    raw_expr = expr.strip()
    if raw_expr.startswith("="):
        # Uppercase identifiers outside double-quoted strings.
        parts = re.split(r'("(?:[^"]|"")*")', raw_expr)
        norm_expr = "".join(p if i % 2 else p.upper().replace(" ", "") for i, p in enumerate(parts))
    else:
        raise ValueError("Unsupported expression")

    tokens = _tokenize(norm_expr)
    all_cells = cells if cells is not None else known

    def number(ref_tok):
        key = _norm_ref(ref_tok)
        if key not in known:
            raise ValueError("Non-numeric, forward or missing reference")
        return known[key]

    def cell_val(ref_tok):
        key = _norm_ref(ref_tok)
        return all_cells.get(key)

    class Parser:
        def __init__(self, toks):
            self.toks = toks
            self.i = 0

        def peek(self, off=0):
            j = self.i + off
            return self.toks[j] if 0 <= j < len(self.toks) else None

        def eat(self, kind=None, val=None):
            tok = self.peek()
            if tok is None or (kind and tok[0] != kind) or (val and tok[1] != val):
                raise ValueError("Unsupported expression")
            self.i += 1
            return tok

        def parse_range(self):
            r1 = self.eat("REF")[1]
            self.eat("COLON")
            r2 = self.eat("REF")[1]
            keys = _expand_range(r1, r2)
            return keys, f"{r1}:{r2}"

        def parse_criteria_arg(self):
            tok = self.peek()
            if tok is None:
                raise ValueError("Unsupported expression")
            if tok[0] == "STRING":
                self.eat("STRING")
                return tok[1], f'"{tok[1].replace(chr(34), chr(34)*2)}"'
            if tok[0] == "REF":
                ref_tok = self.eat("REF")[1]
                key = _norm_ref(ref_tok)
                if key not in all_cells:
                    raise ValueError("Missing criteria reference")
                return all_cells[key], ref_tok
            raise ValueError("Unsupported expression")

        def parse_expr(self):
            val, txt = self.parse_term()
            while (t := self.peek()) and t[0] == "OP" and t[1] in ("+", "-"):
                op = self.eat("OP")[1]
                rval, rtxt = self.parse_term()
                val = _OPS[op](val, rval)
                txt = f"{txt}{op}{rtxt}"
            return val, txt

        def parse_term(self):
            val, txt = self.parse_factor()
            while (t := self.peek()) and t[0] == "OP" and t[1] in ("*", "/"):
                op = self.eat("OP")[1]
                rval, rtxt = self.parse_factor()
                if op == "/" and rval == 0:
                    raise ValueError("Division by zero")
                val = _OPS[op](val, rval)
                txt = f"{txt}{op}{rtxt}"
            return val, txt

        def parse_factor(self):
            t = self.peek()
            if t is None:
                raise ValueError("Unsupported expression")
            if t[0] == "(":
                self.eat("(")
                val, txt = self.parse_expr()
                self.eat(")")
                return val, f"({txt})"
            if t[0] == "REF":
                ref_tok = self.eat("REF")[1]
                return number(ref_tok), ref_tok
            if t[0] == "FUNC":
                return self.parse_func()
            raise ValueError("Unsupported expression")

        def parse_func(self):
            fn = self.eat("FUNC")[1]
            self.eat("(")
            if fn in _ALLOWED_RANGE_FUNCS:
                keys, rtxt = self.parse_range()
                self.eat(")")
                if fn == "COUNTA":
                    vals = [all_cells.get(k) for k in keys if all_cells.get(k) not in (None, "")]
                    return len(vals), f"COUNTA({rtxt})"
                nums = [number(k) for k in keys]
                if fn == "SUM":
                    res = sum(nums)
                elif fn == "AVERAGE":
                    if not nums:
                        raise ValueError("Empty range")
                    res = sum(nums) / len(nums)
                elif fn == "MIN":
                    res = min(nums)
                elif fn == "MAX":
                    res = max(nums)
                elif fn == "COUNT":
                    res = len(nums)
                return res, f"{fn}({rtxt})"

            if fn == "SUMIF":
                crit_keys, crit_rtxt = self.parse_range()
                self.eat("COMMA")
                crit, crit_txt = self.parse_criteria_arg()
                if self.peek() and self.peek()[0] == "COMMA":
                    self.eat("COMMA")
                    sum_keys, sum_rtxt = self.parse_range()
                    if len(sum_keys) != len(crit_keys):
                        raise ValueError("Mismatched ranges")
                    args_txt = f"{crit_rtxt},{crit_txt},{sum_rtxt}"
                else:
                    sum_keys = crit_keys
                    args_txt = f"{crit_rtxt},{crit_txt}"
                self.eat(")")
                total = 0.0
                for ck, sk in zip(crit_keys, sum_keys):
                    if _match_criteria(cell_val(ck), crit):
                        sv = cell_val(sk)
                        if isinstance(sv, (int, float)) and not isinstance(sv, bool):
                            total += sv
                return total, f"SUMIF({args_txt})"

            if fn == "AVERAGEIF":
                crit_keys, crit_rtxt = self.parse_range()
                self.eat("COMMA")
                crit, crit_txt = self.parse_criteria_arg()
                if self.peek() and self.peek()[0] == "COMMA":
                    self.eat("COMMA")
                    avg_keys, avg_rtxt = self.parse_range()
                    if len(avg_keys) != len(crit_keys):
                        raise ValueError("Mismatched ranges")
                    args_txt = f"{crit_rtxt},{crit_txt},{avg_rtxt}"
                else:
                    avg_keys = crit_keys
                    args_txt = f"{crit_rtxt},{crit_txt}"
                self.eat(")")
                hits = []
                for ck, sk in zip(crit_keys, avg_keys):
                    if _match_criteria(cell_val(ck), crit):
                        sv = cell_val(sk)
                        if isinstance(sv, (int, float)) and not isinstance(sv, bool):
                            hits.append(sv)
                if not hits:
                    raise ValueError("Division by zero")
                return sum(hits) / len(hits), f"AVERAGEIF({args_txt})"

            if fn == "COUNTIF":
                crit_keys, crit_rtxt = self.parse_range()
                self.eat("COMMA")
                crit, crit_txt = self.parse_criteria_arg()
                self.eat(")")
                cnt = sum(1 for ck in crit_keys if _match_criteria(cell_val(ck), crit))
                return cnt, f"COUNTIF({crit_rtxt},{crit_txt})"

            if fn == "SUMIFS":
                sum_keys, sum_rtxt = self.parse_range()
                pairs = []
                parts = [sum_rtxt]
                while self.peek() and self.peek()[0] == "COMMA":
                    self.eat("COMMA")
                    ckeys, crtxt = self.parse_range()
                    if len(ckeys) != len(sum_keys):
                        raise ValueError("Mismatched ranges")
                    self.eat("COMMA")
                    crit, ctxt = self.parse_criteria_arg()
                    pairs.append((ckeys, crit))
                    parts.extend((crtxt, ctxt))
                if not pairs:
                    raise ValueError("Unsupported expression")
                self.eat(")")
                total = 0.0
                for idx, sk in enumerate(sum_keys):
                    if all(_match_criteria(cell_val(ckeys[idx]), crit) for ckeys, crit in pairs):
                        sv = cell_val(sk)
                        if isinstance(sv, (int, float)) and not isinstance(sv, bool):
                            total += sv
                return total, f"SUMIFS({','.join(parts)})"

            if fn == "COUNTIFS":
                pairs = []
                parts = []
                base_len = None
                while True:
                    ckeys, crtxt = self.parse_range()
                    if base_len is None:
                        base_len = len(ckeys)
                    elif len(ckeys) != base_len:
                        raise ValueError("Mismatched ranges")
                    self.eat("COMMA")
                    crit, ctxt = self.parse_criteria_arg()
                    pairs.append((ckeys, crit))
                    parts.extend((crtxt, ctxt))
                    if self.peek() and self.peek()[0] == "COMMA":
                        self.eat("COMMA")
                        continue
                    break
                self.eat(")")
                cnt = sum(
                    1 for idx in range(base_len or 0)
                    if all(_match_criteria(cell_val(ckeys[idx]), crit) for ckeys, crit in pairs)
                )
                return cnt, f"COUNTIFS({','.join(parts)})"

            if fn == "ROUND":
                val, txt = self.parse_expr()
                self.eat("COMMA")
                digits_tok = self.eat("NUM")[1]
                if not digits_tok.isdigit() or not (0 <= int(digits_tok) <= 10):
                    raise ValueError("Invalid ROUND digits")
                digits = int(digits_tok)
                self.eat(")")
                return round(float(val), digits), f"ROUND({txt},{digits})"

            if fn == "ABS":
                val, txt = self.parse_expr()
                self.eat(")")
                return abs(val), f"ABS({txt})"

            raise ValueError("Unsupported expression")

    p = Parser(tokens)
    result, canon = p.parse_expr()
    if p.i != len(tokens):
        raise ValueError("Unsupported expression")
    if isinstance(result, bool) or not math.isfinite(result) or abs(result) > 1e100:
        raise ValueError("Invalid result")
    return "=" + canon, result


def prepare(rows, request):
    enabled = re.search(
        r"формул|formula|остат[оа]к|остатка|доходы минус расходы|sumif|sumifs|процент|percent|итог",
        request,
        re.I,
    )
    if enabled and re.search("доход", request, re.I) and re.search("расход", request, re.I):
        if not all(isinstance(row, list) and 1 <= len(row) <= 40 for row in rows):
            raise ValueError("Invalid budget")
        heads = [str(x).lower() for x in rows[0]]
        if (len(heads) in (3, 4) and "доход" in heads[1] and "расход" in heads[2]
                and (len(heads) == 3 or "остат" in heads[3])):
            if len(heads) == 3:
                rows[0].append("Остаток")
            if not re.search("итог|всего", str(rows[-1][0]), re.I):
                if len(rows) >= 500:
                    raise ValueError("Budget too large")
                rows.append(["Итого"])
            for i, row in enumerate(rows[1:], 2):
                if len(row) > 4:
                    raise ValueError("Unexpected columns")
                row.extend([None] * (4 - len(row)))
                if i == len(rows):
                    for j, col in enumerate("BCD", 1):
                        row[j] = f"=SUM({col}2:{col}{i-1})"
                else:
                    row[3] = f"=B{i}-C{i}"
    known = {}
    all_cells = {}
    formulas = {}
    pending = []
    # Pass 1: register all static numeric & text cells so column-wide ratios like
    # =C2/SUM($C$2:$C$5) work on row 2 and summary dashboards can sit above data.
    for i, row in enumerate(rows, 1):
        if not isinstance(row, list) or not 1 <= len(row) <= 40:
            raise ValueError("Invalid row")
        for j, v in enumerate(row):
            key = get_column_letter(j + 1) + str(i)
            if i > 1 and isinstance(v, str):
                header = str(rows[0][j]) if j < len(rows[0]) else ""
                raw = v.strip()
                raw_num = raw.replace(",", ".")
                if (
                    re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?", raw_num)
                    and len(raw_num) <= 15
                    and not re.search(r"код|номер|телефон|индекс|артикул|\bid\b|zip", header, re.I)
                ):
                    v = row[j] = float(raw_num) if "." in raw_num else int(raw_num)
                elif enabled and raw.startswith("="):
                    pending.append((i - 1, j, key, raw))
                    continue
            if type(v) in (float, int):
                if abs(v) > 1e100 or not math.isfinite(v):
                    raise ValueError("Invalid number")
                known[key] = v
                all_cells[key] = v
            elif isinstance(v, str):
                all_cells[key] = v
    # Pass 2: fixed-point dependency resolution (rejects self-refs, cycles, and bad refs).
    while pending:
        next_pending = []
        last_err = None
        progressed = False
        for ri, cj, key, raw in pending:
            try:
                formula, value = evaluate(raw, known, all_cells)
            except ValueError as exc:
                if str(exc) in ("Non-numeric, forward or missing reference", "Missing criteria reference"):
                    last_err = exc
                    next_pending.append((ri, cj, key, raw))
                    continue
                raise
            rows[ri][cj] = formula
            formulas[key] = formula
            known[key] = value
            all_cells[key] = value
            progressed = True
        if not progressed:
            raise last_err or ValueError("Non-numeric, forward or missing reference")
        pending = next_pending
    if enabled and not formulas:
        raise ValueError("Missing formulas")
    if enabled and re.search("доход", request, re.I) and re.search("расход", request, re.I):
        headers = [str(x).lower() for x in rows[0]]
        inc_hits = [get_column_letter(i + 1) for i, h in enumerate(headers) if "доход" in h]
        exp_hits = [get_column_letter(i + 1) for i, h in enumerate(headers) if "расход" in h]
        bal_hits = [get_column_letter(i + 1) for i, h in enumerate(headers) if "остат" in h]
        # Enforce the strict balance layout only when the table actually has those three columns.
        if len(inc_hits) == 1 and len(exp_hits) == 1 and len(bal_hits) == 1:
            income, expense, balance = inc_hits[0], exp_hits[0], bal_hits[0]
            for i, row in enumerate(rows[1:], 2):
                if re.search("итог|всего", str(row[0]), re.I):
                    for col in (income, expense, balance):
                        if formulas.get(col + str(i)) != f"=SUM({col}2:{col}{i-1})":
                            raise ValueError("Invalid total")
                elif formulas.get(balance + str(i)) != f"={income}{i}-{expense}{i}":
                    raise ValueError("Invalid balance")
    return formulas, known


def verify(path, formulas, expected):
    book = load_workbook(path)
    try:
        known = {}
        all_cells = {}
        pending = []
        for row in book.active:
            for cell in row:
                k = cell.coordinate
                if k in formulas:
                    if cell.data_type != "f" or cell.value != formulas[k]:
                        raise ValueError("Formula lost")
                    pending.append((k, cell.value))
                elif cell.data_type == "f":
                    raise ValueError("Unexpected formula")
                elif k in expected and cell.data_type == "n":
                    known[k] = cell.value
                    all_cells[k] = cell.value
                elif cell.value is not None:
                    all_cells[k] = cell.value
        while pending:
            next_pending = []
            last_err = None
            progressed = False
            for k, expr in pending:
                try:
                    val = evaluate(expr, known, all_cells)[1]
                except ValueError as exc:
                    if str(exc) in ("Non-numeric, forward or missing reference", "Missing criteria reference"):
                        last_err = exc
                        next_pending.append((k, expr))
                        continue
                    raise
                known[k] = val
                all_cells[k] = val
                progressed = True
            if not progressed:
                raise last_err or ValueError("Formula evaluation failed")
            pending = next_pending
        if known.keys() != expected.keys() or any(
            not math.isclose(known[k], v, rel_tol=1e-12, abs_tol=1e-10)
            for k, v in expected.items()
        ):
            raise ValueError("Calculation mismatch")
    finally:
        book.close()


def cache(path, formulas, values):
    """Populate numeric cached results without changing the generated formulas."""
    if not formulas:
        return
    from zipfile import ZipFile
    from xml.etree import ElementTree as ET
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    tmp = path.with_suffix(".tmp")
    with ZipFile(path) as src, ZipFile(tmp, "w") as dst:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(data)
                for cell in root.iter(ns + "c"):
                    k = cell.get("r")
                    if k in formulas:
                        v = cell.find(ns + "v")
                        if v is None:
                            v = ET.SubElement(cell, ns + "v")
                        v.text = str(values[k])
                data = ET.tostring(root, encoding="utf-8")
            dst.writestr(info, data)
    tmp.replace(path)
    book = load_workbook(path, data_only=True)
    try:
        if any(
            not math.isclose(float(book.active[k].value), float(values[k]), rel_tol=1e-12, abs_tol=1e-10)
            for k in formulas
        ):
            raise ValueError("Invalid cached result")
    finally:
        book.close()
