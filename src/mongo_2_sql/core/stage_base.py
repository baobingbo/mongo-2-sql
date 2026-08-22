"""
Stage Base Module

定义阶段处理器的抽象基类。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..dialects.base import SQLDialect
from ..dialects.sqlite import SQLiteDialect
from .cte_manager import CTEManager
from .query_block import QueryBlock


@dataclass
class RenderContext:
    """
    SQL 渲染上下文。
    
    存储查询构建过程中的各种状态，包括 CTE、SELECT、FROM、
    WHERE、GROUP BY、HAVING、ORDER BY、LIMIT 等子句。
    """
    
    # 表信息
    collection_name: str = ""
    table_alias: str = "t"
    
    # CTE 管理器
    cte_manager: CTEManager = field(default_factory=CTEManager)

    # SELECT 子句
    select_columns: list[str] = field(default_factory=list)
    select_distinct: bool = False
    
    # FROM 子句
    from_table: str = ""
    from_alias: str = ""
    joins: list[dict[str, Any]] = field(default_factory=list)
    
    # WHERE 子句
    where_conditions: list[str] = field(default_factory=list)
    
    # GROUP BY 子句
    group_by_columns: list[str] = field(default_factory=list)
    
    # HAVING 子句
    having_conditions: list[str] = field(default_factory=list)
    
    # ORDER BY 子句
    order_by_columns: list[tuple[str, str]] = field(default_factory=list)  # (column, direction)
    
    # LIMIT 子句
    limit_value: int | None = None
    offset_value: int | None = None
    
    # 展开信息（用于 unwind）
    unwind_info: list[dict[str, Any]] = field(default_factory=list)
    
    # 聚合标志
    has_aggregation: bool = False

    # 方言：控制 SQL 函数差异（concat / trim / substr / date / type_check 等）
    dialect: SQLDialect = field(default_factory=SQLiteDialect)

    # 方言相关警告（如某操作符在当前方言下尚未支持，回退 SQLite 语法时记录）
    warnings: list[str] = field(default_factory=list)
    
    def generate_cte_name(self) -> str:
        """
        生成唯一的 CTE 名称。
        
        Returns:
            CTE 名称
        """
        return self.cte_manager.generate_name()
    
    def add_select_column(self, column: str, alias: str | None = None) -> None:
        """
        添加 SELECT 列。
        
        Args:
            column: 列表达式
            alias: 列别名
        """
        if alias:
            self.select_columns.append(f"{column} AS {alias}")
        else:
            self.select_columns.append(column)
    
    def add_join(self, join_type: str, table: str, alias: str, condition: str) -> None:
        """
        添加 JOIN 子句。

        Args:
            join_type: JOIN 类型（LEFT, INNER, etc.）
            table: 表名
            alias: 表别名
            condition: JOIN 条件
        """
        self.joins.append({
            'type': join_type,
            'table': table,
            'alias': alias,
            'condition': condition
        })

    def add_where_condition(self, condition: str) -> None:
        """
        添加 WHERE 条件。
        
        Args:
            condition: 条件表达式
        """
        self.where_conditions.append(condition)
    
    def add_group_by_column(self, column: str) -> None:
        """
        添加 GROUP BY 列。
        
        Args:
            column: 列名
        """
        if column not in self.group_by_columns:
            self.group_by_columns.append(column)
    
    def add_having_condition(self, condition: str) -> None:
        """
        添加 HAVING 条件。
        
        Args:
            condition: 条件表达式
        """
        self.having_conditions.append(condition)
    
    def add_order_by_column(self, column: str, direction: str = 'ASC') -> None:
        """
        添加 ORDER BY 列。
        
        Args:
            column: 列名
            direction: 排序方向（ASC 或 DESC）
        """
        direction = direction.upper()
        if direction not in ('ASC', 'DESC'):
            direction = 'ASC'
        self.order_by_columns.append((column, direction))
    
    def set_limit(self, limit: int) -> None:
        """
        设置 LIMIT 值。多个 $limit 生效值为最小值（与 MongoDB 语义一致）。
        
        Args:
            limit: 限制数量
        """
        if self.limit_value is None:
            self.limit_value = limit
        else:
            self.limit_value = min(self.limit_value, limit)
    
    def set_offset(self, offset: int) -> None:
        """
        设置 OFFSET 值。多个 $skip 累加（与 MongoDB 语义一致）。
        
        Args:
            offset: 偏移量
        """
        self.offset_value = (self.offset_value or 0) + offset

    def add_warning(self, message: str) -> None:
        """
        记录一条转换警告（如当前方言暂不支持某操作符）。

        Args:
            message: 警告内容
        """
        self.warnings.append(message)
    
    def quote_identifier(self, identifier: str) -> str:
        """
        按当前方言引用标识符（安全标识符保持裸写，保留字/特殊字符加引号）。
        
        Args:
            identifier: 标识符（可带表前缀，如 t.name）
            
        Returns:
            引用的标识符
        """
        return self.dialect.quote_ident_smart(identifier)
    
    def quote_field(self, field: str) -> str:
        """
        引用当前 FROM 别名下的字段（如 name -> t.name，必要时加引号）。
        
        Args:
            field: 字段名（不含别名）
            
        Returns:
            带别名且安全引用的字段表达式
        """
        alias = self.from_alias or 't'
        return self.dialect.quote_ident_smart(f'{alias}.{field}')
    
    def to_sql(self) -> str:
        """
        将上下文转换为完整的 SQL 查询。
        
        查询体（SELECT/FROM/JOIN/WHERE/GROUP BY/...）统一由 QueryBlock 拼装，
        CTE 前缀由 cte_manager 提供。
        
        Returns:
            SQL 查询字符串
        """
        parts: list[str] = []
        
        # CTE - 使用新的 CTE 管理器
        with_clause = self.cte_manager.build_with_clause()
        if with_clause:
            parts.append(with_clause)
        
        # 查询体统一由 QueryBlock 拼装
        query = QueryBlock.from_context(self).render()
        if query:
            parts.append(query)
        
        return "\n".join(parts)


class StageProcessor(ABC):
    """
    阶段处理器的抽象基类。
    
    所有 MongoDB 聚合阶段处理器都应继承此类。
    """
    
    def __init__(self, stage_name: str):
        """
        初始化阶段处理器。
        
        Args:
            stage_name: 阶段名称（如 '$match', '$project' 等）
        """
        self.stage_name = stage_name
    
    @abstractmethod
    def process(self, stage_value: Any, context: RenderContext) -> None:
        """
        处理聚合阶段。
        
        Args:
            stage_value: 阶段的值
            context: 渲染上下文
        """
    
    @abstractmethod
    def validate(self, stage_value: Any) -> bool:
        """
        验证阶段值是否有效。
        
        Args:
            stage_value: 阶段的值
            
        Returns:
            是否有效
        """
    
    def get_stage_name(self) -> str:
        """
        获取阶段名称。
        
        Returns:
            阶段名称
        """
        return self.stage_name
    
    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(stage='{self.stage_name}')"
