
"""
SQL Dialect Base Module

定义 SQLDialect 抽象基类，集中封装因数据库方言而异的 SQL 片段生成逻辑。

约定：
- 关系型核心算子（concat / trim / substr / date / type_check / 字面量与标识符引用）
  三种方言都必须实现。
- JSON / 数组类算子（json_each / json_extract / ...）SQLite 完整实现；
  MySQL / PostgreSQL 未实现的调用抛出 NotImplementedError，
  由调用方捕获后回退 SQLite 风格语法并产生 warning。
"""

import re
from abc import ABC, abstractmethod

# 常见 SQL 保留字（三方言并集的子集）：命中则强制加引号，避免生成非法 SQL。
# 注意：这不是安全边界——安全边界是「含非 [A-Za-z0-9_] 字符的标识符一律加引号」。
_COMMON_RESERVED_WORDS = frozenset({
    "all", "alter", "and", "as", "asc", "between", "by", "case", "check", "column",
    "constraint", "create", "cross", "current", "desc", "distinct", "drop", "else",
    "end", "escape", "except", "exists", "for", "foreign", "from", "full", "group",
    "having", "if", "in", "inner", "insert", "intersect", "into", "is", "join",
    "key", "left", "like", "limit", "not", "null", "offset", "on", "or", "order",
    "outer", "over", "primary", "range", "references", "right", "select", "set",
    "table", "then", "to", "union", "unique", "update", "values", "view", "when",
    "where", "with", "user", "day", "month", "year", "hour", "minute", "second",
    "date", "time", "timestamp", "text", "char", "character", "varchar", "binary",
    "blob", "integer", "int", "real", "float", "double", "decimal", "numeric",
    "boolean", "string", "precision", "interval", "collate", "collation",
    "convert", "cursor", "describe", "function", "procedure", "temporary",
    "transaction", "commit", "rollback", "using",
})

_IDENT_PART = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class SQLDialect(ABC):
    """
    SQL 方言抽象基类。

    每个方法返回一段可直接拼接到最终 SQL 的片段（不含外层括号时的边界由调用方决定）。
    """

    #: 方言标识，等于 get_dialect 注册名
    name: str = "base"

    #: 需要强制引用的标识符集合
    RESERVED_WORDS = _COMMON_RESERVED_WORDS

    @abstractmethod
    def quote_ident(self, ident: str) -> str:
        """
        引用标识符（表名 / 列名 / 别名）。

        Args:
            ident: 可能带点号的标识符（如 t.name）

        Returns:
            引用后的标识符（内嵌引号已转义）
        """

    def quote_ident_smart(self, ident: str) -> str:
        """
        智能引用：安全且非保留字的标识符保持裸写（保持输出稳定），
        否则（含特殊字符 / 命中保留字）按方言加引号。

        安全边界：任何含非 [A-Za-z0-9_] 字符（点号除外）的段都会加引号，
        因此注入串（分号、引号、空格等）必然被封闭在引号内。
        """
        parts = ident.split(".")
        for part in parts:
            if not _IDENT_PART.match(part):
                return self.quote_ident(ident)
        for part in parts:
            if part.lower() in self.RESERVED_WORDS:
                return self.quote_ident(ident)
        return ident

    @abstractmethod
    def quote_string(self, s: str) -> str:
        """
        将字符串安全地转为 SQL 字符串字面量（含引号与转义）。

        Args:
            s: 原始字符串

        Returns:
            形如 '...' 的安全字面量
        """

    def literal(self, value) -> str:
        """将 Python 字面量转为安全 SQL 字面量（委托核心转换，供各阶段复用）。"""
        from ..core.expr_parser_base import BaseExpressionParser
        return BaseExpressionParser._value_to_sql(value, dialect=self)

    @abstractmethod
    def escape_char(self) -> str:
        """本方言 LIKE 使用的 ESCAPE 字符（MySQL 使用 '!'，避免反斜杠被字面量吞掉）。"""

    @abstractmethod
    def limit_offset(self, limit: int | None, offset: int | None) -> str:
        """
        生成 LIMIT/OFFSET 子句（可为空串）。

        MySQL / SQLite 不允许 OFFSET 单独出现：
        - SQLite 用 LIMIT -1 OFFSET n
        - MySQL 用 LIMIT <max> OFFSET n
        - PostgreSQL 允许 OFFSET n 单独出现
        """

    def divide(self, left: str, right: str) -> str:
        """生成除法表达式（默认 a / b；SQLite 覆盖为浮点除法）。"""
        return f"({left}) / ({right})"

    @abstractmethod
    def string_concat(self, parts: list[str]) -> str:
        """字符串拼接表达式。"""

    @abstractmethod
    def trim(self, input_expr: str, chars: str | None, side: str) -> str:
        """TRIM 表达式（side: both/leading/trailing）。"""

    @abstractmethod
    def cast_to_text(self, expr: str) -> str:
        """转换为文本类型。"""

    @abstractmethod
    def substr(self, expr: str, start_0based: str, length: str | None) -> str:
        """子串提取（MongoDB 0-based -> 各方言 1-based，负下标语义由实现处理）。"""

    @abstractmethod
    def type_check(self, field: str, mongo_type: str) -> str:
        """BSON 类型判定条件。"""

    @abstractmethod
    def date_to_string(self, expr: str, mongo_format: str) -> str:
        """日期格式化为字符串。"""

    @abstractmethod
    def date_part(self, expr: str, mongo_part: str) -> str:
        """提取日期部分。"""

    def array_contains_elem(self, field: str, item_expr: str) -> str:
        """判断 JSON 数组字段是否包含某元素（对应 $all 元素匹配）。"""
        raise NotImplementedError(
            f"JSON array element containment is not supported for dialect '{self.name}' yet"
        )

    def std_dev(self, expr: str, pop: bool) -> str:
        """总体/样本标准差（对应 $stdDevPop / $stdDevSamp）。"""
        raise NotImplementedError(
            f"stddev is not supported for dialect '{self.name}' yet"
        )

    def json_each(self, expr: str) -> str:
        """展开 JSON 数组为行集（对应 SQLite JSON_EACH）。"""
        raise NotImplementedError(
            f"JSON array iteration (json_each) is not supported for dialect '{self.name}' yet"
        )

    def json_extract(self, expr: str, path: str) -> str:
        """按路径提取 JSON 值。"""
        raise NotImplementedError(
            f"JSON extraction (json_extract) is not supported for dialect '{self.name}' yet"
        )

    def json_array_length(self, expr: str) -> str:
        """JSON 数组长度。"""
        raise NotImplementedError(
            f"JSON array length is not supported for dialect '{self.name}' yet"
        )

    def json_array_agg(self, expr: str, distinct: bool = False) -> str:
        """将行集聚合成 JSON 数组（对应 $push / $addToSet）。"""
        raise NotImplementedError(
            f"JSON array aggregation is not supported for dialect '{self.name}' yet"
        )

    def json_type(self, expr: str) -> str:
        """返回 JSON 值的类型。"""
        raise NotImplementedError(
            f"JSON type inspection is not supported for dialect '{self.name}' yet"
        )

    def json_valid(self, expr: str) -> str:
        """判断字符串是否为合法 JSON。"""
        raise NotImplementedError(
            f"JSON validity check is not supported for dialect '{self.name}' yet"
        )
