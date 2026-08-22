"""
SQLite Dialect Module

移植现有 SQLite 专属函数逻辑到 ``SQLDialect`` 抽象接口。
"""


import re

from .base import SQLDialect

# MongoDB dateToString 格式 token -> SQLite strftime token
_SQLITE_DATE_TOKEN_MAP = {
    "%Y": "%Y", "%m": "%m", "%d": "%d",
    "%H": "%H", "%M": "%M", "%S": "%S",
    "%L": "%f", "%j": "%j", "%U": "%W",
    "%G": "%Y", "%V": "%W", "%z": "", "%Z": "",
}

# MongoDB 日期部分操作符 -> SQLite strftime token
_SQLITE_DATE_PART_MAP = {
    "year": "%Y", "month": "%m", "day": "%d",
    "dayOfMonth": "%d", "hour": "%H", "minute": "%M", "second": "%S",
}


class SQLiteDialect(SQLDialect):
    """SQLite 方言实现（基于 JSON1 扩展）。"""

    name = "sqlite"

    def quote_ident(self, ident: str) -> str:
        if "." in ident:
            return ".".join(f'"{p.replace(chr(34), chr(34) * 2)}"' for p in ident.split("."))
        return f'"{ident.replace(chr(34), chr(34) * 2)}"'

    def quote_string(self, s: str) -> str:
        return "'" + s.replace("'", "''") + "'"

    def escape_char(self) -> str:
        return "\\"

    def limit_offset(self, limit: int | None, offset: int | None) -> str:
        if limit is None and offset is None:
            return ""
        if limit is None:
            return f"LIMIT -1 OFFSET {offset}"
        if offset is None:
            return f"LIMIT {limit}"
        return f"LIMIT {limit} OFFSET {offset}"

    def divide(self, left: str, right: str) -> str:
        # SQLite 整数 / 整数 = 整除，强制浮点
        return f"(({left}) * 1.0) / ({right})"

    def array_contains_elem(self, field: str, item_expr: str) -> str:
        return f"EXISTS (SELECT 1 FROM JSON_EACH({field}) AS je WHERE je.value = {item_expr})"

    def string_concat(self, parts: list[str]) -> str:
        # SQLite 直到 3.44 才提供 CONCAT()，用 || 保证低版本也可执行
        return f"({' || '.join(parts)})"

    def trim(self, input_expr: str, chars: str | None, side: str) -> str:
        func = {"both": "TRIM", "leading": "LTRIM", "trailing": "RTRIM"}[side]
        if chars is None:
            return f"{func}({input_expr})"
        # SQLite 支持 TRIM(input, chars) / LTRIM(input, chars) / RTRIM(input, chars)
        return f"{func}({input_expr}, {chars})"

    def cast_to_text(self, expr: str) -> str:
        return f"CAST({expr} AS TEXT)"

    def substr(self, expr: str, start_0based: str, length: str | None) -> str:
        # MongoDB 0-based -> SQLite 1-based；负下标 SQLite 原生支持"从末尾起"，
        # 与 MongoDB 负 start 语义一致，故不再 +1
        if re.fullmatch(r"-[0-9]+", start_0based or ""):
            start = start_0based
        else:
            start = f"({start_0based}) + 1"
        if length is None:
            return f"SUBSTR({expr}, {start})"
        return f"SUBSTR({expr}, {start}, {length})"

    def type_check(self, field: str, mongo_type: str) -> str:
        # SQLite 的 TYPEOF 只返回 'integer' / 'real' / 'text' / 'blob' / 'null'
        typeof_map = {
            "string": ("text",),
            "number": ("integer", "real"),
            "int": ("integer",),
            "long": ("integer",),
            "double": ("real",),
            "decimal": ("real",),
            "bool": ("integer",),
            "boolean": ("integer",),
            "null": ("null",),
            "date": ("text",),
            "binData": ("blob",),
        }
        type_name = str(mongo_type)

        # object / array 在 SQLite 中以 JSON 文本存储，需用 JSON_TYPE 判定
        if type_name in ("object", "array"):
            json_type = "object" if type_name == "object" else "array"
            return f"(JSON_VALID({field}) AND JSON_TYPE({field}) = '{json_type}')"

        mapped = typeof_map.get(type_name)
        if mapped is None:
            # 未知类型别名，按字面量直接比较，避免生成非法 SQL
            return f"(TYPEOF({field}) = '{type_name}')"

        if len(mapped) == 1:
            return f"(TYPEOF({field}) = '{mapped[0]}')"

        quoted = ", ".join(f"'{item}'" for item in mapped)
        return f"(TYPEOF({field}) IN ({quoted}))"

    def date_to_string(self, expr: str, mongo_format: str) -> str:
        translated = self._translate_date_format(mongo_format, _SQLITE_DATE_TOKEN_MAP)
        return f"STRFTIME('{translated}', {expr})"

    def date_part(self, expr: str, mongo_part: str) -> str:
        token = _SQLITE_DATE_PART_MAP.get(mongo_part)
        if token is None:
            # 未知日期部分，回退到完整日期字符串
            return f"STRFTIME('%Y-%m-%d', {expr})"
        return f"CAST(STRFTIME('{token}', {expr}) AS INTEGER)"

    def json_each(self, expr: str) -> str:
        return f"JSON_EACH({expr})"

    def json_extract(self, expr: str, path: str) -> str:
        return f"JSON_EXTRACT({expr}, {path})"

    def json_array_length(self, expr: str) -> str:
        return f"JSON_ARRAY_LENGTH({expr})"

    def json_array_agg(self, expr: str, distinct: bool = False) -> str:
        key = "DISTINCT " if distinct else ""
        return f"JSON_GROUP_ARRAY({key}{expr})"

    def json_type(self, expr: str) -> str:
        return f"JSON_TYPE({expr})"

    def json_valid(self, expr: str) -> str:
        return f"JSON_VALID({expr})"

    # ------------------------------------------------------------------ #
    @staticmethod
    def _translate_date_format(mongo_format: str, token_map: dict[str, str]) -> str:
        """
        将 MongoDB 格式 token 翻译为本方言 token。

        未命中映射的 token 直接原样保留（如字面量连字符）。
        """
        result = []
        i = 0
        n = len(mongo_format)
        while i < n:
            ch = mongo_format[i]
            if ch == "%" and i + 1 < n:
                tok = mongo_format[i:i + 2]
                result.append(token_map.get(tok, tok))
                i += 2
            else:
                result.append(ch)
                i += 1
        return "".join(result)
