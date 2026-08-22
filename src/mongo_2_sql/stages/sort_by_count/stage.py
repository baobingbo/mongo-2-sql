"""
Sort By Count Stage Processor Module

处理 MongoDB $sortByCount 阶段。

$sortByCount 是以下两个阶段的语法糖：
    { $group: { _id: <expression>, count: { $sum: 1 } } }
    { $sort:  { count: -1 } }
"""

from typing import Any

from ...core.stage_base import RenderContext, StageProcessor


class SortByCountStage(StageProcessor):
    """
    Sort By Count 阶段处理器。

    将 MongoDB $sortByCount 阶段展开为 $group + $sort，复用既有处理器，
    避免重复实现分组与排序逻辑。

    示例:
        MongoDB: { $sortByCount: "$category" }
        SQL: WITH cte_1 AS (
                 SELECT t.category AS _id, COUNT(*) AS count
                 FROM products AS t GROUP BY t.category
             )
             SELECT * FROM cte_1 AS t ORDER BY count DESC
    """

    def __init__(self):
        """初始化 Sort By Count 阶段处理器。"""
        super().__init__('$sortByCount')

    def process(self, stage_value: Any, context: RenderContext) -> None:
        """
        处理 $sortByCount 阶段。

        Args:
            stage_value: 分组表达式（字段引用字符串或表达式文档）
            context: 渲染上下文

        Raises:
            ValueError: 阶段值非法时抛出
        """
        if not self.validate(stage_value):
            raise ValueError(
                "$sortByCount stage value must be a field path string (e.g. \"$field\") "
                "or an expression document"
            )

        # 延迟导入，避免包初始化阶段的循环依赖
        from ..group.stage import GroupStage
        from ..sort.stage import SortStage

        # 展开为等价的 $group + $sort，保证与手写管道产生完全一致的 SQL
        GroupStage().process({'_id': stage_value, 'count': {'$sum': 1}}, context)
        SortStage().process({'count': -1}, context)

    def validate(self, stage_value: Any) -> bool:
        """
        验证 $sortByCount 阶段值。

        Args:
            stage_value: 阶段值

        Returns:
            是否有效
        """
        if isinstance(stage_value, str):
            return stage_value.startswith('$') and len(stage_value) > 1

        # 表达式文档形式，例如 { $sortByCount: { $toLower: "$tag" } }
        return (
            isinstance(stage_value, dict)
            and len(stage_value) == 1
            and all(isinstance(k, str) and k.startswith('$') for k in stage_value)
        )
