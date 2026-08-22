"""
PostgreSQL Dialect Module

实现 PostgreSQL 下核心关系算子的 SQL 片段生成，并覆盖三个原生 JSON 算子：
$all (jsonb @>)、$stdDevPop/$stdDevSamp (STDDEV)、
$push/$addToSet (jsonb_agg)。
其余 JSON 算子（$size / $slice / $unwind 等）沿用基类 NotImplementedError，
由调用方捕获并回退 SQLite 风格语法 + 产生 warning。
"""


import re

from .base import SQLDialect

# MongoDB dateToString token -> PostgreSQL TO_CHAR token
_PG_DATE_TOKEN_MAP = {
    "%Y": "YYYY", "%m": "MM", "%d": "DD",
    "%H": "HH24", "%M": "MI", "%S": "SS",
    "%L": "MS", "%j": "DDD", "%U": "WW",
    "%G": "YYYY", "%V": "IW", "%z": "", "%Z": "",
}

# MongoDB 日期部分操作符 -> PostgreSQL EXTRACT 单位
_PG_DATE_PART_MAP = {
    "year": "YEAR", "month": "MONTH", "day": "DAY",
    "dayOfMonth": "DAY", "hour": "HOUR", "minute": "MINUTE", "second": "SECOND",
}


class PostgreSQLDialect(SQLDialect):
    """PostgreSQL 方言实现。"""

    name = "postgresql"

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
            # PostgreSQL 允许 OFFSET 单独出现
            return f"OFFSET {offset}"
        if offset is None:
            return f"LIMIT {limit}"
        return f"LIMIT {limit} OFFSET {offset}"

    def array_contains_elem(self, field: str, item_expr: str) -> str:
        return f"({field}::jsonb @> to_jsonb({item_expr}))"

    def std_dev(self, expr: str, pop: bool) -> str:
        return f"{'STDDEV_POP' if pop else 'STDDEV_SAMP'}({expr})"

    def json_array_agg(self, expr: str, distinct: bool = False) -> str:
        key = "DISTINCT " if distinct else ""
        return f"jsonb_agg({key}{expr})"

    def string_concat(self, parts: list[str]) -> str:
        # PostgreSQL 同时支持 || 与 CONCAT()
        return f"({' || '.join(parts)})"

    def trim(self, input_expr: str, chars: str | None, side: str) -> str:
        modifier = {"both": "BOTH", "leading": "LEADING", "trailing": "TRAILING"}[side]
        if chars is None:
            func = {"both": "TRIM", "leading": "LTRIM", "trailing": "RTRIM"}[side]
            return f"{func}({input_expr})"
        return f"TRIM({modifier} {chars} FROM {input_expr})"

    def cast_to_text(self, expr: str) -> str:
        return f"CAST({expr} AS TEXT)"

    def substr(self, expr: str, start_0based: str, length: str | None) -> str:
        # MongoDB 0-based -> SQL 1-based；负下标按 LENGTH 折算（PG 不支持从末尾起）
        if re.fullmatch(r"-[0-9]+", start_0based or ""):
            start = f"(LENGTH({expr}) + ({start_0based})) + 1"
        else:
            start = f"({start_0based}) + 1"
        if length is None:
            return f"SUBSTRING({expr} FROM {start})"
        return f"SUBSTRING({expr} FROM {start} FOR {length})"

    def type_check(self, field: str, mongo_type: str) -> str:
        # PostgreSQL 可通过 pg_typeof 获取真实列类型
        t = str(mongo_type)
        if t == "null":
            return f"({field} IS NULL)"
        if t in ("int", "long"):
            return f"(pg_typeof({field}) IN ('integer'::regtype, 'bigint'::regtype))"
        if t in ("double", "decimal"):
            return (
                f"(pg_typeof({field}) IN ('numeric'::regtype, 'real'::regtype, "
                f"'double precision'::regtype))"
            )
        if t == "number":
            return (
                f"(pg_typeof({field}) IN ('integer'::regtype, 'bigint'::regtype, "
                f"'numeric'::regtype, 'real'::regtype, 'double precision'::regtype))"
            )
        if t in ("bool", "boolean"):
            return f"(pg_typeof({field}) = 'boolean'::regtype)"
        if t == "string":
            return (
                f"(pg_typeof({field}) IN ('text'::regtype, 'character varying'::regtype, "
                f"'character'::regtype, 'name'::regtype))"
            )
        if t == "date":
            return (
                f"(pg_typeof({field}) IN ('date'::regtype, 'timestamp'::regtype, "
                f"'timestamp with time zone'::regtype))"
            )
        if t in ("object", "array"):
            json_type = "object" if t == "object" else "array"
            return (
                f"({field} IS NOT NULL AND jsonb_typeof({field}::jsonb) = '{json_type}')"
            )
        # 未知类型别名，宽松回退
        return f"({field} IS NOT NULL)"

    def date_to_string(self, expr: str, mongo_format: str) -> str:
        translated = self._translate_date_format(mongo_format, _PG_DATE_TOKEN_MAP)
        return f"TO_CHAR({expr}, '{translated}')"

    def date_part(self, expr: str, mongo_part: str) -> str:
        unit = _PG_DATE_PART_MAP.get(mongo_part)
        if unit is None:
            return f"TO_CHAR({expr}, 'YYYY-MM-DD')"
        return f"CAST(EXTRACT({unit} FROM {expr}) AS INTEGER)"

    @staticmethod
    def _translate_date_format(mongo_format: str, token_map: dict[str, str]) -> str:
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
