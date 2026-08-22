"""
Limit Stage Processor Module

处理 MongoDB $limit 和 $skip 阶段，对应 SQL 的 LIMIT 和 OFFSET 子句。
"""

from typing import Any

from ...core.stage_base import RenderContext, StageProcessor


class LimitStage(StageProcessor):
    """
    Limit 阶段处理器。
    
    将 MongoDB $limit 阶段转换为 SQL LIMIT 子句。
    
    示例:
        MongoDB: { $limit: 10 }
        SQL: LIMIT 10
    """
    
    def __init__(self):
        """初始化 Limit 阶段处理器。"""
        super().__init__('$limit')
    
    def process(self, stage_value: Any, context: RenderContext) -> None:
        """
        处理 $limit 阶段。
        
        Args:
            stage_value: 限制数量
            context: 渲染上下文
        """
        if isinstance(stage_value, bool) or not isinstance(stage_value, int):
            raise ValueError("$limit stage value must be an integer (MongoDB spec)")
        
        if stage_value < 0:
            raise ValueError("$limit value must be non-negative")
        
        # 多个 $limit 生效值为最小值（set_limit 内部取 min）
        context.set_limit(stage_value)
    
    def validate(self, stage_value: Any) -> bool:
        """
        验证 $limit 阶段值。
        
        Args:
            stage_value: 阶段值
            
        Returns:
            是否有效
        """
        return (
            isinstance(stage_value, int)
            and not isinstance(stage_value, bool)
            and stage_value >= 0
        )


class SkipStage(StageProcessor):
    """
    Skip 阶段处理器。
    
    将 MongoDB $skip 阶段转换为 SQL OFFSET 子句。
    
    示例:
        MongoDB: { $skip: 20 }
        SQL: OFFSET 20
    """
    
    def __init__(self):
        """初始化 Skip 阶段处理器。"""
        super().__init__('$skip')
    
    def process(self, stage_value: Any, context: RenderContext) -> None:
        """
        处理 $skip 阶段。
        
        Args:
            stage_value: 跳过数量
            context: 渲染上下文
        """
        if isinstance(stage_value, bool) or not isinstance(stage_value, int):
            raise ValueError("$skip stage value must be an integer (MongoDB spec)")
        
        if stage_value < 0:
            raise ValueError("$skip value must be non-negative")
        
        # 多个 $skip 累加（set_offset 内部累加）
        context.set_offset(stage_value)
    
    def validate(self, stage_value: Any) -> bool:
        """
        验证 $skip 阶段值。
        
        Args:
            stage_value: 阶段值
            
        Returns:
            是否有效
        """
        return (
            isinstance(stage_value, int)
            and not isinstance(stage_value, bool)
            and stage_value >= 0
        )
