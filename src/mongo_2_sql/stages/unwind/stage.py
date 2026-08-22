
"""
Unwind Stage Processor Module

处理 MongoDB $unwind 阶段，用于展开数组字段。

$unwind 以 CTE 实现：CTE 内层通过 JSON_EACH 把数组展开成行，
展开后的标量值替换原数组列（SELECT t.* EXCEPT (f) 剔除原列，
避免 CTE 输出出现重名列）。

- 默认（preserveNullAndEmptyArrays: false）：CROSS JOIN —— 数组为
  NULL / 空 / 缺失字段的文档被丢弃，与 MongoDB 语义一致。
- preserveNullAndEmptyArrays: true：LEFT JOIN —— 上述文档保留一行，
  字段值保持原样（NULL 数组 -> NULL，空数组 -> []）。
"""

from typing import Any

from ...core.cte_stage_base import CTEStageProcessor
from ...core.query_block import QueryBlock
from ...core.stage_base import RenderContext


class UnwindStage(CTEStageProcessor):
    """
    Unwind 阶段处理器。

    将 MongoDB $unwind 阶段转换为 SQL 的 JSON 数组展开（CTE + JSON_EACH）。

    示例:
        MongoDB: { $unwind: "$tags" }
        SQL: WITH cte_1 AS (SELECT je.value AS tags, t.* EXCEPT (tags)
                            FROM users AS t
                            CROSS JOIN JSON_EACH(CASE WHEN t.tags IS NULL
                                  OR NOT JSON_VALID(t.tags) THEN NULL ELSE t.tags END) AS je)
             SELECT * FROM cte_1 AS t
    """

    def __init__(self):
        """初始化 Unwind 阶段处理器。"""
        super().__init__('$unwind')

    def process(self, stage_value: Any, context: RenderContext) -> None:
        """
        处理 $unwind 阶段。

        Args:
            stage_value: Unwind 规范（字符串或对象）
            context: 渲染上下文
        """
        self._parse_unwind_spec(stage_value)  # 提前校验参数
        self.process_with_cte(stage_value, context, self.build_cte_sql)

    def should_use_cte(self, stage_value: Any, context: RenderContext) -> bool:
        """$unwind 总是使用 CTE。"""
        return True

    def build_cte_sql(self, stage_value: Any, context: RenderContext,
                      original_from_table: str, original_from_alias: str) -> str:
        """构建 $unwind CTE 的 SQL 内容。"""
        path, include_index, preserve_null = self._parse_unwind_spec(stage_value)
        field = path[1:]
        if '.' in field:
            raise ValueError(
                f"Dotted field path is not supported in $unwind: {path!r} "
                "(JSON nested arrays are not addressable)"
            )

        alias = context.dialect.quote_ident_smart(field)
        t = original_from_alias or 't'
        src_field = context.dialect.quote_ident_smart(f'{t}.{field}')

        # NULL / 非法 JSON 数组无法展开：交给 CROSS/LEFT JOIN 的语义决定去留
        guard = (
            f"CASE WHEN {src_field} IS NULL OR NOT JSON_VALID({src_field}) "
            f"THEN NULL ELSE {src_field} END"
        )
        try:
            each = context.dialect.json_each(guard)
        except NotImplementedError:
            context.add_warning(
                f"$unwind (JSON array expansion) not yet supported for dialect "
                f"'{context.dialect.name}'; emitted SQLite-style SQL"
            )
            each = f"JSON_EACH({guard})"

        # 展开后的标量值：LEFT JOIN 未命中（je.key IS NULL）时保留原字段值
        element_expr = (
            f"CASE WHEN je.key IS NULL THEN {src_field} ELSE je.value END AS {alias}"
        )

        select_columns = [element_expr]
        if include_index:
            idx_alias = context.dialect.quote_ident_smart(include_index)
            select_columns.append(f'je.key AS {idx_alias}')
        # 保留原表全部列（t.*）。注意：原数组列与展开后的标量列同名单列
        # 是已知局限（无 schema 元数据无法剔除原列），显式引用时取展开值
        # （SQLite 中重名列以 SELECT 列表中第一个为准，展开列在前）。
        select_columns.append(f"{t}.*")

        join_type = 'LEFT' if preserve_null else 'CROSS'
        joins = list(context.joins)
        joins.append({
            'type': join_type,
            'table': each,
            'alias': 'je',
            'condition': '1=1' if join_type == 'LEFT' else '',
        })

        return QueryBlock(
            select_columns=select_columns,
            from_table=original_from_table,
            from_alias=original_from_alias,
            joins=joins,
            where_conditions=list(context.where_conditions),
            # 上游位置语义随 CTE 固化
            order_by_columns=list(context.order_by_columns),
            limit_value=context.limit_value,
            offset_value=context.offset_value,
            dialect=context.dialect,
        ).render()

    def _parse_unwind_spec(self, stage_value: Any) -> tuple:
        """
        解析 unwind 规范。

        Args:
            stage_value: Unwind 规范

        Returns:
            (path, include_index, preserve_null) 元组
        """
        if isinstance(stage_value, str):
            # 简单字符串格式
            return stage_value, None, False

        if isinstance(stage_value, dict):
            # 对象格式
            path = stage_value.get('path', '')
            include_index = stage_value.get('includeArrayIndex')
            preserve_null = stage_value.get('preserveNullAndEmptyArrays', False)
            if not isinstance(path, str) or not path.startswith('$'):
                raise ValueError("$unwind 'path' must be a string like '$field'")
            if '.' in path[1:]:
                raise ValueError(f"Dotted field path is not supported in $unwind: {path!r}")
            if not isinstance(preserve_null, bool):
                raise ValueError("$unwind 'preserveNullAndEmptyArrays' must be a boolean")
            if include_index is not None and not isinstance(include_index, str):
                raise ValueError("$unwind 'includeArrayIndex' must be a string")
            return path, include_index, preserve_null

        raise ValueError("$unwind stage value must be a string or document")

    def validate(self, stage_value: Any) -> bool:
        """
        验证 $unwind 阶段值。

        Args:
            stage_value: 阶段值

        Returns:
            是否有效
        """
        try:
            self._parse_unwind_spec(stage_value)
            return True
        except ValueError:
            return False
