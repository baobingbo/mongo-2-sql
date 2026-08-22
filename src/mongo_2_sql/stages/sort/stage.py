"""
Sort Stage Processor Module

处理 MongoDB $sort 阶段，对应 SQL 的 ORDER BY 子句。
"""

from typing import Any

from ...core.stage_base import RenderContext, StageProcessor


class SortStage(StageProcessor):
    """
    Sort 阶段处理器。
    
    将 MongoDB $sort 阶段转换为 SQL ORDER BY 子句。
    
    示例:
        MongoDB: { $sort: { age: -1, name: 1 } }
        SQL: ORDER BY t.age" DESC, t.name ASC
        
        MongoDB: { $sort: { createdAt: { $meta: "textScore" } } }
        SQL: ORDER BY t.createdAt DESC  (简化处理)
    """
    
    def __init__(self):
        """初始化 Sort 阶段处理器。"""
        super().__init__('$sort')
    
    def process(self, stage_value: Any, context: RenderContext) -> None:
        """
        处理 $sort 阶段。
        
        Args:
            stage_value: 排序规范字典
            context: 渲染上下文
        """
        if not isinstance(stage_value, dict):
            raise ValueError("$sort stage value must be a document")
        
        for field, sort_spec in stage_value.items():
            if not isinstance(field, str) or not field:
                raise ValueError("$sort field names must be non-empty strings")
            if '.' in field:
                raise ValueError(f"Dotted field path is not supported in $sort: {field!r}")
            direction = self._parse_sort_direction(sort_spec)
            
            # 引用字段名（保留字/特殊字符自动加引号）
            quoted_field = context.quote_field(field)
            
            # 添加到 ORDER BY
            context.add_order_by_column(quoted_field, direction)
    
    def _parse_sort_direction(self, sort_spec: Any) -> str:
        """
        解析排序方向。
        
        Args:
            sort_spec: 排序规范（可以是数字、布尔值或对象）
            
        Returns:
            排序方向字符串（'ASC' 或 'DESC'）
        """
        # 注意：Python 中 bool 是 int 的子类，必须先判断
        if isinstance(sort_spec, bool):
            raise ValueError("$sort value must be 1, -1, 'asc' or 'desc'")
        
        if isinstance(sort_spec, str):
            # 宽容接受 'asc'/'desc' 字符串
            s = sort_spec.lower()
            if s in ('asc', 'ascending'):
                return 'ASC'
            if s in ('desc', 'descending'):
                return 'DESC'
            raise ValueError(f"Unsupported $sort string value: {sort_spec!r}")
        
        if isinstance(sort_spec, (int, float)):
            if sort_spec == 0:
                raise ValueError("$sort value cannot be 0")
            return 'ASC' if sort_spec > 0 else 'DESC'
        
        if isinstance(sort_spec, dict) and '$meta' in sort_spec:
            raise ValueError("$meta sort is not supported (no SQL equivalent for textScore)")
        
        raise ValueError(f"Unsupported $sort value: {sort_spec!r}")
    
    def validate(self, stage_value: Any) -> bool:
        """
        验证 $sort 阶段值。
        
        Args:
            stage_value: 阶段值
            
        Returns:
            是否有效
        """
        if not isinstance(stage_value, dict):
            return False
        
        if not stage_value:
            return False
        
        # 验证每个排序字段
        for field, sort_spec in stage_value.items():
            if not isinstance(field, str):
                return False
            
            # 排序规范可以是：
            # - 1 / -1（升序/降序）
            # - 'asc' / 'desc'
            if isinstance(sort_spec, bool):
                return False
            if isinstance(sort_spec, (int, float)):
                continue
            if isinstance(sort_spec, str) and sort_spec.lower() in ('asc', 'desc'):
                continue
            return False
        
        return True
