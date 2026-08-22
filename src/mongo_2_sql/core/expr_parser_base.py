"""
Base Expression Parser Module

提供所有stage表达式的通用解析功能。
各stage的expr模块可以继承这个基类来减少代码重复。
"""

import json
import math
from typing import Any

from ..dialects.base import SQLDialect
from ..dialects.sqlite import SQLiteDialect
from .stage_base import RenderContext


class BaseExpressionParser:
    """
    基础表达式解析器。
    
    提供所有stage表达式解析的通用功能：
    - 通用操作符集合
    - 字段引用解析
    - 值转换
    - 基础操作符处理
    """

    # ==================== 通用操作符集合 ====================
    
    # 比较操作符 - 所有stage都可能使用
    COMPARISON_OPERATORS: frozenset[str] = frozenset({
        '$eq', '$ne', '$gt', '$gte', '$lt', '$lte', '$in', '$nin'
    })
    
    # 逻辑操作符
    LOGICAL_OPERATORS: frozenset[str] = frozenset({
        '$and', '$or', '$nor', '$not'
    })
    
    # 算术操作符
    ARITHMETIC_OPERATORS: frozenset[str] = frozenset({
        '$add', '$subtract', '$multiply', '$divide', '$mod'
    })
    
    # 字符串操作符
    STRING_OPERATORS: frozenset[str] = frozenset({
        '$concat', '$substr', '$substrBytes', '$substrCP',
        '$toLower', '$toUpper', '$trim', '$ltrim', '$rtrim',
        '$strLenCP', '$strLenBytes', '$toString'
    })
    
    # 日期操作符
    DATE_OPERATORS: frozenset[str] = frozenset({
        '$year', '$month', '$dayOfMonth', '$hour', '$minute', '$second', '$dateToString'
    })
    
    # 条件操作符
    CONDITIONAL_OPERATORS: frozenset[str] = frozenset({
        '$cond', '$ifNull', '$switch'
    })
    
    # 数组操作符
    ARRAY_OPERATORS: frozenset[str] = frozenset({
        '$size', '$slice', '$arrayElemAt', '$isArray', '$concatArrays'
    })
    
    # 累加器操作符（主要用于group）
    ACCUMULATORS: frozenset[str] = frozenset({
        '$sum', '$avg', '$min', '$max', '$count',
        '$first', '$last', '$push', '$addToSet',
        '$stdDevPop', '$stdDevSamp'
    })
    
    # 字面量操作符
    LITERAL_OPERATOR: str = '$literal'

    @classmethod
    def is_known_operator(cls, operator: str) -> bool:
        """
        判断给定 key 是否为已知的 MongoDB 表达式操作符。

        用于区分「操作符表达式」与「字段引用」两种语义。例如
        ``{"low": {"$toLower": "$name"}}`` 中 ``$toLower`` 是操作符，
        而 ``{"alias": "$field"}`` 中的值才是字段引用。

        Args:
            operator: 待判定的 key（通常以 $ 开头）

        Returns:
            True 表示是已知操作符，False 表示应按字段引用处理
        """
        if not isinstance(operator, str):
            return False

        return (
            operator == cls.LITERAL_OPERATOR
            or operator in cls.COMPARISON_OPERATORS
            or operator in cls.LOGICAL_OPERATORS
            or operator in cls.ARITHMETIC_OPERATORS
            or operator in cls.STRING_OPERATORS
            or operator in cls.DATE_OPERATORS
            or operator in cls.CONDITIONAL_OPERATORS
            or operator in cls.ARRAY_OPERATORS
            or operator in cls.ACCUMULATORS
        )

    @staticmethod
    def dialect_json(context: RenderContext, method: str, args: tuple, fallback: str) -> str:
        """
        调用方言的 JSON/数组相关方法，若当前方言不支持则回退 SQLite 语法并产生警告。

        用于在解析阶段优雅处理「当前方言尚未实现 JSON/数组算子」的情况：
        不中断转换，但明确告知用户输出仍是 SQLite 风格（需后续补齐）。

        Args:
            context: 渲染上下文（持有 dialect 与 warnings）
            method: 方言方法名（如 ``'json_each'`` / ``'json_array_length'``）
            args: 传入方言方法的参数元组
            fallback: 方言不支持时使用的 SQLite 风格 SQL 片段

        Returns:
            方言方法返回值，或 fallback
        """
        try:
            return getattr(context.dialect, method)(*args)
        except NotImplementedError:
            context.add_warning(
                f"JSON/array operator not yet supported for dialect "
                f"'{context.dialect.name}'; emitted SQLite-style SQL"
            )
            return fallback

    # ==================== 通用方法 ====================

    @classmethod
    def _value_to_sql(cls, value: Any, dialect: SQLDialect | None = None) -> str:
        """
        将值转换为 SQL 字面量（按方言转义，杜绝引号注入）。

        Args:
            value: 值
            dialect: 目标方言（缺省 SQLite）；字符串/JSON 字面量的转义规则随方言变化

        Returns:
            SQL 表示

        Raises:
            ValueError: inf/nan 或无法安全转为 SQL 字面量的类型
        """
        if value is None:
            return 'NULL'
        if isinstance(value, bool):
            return 'TRUE' if value else 'FALSE'
        if isinstance(value, (int, float)):
            if isinstance(value, float) and (math.isinf(value) or math.isnan(value)):
                raise ValueError(f"Cannot convert {value!r} to a SQL literal")
            return str(value)
        d = dialect or SQLiteDialect()
        if isinstance(value, str):
            return d.quote_string(value)
        if isinstance(value, (dict, list)):
            # 字典/列表作为 JSON 文档存储；JSON 文本整体再过一遍方言字符串转义
            return d.quote_string(json.dumps(value, ensure_ascii=False))
        raise ValueError(f"Unsupported literal type for SQL conversion: {type(value).__name__}")

