"""
Add Fields Expression Parser Module

解析 MongoDB $addFields 阶段的表达式。
"""

from typing import Any

from ...core.expr_parser_base import BaseExpressionParser
from ...core.stage_base import RenderContext


class AddFieldsExpressionParser(BaseExpressionParser):
    """
    Add Fields 表达式解析器。
    
    将 MongoDB $addFields 表达式解析为 SQL 计算字段。
    专门用于处理 $addFields 阶段，不使用 $project 的包含/排除逻辑。
    """
    
    @classmethod
    def parse(cls, add_fields_spec: dict[str, Any], context: RenderContext) -> list[str]:
        """
        解析 $addFields 规范并生成 SQL SELECT 列。
        
        Args:
            add_fields_spec: MongoDB $addFields 规范
            context: 渲染上下文
            
        Returns:
            SQL SELECT 列列表
        """
        columns = []
        
        for field_name, field_value in add_fields_spec.items():
            if field_name == '_id':
                raise ValueError("$addFields cannot modify the _id field")
            if isinstance(field_value, dict):
                # 表达式：{"field": {"$add": ["$price", "$tax"]}}
                column = cls._parse_expression_projection(field_name, field_value, context)
                if column:
                    columns.append(column)
            elif isinstance(field_value, str) and field_value.startswith('$'):
                # 字段引用：{"new_field": "$old_field"}
                column = cls._parse_field_rename(field_name, field_value, context)
                if column:
                    columns.append(column)
            else:
                # 字面量值：{"field": 1} 或 {"field": "value"}
                column = cls._parse_literal_value(field_name, field_value, context)
                if column:
                    columns.append(column)
        
        return columns
    
    @classmethod
    def _parse_expression_projection(cls, alias: str, expr: dict[str, Any], context: RenderContext) -> str | None:
        """
        解析表达式投影。
        
        Args:
            alias: 输出字段别名
            expr: 表达式字典
            context: 渲染上下文
            
        Returns:
            SQL 列表达式，或 None
        """
        if not expr:
            raise ValueError(f"Empty expression for field '{alias}'")
        
        # 获取操作符
        operators = list(expr.keys())
        if len(operators) == 1 and isinstance(operators[0], str) and operators[0].startswith('$'):
            # 表达式：{"field": {"$add": ["$price", "$tax"]}}
            op = operators[0]
            sql_expr = cls._parse_expression_value(op, expr[op], context)
        else:
            # 多键 / 非 $ 键文档：作为 JSON 文档字面量
            sql_expr = cls._value_to_sql(expr, context.dialect)
        
        safe_alias = context.dialect.quote_ident_smart(alias)
        return f"{sql_expr} AS {safe_alias}"
    
    @classmethod
    def _parse_field_rename(cls, alias: str, field_ref: str, context: RenderContext) -> str | None:
        """
        解析字段重命名投影。
        
        Args:
            alias: 新字段名
            field_ref: 字段引用（如 "$old_name"）
            context: 渲染上下文
            
        Returns:
            SQL 列表达式，或 None
        """
        if not field_ref.startswith('$'):
            raise ValueError(f"Field reference value must start with $, got: {field_ref!r}")
        
        # 提取字段名
        field_name = field_ref[1:]  # 移除开头的 $
        safe_alias = context.dialect.quote_ident_smart(alias)
        
        # 添加表前缀
        return f"{context.quote_field(field_name)} AS {safe_alias}"
    
    @classmethod
    def _parse_literal_value(cls, alias: str, value: Any, context: RenderContext) -> str | None:
        """
        解析字面量值投影。
        
        Args:
            alias: 输出字段别名
            value: 字面量值
            context: 渲染上下文
            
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
        # 所有表达式操作符统一复用 ProjectExpressionParser 的实现：
        # 未知操作符会抛出 ValueError（不再静默丢弃字段），
        # 算术/比较/字符串/日期/条件/数组/聚合算子全部走同一入口。
        from ...stages.project.expr import ProjectExpressionParser
        return ProjectExpressionParser._parse_expression_value(operator, value, context)
    
