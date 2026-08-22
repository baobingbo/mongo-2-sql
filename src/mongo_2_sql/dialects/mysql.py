"""
MySQL Dialect Module

实现 MySQL 下核心关系算子的 SQL 片段生成，并覆盖三个原生 JSON 算子：
$all (JSON_CONTAINS)、$stdDevPop/$stdDevSamp (STDDEV_POP/SAMP)、
$push/$addToSet (JSON_ARRAYAGG)。
其余 JSON 算子（$size / $slice / $unwind 等）沿用基类 NotImplementedError，
由调用方捕获并回退 SQLite 风格语法 + 产生 warning。
"""


import re

from .base import SQLDialect

# MySQL 无 LIMIT -1，OFFSET 单独出现时用 bigint 上限充当 LIMIT
_MYSQL_MAX_LIMIT = "18446744073709551615"

# MongoDB dateToString token -> MySQL DATE_FORMAT token
_MYSQL_DATE_TOKEN_MAP = {
    "%Y": "%Y", "%m": "%m", "%d": "%d",
    "%H": "%H", "%M": "%i", "%S": "%s",
    "%L": "%f", "%j": "%j", "%U": "%U",
    "%G": "%Y", "%V": "%V", "%z": "", "%Z": "",
}

# MongoDB 日期部分操作符 -> MySQL EXTRACT 单位
_MYSQL_DATE_PART_MAP = {
    "year": "YEAR", "month": "MONTH", "day": "DAY",
    "dayOfMonth": "DAY", "hour": "HOUR", "minute": "MINUTE", "second": "SECOND",
}

# $type 数值判定的正则（定义为模块常量，避免在 f-string 内写反斜杠导致的兼容告警）
_RE_INT = r"^-?[0-9]+$"
_RE_FLOAT = r"^-?[0-9]+\.[0-9]+$"
_RE_NUMBER = r"^-?[0-9]+(\.[0-9]+)?$"
_RE_NOT_NUMERIC = r"^-?[0-9.]+$"
_RE_DATE = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}"


class MySQLDialect(SQLDialect):
    """MySQL 方言实现（MariaDB 兼容）。"""

    name = "mysql"

    def quote_ident(self, ident: str) -> str:
        # MySQL 默认用反引号引用标识符；双引号在 ANSI_QUOTES 关闭时会被当作字符串字面量
        if "." in ident:
            return ".".join(f"`{p.replace(chr(96), chr(96) * 2)}`" for p in ident.split("."))
        return f"`{ident.replace(chr(96), chr(96) * 2)}`"

    def quote_string(self, s: str) -> str:
        # MySQL 字符串字面量中反斜杠是转义符：先转义反斜杠，再转义单引号
        return "'" + s.replace("\\", "\\\\").replace("'", "''") + "'"

    def escape_char(self) -> str:
        # 反斜杠在 MySQL 字符串字面量中会被吞掉，LIKE ESCAPE 改用 '!'
        return "!"

    def limit_offset(self, limit: int | None, offset: int | None) -> str:
        if limit is None and offset is None:
            return ""
        if limit is None:
            return f"LIMIT {_MYSQL_MAX_LIMIT} OFFSET {offset}"
        if offset is None:
            return f"LIMIT {limit}"
        return f"LIMIT {limit} OFFSET {offset}"

    def array_contains_elem(self, field: str, item_expr: str) -> str:
        return f"JSON_CONTAINS({field}, CAST(QUOTE({item_expr}) AS JSON))"

    def std_dev(self, expr: str, pop: bool) -> str:
        return f"{'STDDEV_POP' if pop else 'STDDEV_SAMP'}({expr})"

    def json_array_agg(self, expr: str, distinct: bool = False) -> str:
        key = "DISTINCT " if distinct else ""
        return f"JSON_ARRAYAGG({key}{expr})"

    def string_concat(self, parts: list[str]) -> str:
        return f"CONCAT({', '.join(parts)})"

    def trim(self, input_expr: str, chars: str | None, side: str) -> str:
        modifier = {"both": "BOTH", "leading": "LEADING", "trailing": "TRAILING"}[side]
        if chars is None:
            func = {"both": "TRIM", "leading": "LTRIM", "trailing": "RTRIM"}[side]
            return f"{func}({input_expr})"
        # MySQL 仅 TRIM() 支持 FROM 子句；LTRIM/RTRIM 不支持，一律走 TRIM(modifier chars FROM x)
        return f"TRIM({modifier} {chars} FROM {input_expr})"

    def cast_to_text(self, expr: str) -> str:
        return f"CAST({expr} AS CHAR)"

    def substr(self, expr: str, start_0based: str, length: str | None) -> str:
        # MongoDB 0-based -> SQL 1-based；负下标 MySQL 不支持"从末尾起"，按 LENGTH 折算
        if re.fullmatch(r"-[0-9]+", start_0based or ""):
            start = f"(LENGTH({expr}) + ({start_0based})) + 1"
        else:
            start = f"({start_0based}) + 1"
        if length is None:
            return f"SUBSTRING({expr}, {start})"
        return f"SUBSTRING({expr}, {start}, {length})"

    def type_check(self, field: str, mongo_type: str) -> str:
        # MySQL 无 TYPEOF；以下为基于列值形态的最佳近似实现。
        # 真实类型需借助 information_schema，超出当前转换范围。
        t = str(mongo_type)
        if t == "null":
            return f"({field} IS NULL)"
        if t in ("int", "long"):
            return f"({field} REGEXP '{_RE_INT}')"
        if t in ("double", "decimal"):
            return f"({field} REGEXP '{_RE_FLOAT}')"
        if t == "number":
            return f"({field} REGEXP '{_RE_NUMBER}')"
        if t in ("bool", "boolean"):
            # MySQL 布尔以 TINYINT(0/1) 存储
            return f"({field} IN (0, 1))"
        if t == "date":
            return f"({field} REGEXP '{_RE_DATE}')"
        if t in ("object", "array"):
            json_type = "OBJECT" if t == "object" else "ARRAY"
            return (
                f"({field} IS NOT NULL AND JSON_VALID({field}) = 1 "
                f"AND JSON_TYPE({field}) = '{json_type}')"
            )
        if t == "string":
            # 近似：非空且不像数字
            return f"({field} IS NOT NULL AND {field} NOT REGEXP '{_RE_NOT_NUMERIC}')"
        # 未知类型别名，宽松回退
        return f"({field} IS NOT NULL)"

    def date_to_string(self, expr: str, mongo_format: str) -> str:
        translated = self._translate_date_format(mongo_format, _MYSQL_DATE_TOKEN_MAP)
        return f"DATE_FORMAT({expr}, '{translated}')"

    def date_part(self, expr: str, mongo_part: str) -> str:
        unit = _MYSQL_DATE_PART_MAP.get(mongo_part)
        if unit is None:
            return f"DATE_FORMAT({expr}, '%Y-%m-%d')"
        return f"EXTRACT({unit} FROM {expr})"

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
