"""
Project Expression Parser Module

解析 MongoDB $project 阶段的投影表达式。
"""

from typing import Any

from ...core.expr_parser_base import BaseExpressionParser
from ...core.stage_base import RenderContext

# $project 阶段可内联处理的聚合函数集合。
# 不含 $first/$last（无确定性排序）与 $push/$addToSet（行集聚合不属于标量投影），
# 遇到这些操作符时 _parse_expression_value 会抛出 ValueError。
_AGGREGATION_FUNCTIONS = frozenset({
    '$sum', '$avg', '$min', '$max', '$count',
})


class ProjectExpressionParser(BaseExpressionParser):
    """
    Project 表达式解析器。
    
    将 MongoDB 投影表达式解析为 SQL SELECT 列。
    """
    
    @classmethod
    def parse(cls, projection: dict[str, Any], context: RenderContext, is_post_aggregation: bool = False) -> list[str]:
        """
        解析投影表达式并生成 SQL SELECT 列。
        
        Args:
            projection: MongoDB 投影表达式
            context: 渲染上下文
            is_post_aggregation: 是否在聚合之后进行投影
            
        Returns:
            SQL SELECT 列列表
        """
        columns = []
        
        # 检查是否是包含/排除模式
        inclusion_mode = cls._determine_inclusion_mode(projection)

        # 排除模式（含 _id:0）需要知道表的全部列才能表达"除某列外全选"，
        # 本转换器没有 schema 元数据，生成 SELECT * 会悄悄输出错误结果 —— 直接报错。
        if not inclusion_mode and any(
            (v == 0 or v is False) for v in projection.values()
        ):
            raise ValueError(
                "Exclusion projection (field: 0) is not supported: it requires table "
                "schema metadata. Use inclusion projection (field: 1) or $addFields."
            )

        for field, value in projection.items():
            if field == '_id':
                # _id 字段特殊处理
                if value == 0 or value is False:
                    # 走到这里说明其余字段都是包含模式（1/表达式）
                    continue  # 排除 _id
                elif value == 1 or value is True:
                    if is_post_aggregation:
                        # 在聚合后，_id 是分组字段，应该引用分组键
                        if context.group_by_columns:
                            # 使用第一个分组字段作为 _id
                            group_field = context.group_by_columns[0]
                            # 移除表前缀获取纯字段名
                            if '.' in group_field:
                                pure_field = group_field.split('.')[-1]
                            else:
                                pure_field = group_field
                            columns.append(cls._create_column(pure_field, None, context, is_post_aggregation))
                        else:
                            # 如果没有分组字段，使用字面量
                            columns.append(cls._create_column('_id', None, context, is_post_aggregation))
                    else:
                        # 聚合前，_id 是普通字段
                        columns.append(cls._create_column('_id', None, context, is_post_aggregation))
                continue
            
            if inclusion_mode:
                # 包含模式：value = 1 表示包含字段
                if value == 1 or value is True:
                    column = cls._create_column(field, None, context, is_post_aggregation)
                    columns.append(column)
                elif isinstance(value, dict):
                    # 表达式投影
                    column = cls._parse_expression_projection(field, value, context, is_post_aggregation)
                    if column:
                        columns.append(column)
                elif isinstance(value, str) and value.startswith('$'):
                    # 字段重命名：{"new_name": "$old_name"}
                    column = cls._parse_field_rename(field, value, context, is_post_aggregation)
                    if column:
                        columns.append(column)
                else:
                    # 字面量值（用于 $addFields）：{"field": "literal_value"}
                    column = cls._parse_literal_value(field, value, context, is_post_aggregation)
                    if column:
                        columns.append(column)
            else:
                # 排除模式：value = 0 表示排除字段
                # 表达式投影在两种模式下都应该工作
                if value == 0 or value is False:
                    continue
                elif isinstance(value, dict):
                    # 表达式投影在排除模式下也应该处理
                    column = cls._parse_expression_projection(field, value, context, is_post_aggregation)
                    if column:
                        columns.append(column)
                elif isinstance(value, str) and value.startswith('$'):
                    # 字段重命名：{"new_name": "$old_name"}
                    column = cls._parse_field_rename(field, value, context, is_post_aggregation)
                    if column:
                        columns.append(column)
                else:
                    # 字面量值（用于 $addFields）：{"field": "literal_value"}
                    column = cls._parse_literal_value(field, value, context, is_post_aggregation)
                    if column:
                        columns.append(column)
        
        return columns
    
    @classmethod
    def _determine_inclusion_mode(cls, projection: dict[str, Any]) -> bool:
        """
        确定投影模式是包含还是排除。
        
        Args:
            projection: 投影字典
            
        Returns:
            True 表示包含模式，False 表示排除模式
        """
        # 如果有任何字段值为 1 或 True（除了 _id），则是包含模式
        for field, value in projection.items():
            if field != '_id' and (value == 1 or value is True):
                return True
        
        # 如果所有字段都是 0 或 False，则是排除模式
        # 在排除模式下，我们需要选择所有字段
        return False
    
    @classmethod
    def _create_column(cls, field: str, alias: str | None, context: RenderContext, is_post_aggregation: bool = False) -> str:
        """
        创建 SELECT 列。
        
        Args:
            field: 字段名
            alias: 别名
            context: 渲染上下文
            is_post_aggregation: 是否在聚合之后进行投影
            
        Returns:
            SQL 列表达式
        """
        # 处理字段路径
        if is_post_aggregation:
            # 在聚合后，直接使用字段名（不加表前缀）—— 这些是聚合结果字段
            quoted_field = context.dialect.quote_ident_smart(field)
        else:
            if '.' in field:
                raise ValueError(
                    f"Dotted field path is not supported in $project: {field!r}"
                )
            quoted_field = context.quote_field(field)
        
        # 别名（含字段名回退）统一走智能引用：保留字段名（如 order）必须加引号
        safe_alias = context.dialect.quote_ident_smart(alias or field)
        return f"{quoted_field} AS {safe_alias}"
    
    @classmethod
    def _parse_expression_projection(cls, alias: str, expr: dict[str, Any], context: RenderContext, is_post_aggregation: bool = False) -> str | None:
        """
        解析表达式投影。
        
        Args:
            alias: 输出字段别名
            expr: 表达式字典
            context: 渲染上下文
            is_post_aggregation: 是否在聚合之后进行投影
            
        Returns:
            SQL 列表达式，或 None
        """
        if not expr:
            raise ValueError(f"Empty projection expression for field '{alias}'")
        
        # 获取操作符
        operators = list(expr.keys())
        if len(operators) != 1:
            raise ValueError(
                f"Projection expression for field '{alias}' must be a single-operator "
                "document"
            )
        
        op = operators[0]
        value = expr[op]
        
        # 解析表达式（未知操作符会抛 ValueError）
        sql_expr = cls._parse_expression_value(op, value, context)
        safe_alias = context.dialect.quote_ident_smart(alias)
        return f"{sql_expr} AS {safe_alias}"
    
    @classmethod
    def _parse_field_rename(cls, alias: str, field_ref: str, context: RenderContext, is_post_aggregation: bool = False) -> str | None:
        """
        解析字段重命名投影。
        
        Args:
            alias: 新字段名
            field_ref: 字段引用（如 "$old_name"）
            context: 渲染上下文
            is_post_aggregation: 是否在聚合之后进行投影
            
        Returns:
            SQL 列表达式，或 None
        """
        if not field_ref.startswith('$'):
            raise ValueError(f"Field rename value must be a field reference, got: {field_ref!r}")
        
        # 提取字段名
        field_name = field_ref[1:]  # 移除开头的 $
        safe_alias = context.dialect.quote_ident_smart(alias)
        
        # 在聚合后，直接使用字段名（不加表前缀）
        if is_post_aggregation:
            return f"{context.dialect.quote_ident_smart(field_name)} AS {safe_alias}"
        # 正常情况，添加表前缀
        return f"{context.quote_field(field_name)} AS {safe_alias}"
    
    @classmethod
    def _parse_literal_value(cls, alias: str, value: Any, context: RenderContext, is_post_aggregation: bool = False) -> str | None:
        """
        解析字面量值投影（主要用于 $addFields）。
        
        Args:
            alias: 输出字段别名
            value: 字面量值
            context: 渲染上下文
            is_post_aggregation: 是否在聚合之后进行投影
            
        Returns:
            SQL 列表达式，或 None
        """
        sql_literal = cls._value_to_sql(value, context.dialect)
        safe_alias = context.dialect.quote_ident_smart(alias)
        return f"{sql_literal} AS {safe_alias}"
    
    @classmethod
    def _parse_expression_value(cls, operator: str, value: Any, context: RenderContext) -> str | None:
        """
        解析表达式值。
        
        Args:
            operator: 操作符
            value: 操作数值
            context: 渲染上下文
            
        Returns:
            SQL 表达式，或 None
        """
        # 字段引用
        # 注意：必须先排除已知操作符，否则 {"$toLower": "$name"} 这类
        # 「单字段操作数」表达式会被误判为字段引用，导致操作符被静默丢弃。
        if not cls.is_known_operator(operator) and (
            operator == '$' or (isinstance(value, str) and value.startswith('$') and '.' not in value)
        ):
            # 简单字段引用
            field = value if isinstance(value, str) else operator
            field = field.removeprefix('$')
            
            # 检查是否在聚合后进行投影
            if context.has_aggregation and len(context.group_by_columns) > 0:
                # 在聚合后，直接使用字段名（不加表前缀）
                # 因为这些是聚合结果字段
                return field
            else:
                # 正常情况，添加表前缀
                table_alias = context.from_alias or 't'
                return f'{table_alias}.{field}'
        
        # 字面量
        if operator == '$literal':
            return cls._value_to_sql(value)
        
        # 算术操作符
        if operator in cls.ARITHMETIC_OPERATORS:
            return cls._parse_arithmetic_operator(operator, value, context)
        
        # 字符串操作符
        if operator in cls.STRING_OPERATORS:
            return cls._parse_string_operator(operator, value, context)
        
        # 日期操作符
        if operator in cls.DATE_OPERATORS:
            return cls._parse_date_operator(operator, value, context)
        
        # 条件操作符
        if operator in cls.CONDITIONAL_OPERATORS:
            return cls._parse_conditional_operator(operator, value, context)
        
        # 比较操作符
        if operator in cls.COMPARISON_OPERATORS:
            return cls._parse_comparison_operator(operator, value, context)
        
        # 数组操作符
        if operator in cls.ARRAY_OPERATORS:
            return cls._parse_array_operator(operator, value, context)
        
        # 聚合函数（在 project 阶段）
        if operator in _AGGREGATION_FUNCTIONS:
            return cls._parse_aggregation_function(operator, value, context)
        
        raise ValueError(f"Unsupported operator in $project: {operator}")
    
    @classmethod
    def _parse_arithmetic_operator(cls, operator: str, value: Any, context: RenderContext) -> str:
        """
        解析算术操作符。
        
        Args:
            operator: 操作符
            value: 操作数值（数组）
            context: 渲染上下文
            
        Returns:
            SQL 算术表达式
        """
        op_map = {
            '$add': '+',
            '$subtract': '-',
            '$multiply': '*',
            '$divide': '/',
            '$mod': '%',
        }
        
        sql_op = op_map.get(operator, '+')
        
        if not isinstance(value, list) or len(value) < 2:
            raise ValueError(f"{operator} requires an array of at least 2 operands")
        
        # $divide 走方言方法（SQLite 需要强制浮点除法）
        if operator == '$divide':
            if len(value) != 2:
                raise ValueError("$divide requires exactly 2 operands")
            left = cls._parse_operand(value[0], context)
            right = cls._parse_operand(value[1], context)
            return context.dialect.divide(left, right)
        
        # 解析每个操作数（_parse_operand 支持嵌套表达式递归）
        operands = [cls._parse_operand(item, context) for item in value]
        
        # 用操作符连接所有操作数
        return f"({f' {sql_op} '.join(operands)})"
    
    @classmethod
    def _parse_string_operator(cls, operator: str, value: Any, context: RenderContext) -> str:
        """
        解析字符串操作符。
        
        Args:
            operator: 操作符
            value: 操作数值
            context: 渲染上下文
            
        Returns:
            SQL 字符串表达式
        """
        if operator == '$concat':
            if not isinstance(value, list):
                raise ValueError("$concat requires an array of strings")
            
            parts = [cls._parse_operand(item, context) for item in value]
            
            # SQLite 直到 3.44 才提供 CONCAT()，用 || 保证低版本也可执行；
            # 其余方言（如 MySQL）由 dialect 决定使用 CONCAT()
            return context.dialect.string_concat(parts)
        
        if operator == '$toLower':
            expr = cls._parse_operand(value, context)
            return f"LOWER({expr})"
        
        if operator == '$toUpper':
            expr = cls._parse_operand(value, context)
            return f"UPPER({expr})"
        
        if operator == '$toString':
            expr = cls._parse_operand(value, context)
            return context.dialect.cast_to_text(expr)
        
        if operator in ('$strLenCP', '$strLenBytes'):
            expr = cls._parse_operand(value, context)
            return f"LENGTH({expr})"
        
        if operator in ('$substr', '$substrBytes', '$substrCP'):
            if not isinstance(value, list) or len(value) < 2:
                raise ValueError(f"{operator} requires [string, start, length]")
            
            str_expr = cls._parse_operand(value[0], context)
            length = cls._parse_operand(value[2], context) if len(value) > 2 else f'LENGTH({str_expr})'

            # MongoDB 起始下标是 0-based；1-based 转换由 dialect.substr 负责
            start_raw = value[1]
            if isinstance(start_raw, (int, float)) and not isinstance(start_raw, bool):
                start_0based = str(int(start_raw))
            else:
                start_0based = cls._parse_operand(start_raw, context)

            return context.dialect.substr(str_expr, start_0based, length)
        
        if operator in ('$trim', '$ltrim', '$rtrim'):
            return cls._parse_trim_operator(operator, value, context)
        
        return ""
    
    @classmethod
    def _parse_trim_operator(cls, operator: str, value: Any, context: RenderContext) -> str:
        """
        解析 $trim / $ltrim / $rtrim 操作符。
        
        MongoDB 语法为 { $trim: { input: <expr>, chars: <expr> } }，
        chars 省略时默认去除空白字符。
        
        Args:
            operator: 操作符（$trim / $ltrim / $rtrim）
            value: 操作数文档
            context: 渲染上下文
            
        Returns:
            SQL TRIM 表达式
            
        Raises:
            ValueError: 缺少 input 时抛出
        """
        side_map = {'$trim': 'both', '$ltrim': 'leading', '$rtrim': 'trailing'}
        side = side_map[operator]

        if isinstance(value, dict):
            if 'input' not in value:
                raise ValueError(f"{operator} requires an 'input' field")
            input_expr = cls._parse_operand(value['input'], context)
            chars = value.get('chars')
        else:
            # 容错：允许直接传入字段引用或字面量
            input_expr = cls._parse_operand(value, context)
            chars = None

        # MySQL / PostgreSQL 的 TRIM(chars FROM input) 语法与 SQLite TRIM(input, chars) 不同，
        # 交由 dialect.trim 统一处理
        chars_expr = cls._parse_operand(chars, context) if chars is not None else None
        return context.dialect.trim(input_expr, chars_expr, side)
    
    @classmethod
    def _parse_date_operator(cls, operator: str, value: Any, context: RenderContext) -> str:
        """
        解析日期操作符。
        
        Args:
            operator: 操作符
            value: 操作数值
            context: 渲染上下文
            
        Returns:
            SQL 日期表达式
        """
        if operator == '$dateToString' and isinstance(value, dict):
            date = value.get('date', '')
            format_str = value.get('format', '%Y-%m-%d')

            date_expr = cls._parse_operand(date, context)
            return context.dialect.date_to_string(date_expr, format_str)

        # 其他日期部分操作符（$year / $month / $dayOfMonth / $hour / $minute / $second）
        if operator in cls.DATE_OPERATORS:
            expr = cls._parse_operand(value, context)
            return context.dialect.date_part(expr, operator.lstrip('$'))

        return ""
    
    @classmethod
    def _parse_conditional_operator(cls, operator: str, value: Any, context: RenderContext) -> str:
        """
        解析条件操作符。
        
        Args:
            operator: 操作符
            value: 操作数值
            context: 渲染上下文
            
        Returns:
            SQL 条件表达式
        """
        if operator == '$cond':
            if isinstance(value, dict):
                # { if: <boolean>, then: <true>, else: <false> }
                if_expr = cls._parse_operand(value.get('if'), context)
                then_expr = cls._parse_operand(value.get('then'), context)
                else_expr = cls._parse_operand(value.get('else'), context)
                
                return f"CASE WHEN {if_expr} THEN {then_expr} ELSE {else_expr} END"
            
            elif isinstance(value, list) and len(value) == 3:
                # [ <if>, <then>, <else> ]
                if_expr = cls._parse_operand(value[0], context)
                then_expr = cls._parse_operand(value[1], context)
                else_expr = cls._parse_operand(value[2], context)
                
                return f"CASE WHEN {if_expr} THEN {then_expr} ELSE {else_expr} END"
        
        if operator == '$ifNull' and isinstance(value, list) and len(value) >= 1:
                expr = cls._parse_operand(value[0], context)
                replacement = cls._parse_operand(value[1], context) if len(value) > 1 else 'NULL'
                
                return f"COALESCE({expr}, {replacement})"
        
        if operator == '$switch':
            return cls._parse_switch_operator(value, context)
        
        return ""
    
    @classmethod
    def _parse_switch_operator(cls, value: Any, context: RenderContext) -> str:
        """
        解析 $switch 操作符。
        
        MongoDB 语法：
            { $switch: { branches: [ { case: <expr>, then: <expr> }, ... ],
                         default: <expr> } }
        
        Args:
            value: 操作数文档
            context: 渲染上下文
            
        Returns:
            SQL CASE WHEN 表达式
            
        Raises:
            ValueError: branches 缺失或为空时抛出
        """
        if not isinstance(value, dict):
            raise ValueError("$switch requires a document with 'branches'")
        
        branches = value.get('branches')
        if not isinstance(branches, list) or not branches:
            raise ValueError("$switch requires a non-empty 'branches' array")
        
        parts = ["CASE"]
        for branch in branches:
            if not isinstance(branch, dict) or 'case' not in branch or 'then' not in branch:
                raise ValueError("each $switch branch requires 'case' and 'then'")
            
            case_expr = cls._parse_operand(branch['case'], context)
            then_expr = cls._parse_operand(branch['then'], context)
            parts.append(f"WHEN {case_expr} THEN {then_expr}")
        
        # default 缺省时 SQL CASE 会返回 NULL，与 MongoDB 报错行为不同，
        # 这里保持宽松：不生成 ELSE 分支即可。
        if 'default' in value:
            parts.append(f"ELSE {cls._parse_operand(value['default'], context)}")
        
        parts.append("END")
        return " ".join(parts)
    
    @classmethod
    def _parse_comparison_operator(cls, operator: str, value: Any, context: RenderContext) -> str:
        """
        解析比较操作符。
        
        Args:
            operator: 操作符
            value: 操作数值（数组：[左操作数, 右操作数]）
            context: 渲染上下文
            
        Returns:
            SQL 比较表达式
        """
        if not isinstance(value, list) or len(value) != 2:
            raise ValueError(f"{operator} requires an array with exactly 2 operands")
        
        left_operand = cls._parse_operand(value[0], context)
        right_operand = cls._parse_operand(value[1], context)
        
        op_map = {
            '$eq': '=',
            '$ne': '!=',
            '$gt': '>',
            '$gte': '>=',
            '$lt': '<',
            '$lte': '<=',
        }
        
        sql_op = op_map.get(operator, '=')
        return f"({left_operand} {sql_op} {right_operand})"
    
    @classmethod
    def _parse_array_operator(cls, operator: str, value: Any, context: RenderContext) -> str:
        """
        解析数组操作符。
        
        Args:
            operator: 操作符
            value: 操作数值
            context: 渲染上下文
            
        Returns:
            SQL 数组表达式
        """
        if operator == '$size':
            expr = cls._parse_operand(value, context)
            # JSON 数组长度：当前仅 SQLite 实现，其余方言回退 SQLite 风格
            return cls.dialect_json(
                context, 'json_array_length', (expr,), f"JSON_ARRAY_LENGTH({expr})"
            )

        if operator == '$arrayElemAt' and isinstance(value, list) and len(value) == 2:
                array_expr = cls._parse_operand(value[0], context)
                index_expr = cls._parse_operand(value[1], context)
                # SQLite JSON 数组索引从 0 开始；path 由各方言 JSON 路径语法决定
                path = f"'$[' || {index_expr} || ']'"
                return cls.dialect_json(
                    context, 'json_extract', (array_expr, path),
                    f"JSON_EXTRACT({array_expr}, {path})"
                )

        if operator == '$isArray':
            expr = cls._parse_operand(value, context)
            valid = cls.dialect_json(context, 'json_valid', (expr,), f"JSON_VALID({expr})")
            jtype = cls.dialect_json(context, 'json_type', (expr,), f"JSON_TYPE({expr})")
            return f"({valid} AND {jtype} = 'array')"

        if operator == '$concatArrays':
            if not isinstance(value, list) or len(value) < 2:
                raise ValueError("$concatArrays requires an array of at least 2 arrays")

            # SQLite 无原生数组拼接，用 JSON_EACH 展开后 JSON_GROUP_ARRAY 重组；
            # 其余方言尚无对应实现，回退 SQLite 风格并提示
            unions = []
            for item in value:
                item_expr = cls._parse_operand(item, context)
                json_each = cls.dialect_json(
                    context, 'json_each', (item_expr,), f"JSON_EACH({item_expr})"
                )
                unions.append(f"SELECT value, key FROM {json_each}")
            union_sql = " UNION ALL ".join(unions)
            agg = cls.dialect_json(context, 'json_array_agg', ('value',), "JSON_GROUP_ARRAY(value)")
            return f"(SELECT {agg} FROM ({union_sql}))"
        
        if operator == '$slice':
            return cls._parse_slice_operator(value, context)
        
        return ""
    
    @classmethod
    def _parse_slice_operator(cls, value: Any, context: RenderContext) -> str:
        """
        解析 $slice 数组操作符。
        
        MongoDB 语法：
            { $slice: [ <array>, <n> ] }            取前 n 个（n<0 时取末尾 n 个）
            { $slice: [ <array>, <pos>, <n> ] }     从 pos 开始取 n 个
        
        SQLite 无原生数组切片，这里基于 JSON_EACH 展开 + JSON_GROUP_ARRAY 重组实现。
        
        Args:
            value: 操作数数组
            context: 渲染上下文
            
        Returns:
            SQL 标量子查询表达式
            
        Raises:
            ValueError: 参数个数非法时抛出
        """
        if not isinstance(value, list) or len(value) not in (2, 3):
            raise ValueError("$slice requires [array, n] or [array, position, n]")
        
        array_expr = cls._parse_operand(value[0], context)
        json_each = cls.dialect_json(
            context, 'json_each', (array_expr,), f"JSON_EACH({array_expr})"
        )
        agg = cls.dialect_json(context, 'json_array_agg', ('value',), "JSON_GROUP_ARRAY(value)")

        if len(value) == 2:
            n = value[1]
            if isinstance(n, (int, float)) and not isinstance(n, bool) and int(n) < 0:
                # 负数表示取末尾 n 个元素
                count = abs(int(n))
                return (
                    f"(SELECT {agg} FROM "
                    f"(SELECT value FROM {json_each} "
                    f"ORDER BY key DESC LIMIT {count}))"
                )

            limit_expr = cls._parse_operand(n, context)
            return (
                f"(SELECT {agg} FROM "
                f"(SELECT value FROM {json_each} "
                f"ORDER BY key LIMIT {limit_expr}))"
            )

        position_expr = cls._parse_operand(value[1], context)
        limit_expr = cls._parse_operand(value[2], context)
        return (
            f"(SELECT {agg} FROM "
            f"(SELECT value FROM {json_each} "
            f"ORDER BY key LIMIT {limit_expr} OFFSET {position_expr}))"
        )
    
    @classmethod
    def _parse_aggregation_function(cls, operator: str, value: Any, context: RenderContext) -> str:
        """
        解析聚合函数。
        
        Args:
            operator: 操作符
            value: 操作数值
            context: 渲染上下文
            
        Returns:
            SQL 聚合函数表达式
        """
        if operator == '$count':
            # $count 忽略参数，统计文档数
            return "COUNT(*)"
        
        if operator == '$sum' and (value == 1 or value is True):
            # SUM(1) = COUNT(*)（SUM(*) 是非法 SQL）
            return "COUNT(*)"
        
        if value == 1 or value is True:
            raise ValueError(
                f"{operator} requires a field reference or expression, not a constant 1"
            )
        
        func_name = {'$sum': 'SUM', '$avg': 'AVG', '$min': 'MIN', '$max': 'MAX'}[operator]
        expr = cls._parse_operand(value, context)
        return f"{func_name}({expr})"
    
    @classmethod
    def _parse_operand(cls, value: Any, context: RenderContext) -> str:
        """
        解析操作数。
        
        Args:
            value: 操作数值
            context: 渲染上下文
            
        Returns:
            SQL 表达式
        """
        if value is None:
            return 'NULL'
        
        if isinstance(value, str):
            if value.startswith('$'):
                # 字段引用
                field = value[1:]
                if '.' in field:
                    raise ValueError(f"Dotted field path is not supported: {field!r}")
                table_alias = context.from_alias or 't'
                return f'{table_alias}.{field}'
            return cls._value_to_sql(value, context.dialect)
        
        if isinstance(value, (int, float, bool)):
            return cls._value_to_sql(value, context.dialect)
        
        if isinstance(value, dict):
            # 嵌套表达式
            operators = list(value.keys())
            if len(operators) == 1 and isinstance(operators[0], str) and operators[0].startswith('$'):
                return cls._parse_expression_value(operators[0], value[operators[0]], context)
            # 多键 / 非 $ 键文档：作为 JSON 字面量操作数
            return cls._value_to_sql(value, context.dialect)
        
        return cls._value_to_sql(value, context.dialect)
    



