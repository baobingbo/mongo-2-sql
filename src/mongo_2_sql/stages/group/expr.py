
"""
Group Expression Parser Module

解析 MongoDB $group 阶段的聚合表达式。

设计原则：
- 不支持的累加器（$first/$last 无确定性排序、未识别操作符）直接报错，不静默丢弃。
- $push/$addToSet/$stdDev* 走方言方法（dialect_json / dialect.std_dev），
  MySQL/PostgreSQL 未实现时给出 warning 并回退 SQLite 风格（仅 push/addToSet）。
"""

from typing import Any

from ...core.expr_parser_base import BaseExpressionParser
from ...core.stage_base import RenderContext


class GroupExpressionParser(BaseExpressionParser):
    """
    Group 表达式解析器。

    将 MongoDB $group 表达式解析为 SQL GROUP BY 和聚合函数。
    """

    @classmethod
    def parse(cls, group_spec: dict[str, Any], context: RenderContext) -> tuple[list[str], list[str], list[str]]:
        """
        解析 $group 规范。

        Args:
            group_spec: $group 规范字典
            context: 渲染上下文

        Returns:
            (group_by_columns, select_columns, having_conditions) 元组
        """
        group_by_columns: list[str] = []
        select_columns: list[str] = []
        having_conditions: list[str] = []

        # 处理 _id 字段（分组键）
        id_value = group_spec.get('_id')

        if id_value is None:
            # 全局分组：_id 输出为 NULL
            select_columns.append("NULL AS _id")
        elif isinstance(id_value, str):
            if id_value.startswith('$'):
                group_col = context.quote_field(id_value[1:])
                group_by_columns.append(group_col)
                select_columns.append(f'{group_col} AS _id')
            else:
                # 常量分组键
                select_columns.append(f"{context.dialect.quote_string(id_value)} AS _id")
        elif isinstance(id_value, dict):
            keys = list(id_value.keys())
            if len(keys) == 1 and isinstance(keys[0], str) and keys[0].startswith('$'):
                # 表达式分组键（如 {"_id": {"$toLower": "$category"}} / $sortByCount 的 dict 形式）
                expr_sql = cls._parse_expression(id_value[keys[0]], context)
                group_by_columns.append(expr_sql)
                select_columns.append(f'{expr_sql} AS _id')
            else:
                # 复合分组键
                group_cols, select_cols = cls._parse_group_key(id_value, context)
                group_by_columns.extend(group_cols)
                select_columns.extend(select_cols)
        else:
            # 字面量分组键（数字/布尔）
            select_columns.append(f"{cls._value_to_sql(id_value, context.dialect)} AS _id")

        # 处理累加器字段
        for field, expr in group_spec.items():
            if field == '_id':
                continue

            alias = context.dialect.quote_ident_smart(field)
            if isinstance(expr, dict):
                select_columns.append(cls._parse_accumulator(alias, expr, context))
            else:
                # 常量输出（MongoDB 允许）
                select_columns.append(f"{cls._value_to_sql(expr, context.dialect)} AS {alias}")

        return group_by_columns, select_columns, having_conditions

    @classmethod
    def _parse_group_key(cls, key_spec: dict[str, Any], context: RenderContext) -> tuple[list[str], list[str]]:
        """解析复合分组键。"""
        group_by_columns: list[str] = []
        select_columns: list[str] = []

        for key_name, key_value in key_spec.items():
            alias = context.dialect.quote_ident_smart(key_name)
            if isinstance(key_value, str) and key_value.startswith('$'):
                group_col = context.quote_field(key_value[1:])
                group_by_columns.append(group_col)
                select_columns.append(f'{group_col} AS {alias}')
            else:
                expr_sql = cls._parse_expression(key_value, context)
                group_by_columns.append(expr_sql)
                select_columns.append(f'{expr_sql} AS {alias}')

        return group_by_columns, select_columns

    @classmethod
    def _parse_accumulator(cls, output_field: str, expr: dict[str, Any], context: RenderContext) -> str:
        """
        解析累加器表达式。未识别的累加器抛出 ValueError（不静默丢列）。

        Args:
            output_field: 已引用的输出字段名
            expr: 累加器表达式字典（单键）
            context: 渲染上下文

        Returns:
            SQL 聚合表达式（含 AS 别名）
        """
        if not expr:
            raise ValueError(f"Empty accumulator expression for field '{output_field}'")

        operators = list(expr.keys())
        if len(operators) != 1:
            raise ValueError(
                f"Accumulator for field '{output_field}' must be a single-operator expression"
            )

        op = operators[0]
        value = expr[op]

        if op == '$count':
            # $count 忽略参数，统计组内文档数
            return "COUNT(*) AS " + output_field

        if op == '$sum':
            if value == 1:
                return "COUNT(*) AS " + output_field
            arg_sql = cls._parse_accumulator_arg(value, context)
            return f"SUM({arg_sql}) AS {output_field}"

        if op in ('$avg', '$min', '$max'):
            func_name = {'$avg': 'AVG', '$min': 'MIN', '$max': 'MAX'}[op]
            arg_sql = cls._parse_accumulator_arg(value, context)
            return f"{func_name}({arg_sql}) AS {output_field}"

        if op in ('$push', '$addToSet'):
            distinct = op == '$addToSet'
            arg_sql = cls._parse_accumulator_arg(value, context)
            fallback = f"JSON_GROUP_ARRAY({'DISTINCT ' if distinct else ''}{arg_sql})"
            return (
                cls.dialect_json(context, 'json_array_agg', (arg_sql, distinct), fallback)
                + f" AS {output_field}"
            )
        
        if op in ('$stdDevPop', '$stdDevSamp'):
            arg_sql = cls._parse_accumulator_arg(value, context)
            try:
                func_sql = context.dialect.std_dev(arg_sql, op == '$stdDevPop')
            except NotImplementedError:
                raise ValueError(
                    f"{op} is not supported for dialect '{context.dialect.name}' "
                    "(no deterministic SQL equivalent)"
                ) from None
            return f"{func_sql} AS {output_field}"

        if op in ('$first', '$last'):
            raise ValueError(
                f"{op} is not supported: without a deterministic $sort order "
                "the result would be arbitrary"
            )

        raise ValueError(f"Unsupported accumulator: {op}")

    @classmethod
    def _parse_accumulator_arg(cls, value: Any, context: RenderContext) -> str:
        """解析累加器参数（字段引用 / 表达式 / 字面量）。"""
        if isinstance(value, str) and value.startswith('$'):
            return context.quote_field(value[1:])
        return cls._parse_expression(value, context)

    @classmethod
    def _parse_expression(cls, value: Any, context: RenderContext) -> str:
        """解析表达式，返回 SQL 片段；无法解析时抛 ValueError。"""
        if value is None:
            raise ValueError("Cannot use null as an expression")

        if isinstance(value, str):
            if value.startswith('$'):
                return context.quote_field(value[1:])
            return cls._value_to_sql(value, context.dialect)

        if isinstance(value, (int, float, bool)):
            return cls._value_to_sql(value, context.dialect)

        if isinstance(value, dict):
            operators = list(value.keys())
            if len(operators) == 1 and isinstance(operators[0], str):
                from ...stages.project.expr import ProjectExpressionParser
                return ProjectExpressionParser._parse_expression_value(
                    operators[0], value[operators[0]], context
                )

        raise ValueError(f"Unsupported expression in $group: {value!r}")
