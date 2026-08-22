
"""
Match Expression Parser Module

解析 MongoDB $match 阶段的查询表达式。

设计原则：
- 无法安全转换的算子/条件一律抛出 ValueError，绝不静默丢弃
  （静默丢弃会让条件消失、退化为全表匹配，是最危险的一类错误）。
- 所有字面量经 dialect.quote_string 转义，所有标识符经
  context.quote_field 安全引用（保留字/特殊字符自动加引号）。
"""

import re
from typing import Any

from ...core.expr_parser_base import BaseExpressionParser
from ...core.stage_base import RenderContext


class MatchExpressionParser(BaseExpressionParser):
    """
    Match 表达式解析器。

    将 MongoDB 查询表达式解析为 SQL WHERE 子句。
    """

    # 逻辑操作符
    LOGICAL_OPERATORS: frozenset[str] = frozenset({'$and', '$or', '$nor', '$not'})

    # 元素操作符
    ELEMENT_OPERATORS: frozenset[str] = frozenset({'$exists', '$type'})

    # 评估操作符（$text/$where/$expr 不支持，遇到即报错）
    EVALUATION_OPERATORS: frozenset[str] = frozenset({'$regex', '$text', '$where', '$expr'})

    # 数组操作符（$elemMatch 不支持，遇到即报错）
    ARRAY_OPERATORS: frozenset[str] = frozenset({'$all', '$elemMatch', '$size'})

    # 比较操作符
    COMPARISON_OPERATORS: frozenset[str] = frozenset({'$eq', '$ne', '$gt', '$gte', '$lt', '$lte', '$in', '$nin'})

    # LIKE 中需要按 ESCAPE 字符转义的元字符
    _LIKE_META = re.compile(r"[%_]")
    # 无法转换为 LIKE 的正则元字符（字符类/量词/交替/分组/反斜杠转义）
    # 注意：裸 '.' 是受支持的（转为 LIKE 的 '_'），不在此列
    _REGEX_UNSUPPORTED = re.compile(r"[*+()\[\]{}|]")

    @classmethod
    def parse(cls, query: dict[str, Any], context: RenderContext) -> str:
        """
        解析查询表达式并生成 SQL WHERE 子句。

        Args:
            query: MongoDB 查询表达式
            context: 渲染上下文

        Returns:
            SQL WHERE 子句字符串
        """
        if not query:
            return ""

        return cls._parse_query(query, context)

    @classmethod
    def _parse_query(cls, query: dict[str, Any], context: RenderContext) -> str:
        """解析查询字典。"""
        conditions = []

        for key, value in query.items():
            if key.startswith('$'):
                condition = cls._parse_top_level_operator(key, value, context)
            else:
                condition = cls._parse_field_condition(key, value, context)
            if condition:
                conditions.append(condition)

        if not conditions:
            return ""

        if len(conditions) == 1:
            return conditions[0]

        return cls._format_conditions_with_newlines(conditions)

    @classmethod
    def _parse_top_level_operator(cls, operator: str, value: Any, context: RenderContext) -> str:
        """解析顶级 $ 操作符（$and/$or/$nor/$not；$expr/$where 不支持）。"""
        if operator == '$expr':
            raise ValueError(
                "$expr in $match is not supported; "
                "use field-to-field comparison via a $lookup pipeline or rewrite the condition"
            )
        if operator == '$where':
            raise ValueError("$where is not supported (JavaScript expressions cannot be converted to SQL)")
        return cls._parse_logical_operator(operator, value, context)

    @classmethod
    def _parse_logical_operator(cls, operator: str, value: Any, context: RenderContext) -> str:
        """
        解析逻辑操作符。

        空数组语义与 MongoDB 对齐：$and:[] 匹配全部（1=1），
        $or:[] 匹配空集（1=0），$nor:[] 匹配全部（1=1）。
        """
        if operator not in ('$and', '$or', '$nor', '$not'):
            raise ValueError(f"Unsupported top-level operator in $match: {operator}")

        if operator in ('$and', '$or', '$nor'):
            if not isinstance(value, list):
                raise ValueError(f"{operator} requires an array")
            if not value:
                return {'$and': '1=1', '$or': '1=0', '$nor': '1=1'}[operator]
            conditions = [cls._parse_query(item, context) for item in value]
            conditions = [c for c in conditions if c]
            if not conditions:
                return {'$and': '1=1', '$or': '1=0', '$nor': '1=1'}[operator]
            if operator == '$and':
                return f"({' AND '.join(conditions)})"
            if operator == '$or':
                return f"({' OR '.join(conditions)})"
            return f"(NOT ({' OR '.join(conditions)}))"

        # 顶级 $not（罕见）：操作数必须是查询文档
        if not isinstance(value, dict):
            raise ValueError("top-level $not requires a query document")
        condition = cls._parse_query(value, context)
        return f"(NOT ({condition}))"

    @classmethod
    def _parse_field_condition(cls, field: str, value: Any, context: RenderContext) -> str:
        """解析字段条件。"""
        quoted_field = cls._quote_field(field, context)

        if isinstance(value, dict):
            return cls._parse_operator_condition(quoted_field, value, context)

        # null 比较：SQL 三值逻辑下 =/!= NULL 恒假，必须用 IS [NOT] NULL
        if value is None:
            return f"({quoted_field} IS NULL)"

        sql_value = cls._value_to_sql(value, context.dialect)
        return f"({quoted_field} = {sql_value})"

    @classmethod
    def _parse_operator_condition(cls, field: str, operators: dict[str, Any], context: RenderContext) -> str:
        """解析操作符条件（键必须全部以 $ 开头；子文档条件不支持）。"""
        # {"$regex": ..., "$options": ...} 是 MongoDB 的规范写法：
        # $options 是 $regex 的附属键，不是独立操作符
        if '$regex' in operators:
            if set(operators.keys()) - {'$regex', '$options'}:
                raise ValueError(
                    "Only '$options' may accompany '$regex' in a field condition"
                )
            return cls._parse_regex_operator(field, operators, context)

        conditions = []

        for op, value in operators.items():
            if not isinstance(op, str) or not op.startswith('$'):
                raise ValueError(
                    f"Nested subdocument condition is not supported: '{op}' in field condition"
                )
            conditions.append(cls._parse_single_operator(field, op, value, context))

        if len(conditions) == 1:
            return conditions[0]

        return f"({' AND '.join(conditions)})"

    @classmethod
    def _parse_single_operator(cls, field: str, operator: str, value: Any, context: RenderContext) -> str:
        """解析单个操作符（字段上下文）。未识别的操作符直接报错。"""
        # $not 在字段上下文：操作数可以是操作符表达式或正则
        if operator == '$not':
            return cls._parse_not_operator(field, value, context)

        if operator in cls.COMPARISON_OPERATORS:
            return cls._parse_comparison_operator(field, operator, value, context)

        if operator in cls.ELEMENT_OPERATORS:
            return cls._parse_element_operator(field, operator, value, context)

        if operator in cls.ARRAY_OPERATORS:
            return cls._parse_array_operator(field, operator, value, context)

        if operator in cls.EVALUATION_OPERATORS:
            return cls._parse_evaluation_operator(field, operator, value, context)

        raise ValueError(f"Unsupported operator in $match: {operator}")

    @classmethod
    def _parse_not_operator(cls, field: str, value: Any, context: RenderContext) -> str:
        """
        解析字段上下文的 $not：
        - {"$not": {"$regex": ...}} / {"$not": {"$gt": ...}} -> NOT(子条件)
        - {"$not": "regexString"}  -> NOT(LIKE 正则条件)
        其他形式报错（此前对字符串操作数生成 NOT 'abc' 恒真，语义完全相反）。
        """
        if isinstance(value, str):
            inner = cls._parse_regex_operator(field, value, context)
            return f"(NOT {inner})"

        if isinstance(value, dict):
            keys = list(value.keys())
            if len(keys) != 1:
                raise ValueError("$not requires a single-operator expression or a regex string")
            op = keys[0]
            if op == '$regex':
                inner = cls._parse_regex_operator(field, value[op], context)
            elif (
                op in cls.COMPARISON_OPERATORS
                or op in cls.ELEMENT_OPERATORS
                or op in cls.ARRAY_OPERATORS
            ):
                inner = cls._parse_single_operator(field, op, value[op], context)
            else:
                raise ValueError(f"Unsupported operand for $not: {op}")
            return f"(NOT {inner})"

        raise ValueError("$not requires an operator expression or a regex string")

    @classmethod
    def _parse_comparison_operator(cls, field: str, operator: str, value: Any, context: RenderContext) -> str:
        """解析比较操作符。"""
        op_map = {
            '$eq': '=',
            '$ne': '!=',
            '$gt': '>',
            '$gte': '>=',
            '$lt': '<',
            '$lte': '<=',
        }

        if operator in op_map:
            # null 比较必须走 IS [NOT] NULL
            if value is None:
                if operator == '$eq':
                    return f"({field} IS NULL)"
                if operator == '$ne':
                    return f"({field} IS NOT NULL)"
            sql_value = cls._value_to_sql(value, context.dialect)
            return f"({field} {op_map[operator]} {sql_value})"

        if operator == '$in':
            if not isinstance(value, list):
                raise ValueError("$in requires an array")
            if not value:
                return "1=0"
            values_sql = ', '.join(cls._value_to_sql(v, context.dialect) for v in value)
            return f"({field} IN ({values_sql}))"

        if operator == '$nin':
            if not isinstance(value, list):
                raise ValueError("$nin requires an array")
            if not value:
                return "1=1"
            values_sql = ', '.join(cls._value_to_sql(v, context.dialect) for v in value)
            return f"({field} NOT IN ({values_sql}))"

        raise ValueError(f"Unsupported comparison operator: {operator}")

    @classmethod
    def _parse_element_operator(cls, field: str, operator: str, value: Any, context: RenderContext) -> str:
        """解析元素操作符。"""
        if operator == '$exists':
            if value:
                return f"({field} IS NOT NULL)"
            return f"({field} IS NULL)"

        if operator == '$type':
            return cls._parse_type_operator(field, value, context)

        raise ValueError(f"Unsupported element operator: {operator}")

    @classmethod
    def _parse_type_operator(cls, field: str, value: Any, context: RenderContext) -> str:
        """解析 $type 操作符（支持类型别名或别名列表）。"""
        if isinstance(value, list):
            if not value:
                return "1=0"
            parts = [context.dialect.type_check(field, item) for item in value]
            if len(parts) == 1:
                return parts[0]
            return f"({' OR '.join(parts)})"
        return context.dialect.type_check(field, value)

    @classmethod
    def _parse_array_operator(cls, field: str, operator: str, value: Any, context: RenderContext) -> str:
        """解析数组操作符。"""
        if operator == '$size':
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("$size requires a non-negative integer")
            return cls.dialect_json(
                context, 'json_array_length', (field,), f"JSON_ARRAY_LENGTH({field})"
            ) + f" = {value}"

        if operator == '$all':
            if not isinstance(value, list):
                raise ValueError("$all requires an array")
            if not value:
                return "1=1"
            # 元素级匹配（此前的 LIKE 子串匹配会把恰好包含子串的文档误判为命中）
            conditions = [
                f"({context.dialect.array_contains_elem(field, cls._value_to_sql(item, context.dialect))})"
                for item in value
            ]
            if len(conditions) == 1:
                return conditions[0]
            return f"({' AND '.join(conditions)})"

        if operator == '$elemMatch':
            raise ValueError(
                "$elemMatch is not supported (requires a correlated EXISTS subquery over JSON_EACH)"
            )

        raise ValueError(f"Unsupported array operator: {operator}")

    @classmethod
    def _parse_evaluation_operator(cls, field: str, operator: str, value: Any, context: RenderContext) -> str:
        """解析评估操作符（仅 $regex 可用；$text/$where/$expr 不支持）。"""
        if operator == '$regex':
            return cls._parse_regex_operator(field, value, context)

        raise ValueError(f"{operator} is not supported in $match")

    @classmethod
    def _parse_regex_operator(cls, field: str, value: Any, context: RenderContext) -> str:
        """
        解析 $regex（转换为带 ESCAPE 的 LIKE）。

        模式经 dialect.quote_string 转义；ESCAPE 字符按方言选择
        （MySQL 用 '!'，反斜杠会被字符串字面量吞掉）。
        含无法转换的正则元字符（字符类/量词/交替/分组/反斜杠转义）时报错，
        绝不静默输出错误的 LIKE。
        """
        if isinstance(value, dict):
            pattern = value.get('$regex', '')
            options = value.get('$options', '')
        else:
            pattern = value
            options = ''

        if not isinstance(pattern, str):
            raise ValueError("$regex requires a string pattern")
        if not isinstance(options, str):
            raise ValueError("$options requires a string")
        if options and not set(options) <= {'i'}:
            raise ValueError(f"Unsupported $regex options: {options!r} (only 'i' is supported)")

        esc = context.dialect.escape_char()
        like_pattern = cls._regex_to_like(pattern, esc)
        literal = context.dialect.quote_string(like_pattern)
        escape_clause = f" ESCAPE {context.dialect.quote_string(esc)}"

        case_insensitive = 'i' in options
        # MySQL 的 LIKE 对 ASCII 默认不区分大小写，无需 LOWER
        if not case_insensitive or context.dialect.name == 'mysql':
            return f"({field} LIKE {literal}{escape_clause})"
        return f"(LOWER({field}) LIKE LOWER({literal}){escape_clause})"

    @classmethod
    def _regex_to_like(cls, pattern: str, escape_char: str) -> str:
        """
        将正则表达式转换为 SQL LIKE 模式。

        仅支持锚点(^ $)、任意单字符(.)、任意串(.*)、任意 0/1 串(.?) 与字面量；
        其余正则特性（字符类、+ * {} 量词、| 交替、分组、反斜杠转义）抛出 ValueError。
        """
        if '\\' in pattern:
            raise ValueError(f"Unsupported regex features in pattern: {pattern!r}")
        has_start = pattern.startswith('^')
        has_end = pattern.endswith('$')
        body = pattern[1:] if has_start else pattern
        body = body[:-1] if has_end else body

        body = body.replace('.*', '%').replace('.?', '_')
        if cls._REGEX_UNSUPPORTED.search(body):
            raise ValueError(f"Unsupported regex features in pattern: {pattern!r}")
        body = body.replace('.', '_')

        # 用 ESCAPE 字符保护 LIKE 元字符（先保护 ESCAPE 字符自身）
        body = body.replace(escape_char, escape_char + escape_char)
        body = cls._LIKE_META.sub(lambda m: escape_char + m.group(0), body)

        if not has_start:
            body = '%' + body
        if not has_end:
            body = body + '%'
        return body

    @classmethod
    def _quote_field(cls, field: str, context: RenderContext) -> str:
        """引用字段名（带 FROM 别名、按方言安全引用；嵌套路径不支持）。"""
        if '.' in field:
            raise ValueError(
                f"Dotted field path is not supported in $match: {field!r} "
                "(JSON nested fields are not addressable)"
            )
        return context.quote_field(field)

    @classmethod
    def _format_conditions_with_newlines(cls, conditions: list[str]) -> str:
        """用换行符格式化条件组。"""
        if not conditions:
            return ""
        if len(conditions) == 1:
            return conditions[0]
        return "\n AND ".join(conditions)
