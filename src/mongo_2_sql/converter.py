"""
Converter Module

MongoDB 聚合管道到 SQL 查询的主要转换入口。
"""

from typing import Any

from .core.pipeline_runtime import PipelineRuntime
from .core.stage_loader import StageLoader
from .renderer import get_renderer


def convert_mongo_pipeline_to_sql(
    pipeline: list[dict[str, Any]],
    collection_name: str,
    dialect: str = 'sqlite',
    validate: bool = True,
    stage_loader: StageLoader | None = None
) -> tuple[str, dict[str, Any]]:
    """
    将 MongoDB 聚合管道转换为 SQL 查询。
    
    Args:
        pipeline: MongoDB 聚合管道（阶段列表）
        collection_name: MongoDB 集合名称（对应 SQL 表名）
        dialect: SQL 方言（默认 'sqlite'）
        validate: 是否验证管道格式
        
    Returns:
        (sql_query, metadata) 元组
        
    Raises:
        ValueError: 如果管道格式无效
        RuntimeError: 如果转换过程中发生错误
        
    示例:
        >>> pipeline = [
        ...     { "$match": { "status": "active" } },
        ...     { "$group": { "_id": "$category", "count": { "$sum": 1 } } },
        ...     { "$sort": { "count": -1 } },
        ...     { "$limit": 10 }
        ... ]
        >>> sql, metadata = convert_mongo_pipeline_to_sql(pipeline, "products")
        >>> print(sql)
        SELECT 
            t.category AS _id, 
            COUNT(*) AS count
        FROM products AS t
        WHERE 1=1
         AND (t.status = 'active')
        GROUP BY t.category
        ORDER BY count DESC
        LIMIT 10
    """
    # 验证管道
    if validate:
        _validate_pipeline(pipeline)
    
    # 创建管道运行时（依据方言创建对应 dialect 对象）
    runtime = PipelineRuntime(collection_name, stage_loader=stage_loader, dialect=dialect)
    
    # 执行管道
    context = runtime.execute(pipeline)
    
    # 检查错误
    if runtime.has_errors():
        errors = runtime.get_errors()
        raise RuntimeError(f"Pipeline conversion failed: {'; '.join(errors)}")
    
    # 生成 SQL（依据方言选择渲染器）
    renderer = get_renderer(dialect)
    sql = renderer.render(context)
    
    # 构建元数据
    metadata = {
        'dialect': dialect,
        'collection': collection_name,
        'stages_processed': runtime.processed_stages,
        'has_aggregation': context.has_aggregation,
        'warnings': runtime.get_warnings(),
        'select_columns': context.select_columns,
        'where_conditions': context.where_conditions,
        'group_by_columns': context.group_by_columns,
        'order_by_columns': context.order_by_columns,
        'limit': context.limit_value,
        'offset': context.offset_value,
    }
    
    return sql, metadata


def _validate_pipeline(pipeline: list[dict[str, Any]]) -> None:
    """
    验证聚合管道格式。
    
    Args:
        pipeline: 聚合管道
        
    Raises:
        ValueError: 如果管道格式无效
    """
    if not isinstance(pipeline, list):
        raise ValueError("Pipeline must be a list")
    
    for index, stage in enumerate(pipeline):
        if not isinstance(stage, dict):
            raise ValueError(f"Stage {index}: Expected dict, got {type(stage).__name__}")
        
        if len(stage) != 1:
            raise ValueError(f"Stage {index}: Expected exactly one stage operator, got {len(stage)}")
        
        stage_name = next(iter(stage))
        
        if not stage_name.startswith('$'):
            raise ValueError(f"Stage {index}: Stage name must start with '$', got '{stage_name}'")


class MongoToSQLConverter:
    """
    MongoDB 到 SQL 转换器类。
    
    提供面向对象的转换接口，支持更多配置选项。
    """
    
    def __init__(
        self,
        dialect: str = 'sqlite',
        stage_loader: StageLoader | None = None
    ):
        """
        初始化转换器。
        
        Args:
            dialect: SQL 方言
            stage_loader: 自定义阶段加载器
        """
        self.dialect = dialect
        self.stage_loader = stage_loader or StageLoader()
        self.renderer = get_renderer(dialect)
    
    def convert(
        self,
        pipeline: list[dict[str, Any]],
        collection_name: str,
        validate: bool = True
    ) -> tuple[str, dict[str, Any]]:
        """
        转换聚合管道为 SQL。
        
        Args:
            pipeline: MongoDB 聚合管道
            collection_name: 集合名称
            validate: 是否验证管道
            
        Returns:
            (sql_query, metadata) 元组
        """
        return convert_mongo_pipeline_to_sql(
            pipeline=pipeline,
            collection_name=collection_name,
            dialect=self.dialect,
            validate=validate,
            stage_loader=self.stage_loader,
        )
    
    def convert_single_stage(
        self,
        stage: dict[str, Any],
        collection_name: str
    ) -> str:
        """
        转换单个阶段为 SQL 片段。
        
        Args:
            stage: MongoDB 阶段
            collection_name: 集合名称
            
        Returns:
            SQL 片段
        """
        if not isinstance(stage, dict) or len(stage) != 1:
            raise ValueError("convert_single_stage expects a single stage document")
        
        runtime = PipelineRuntime(collection_name, self.stage_loader, dialect=self.dialect)
        context = runtime.execute([stage])
        
        # 单阶段转换同样不能吞掉阶段错误
        if runtime.has_errors():
            raise RuntimeError(f"Stage conversion failed: {'; '.join(runtime.get_errors())}")
        
        return self.renderer.render(context)
    
    def get_supported_stages(self) -> list[str]:
        """
        获取支持的阶段列表。
        
        Returns:
            支持的阶段名称列表
        """
        return self.stage_loader.list_available_stages()
    
    def is_stage_supported(self, stage_name: str) -> bool:
        """
        检查阶段是否受支持。
        
        Args:
            stage_name: 阶段名称
            
        Returns:
            是否受支持
        """
        return self.stage_loader.is_stage_supported(stage_name)


# 便捷函数

def mongo_match_to_sql(
    match_spec: dict[str, Any],
    table_name: str = 't',
    dialect: str = 'sqlite'
) -> str:
    """
    将 MongoDB $match 规范转换为 SQL WHERE 子句。
    
    Args:
        match_spec: $match 规范
        table_name: 表别名
        dialect: SQL 方言（影响字符串转义 / LIKE ESCAPE / 保留字引用）
        
    Returns:
        SQL WHERE 子句（不包含 WHERE 关键字）
    """
    from .core.stage_base import RenderContext
    from .dialects import get_dialect
    from .stages.match.expr import MatchExpressionParser
    
    context = RenderContext(from_alias=table_name, dialect=get_dialect(dialect))
    condition = MatchExpressionParser.parse(match_spec, context)
    
    return condition


def mongo_project_to_sql(
    project_spec: dict[str, Any],
    table_name: str = 't',
    dialect: str = 'sqlite'
) -> list[str]:
    """
    将 MongoDB $project 规范转换为 SQL SELECT 列。
    
    Args:
        project_spec: $project 规范
        table_name: 表别名
        dialect: SQL 方言
        
    Returns:
        SQL SELECT 列列表
    """
    from .core.stage_base import RenderContext
    from .dialects import get_dialect
    from .stages.project.expr import ProjectExpressionParser
    
    context = RenderContext(from_alias=table_name, dialect=get_dialect(dialect))
    columns = ProjectExpressionParser.parse(project_spec, context)
    
    return columns


def mongo_group_to_sql(
    group_spec: dict[str, Any],
    table_name: str = 't',
    dialect: str = 'sqlite'
) -> tuple[list[str], list[str]]:
    """
    将 MongoDB $group 规范转换为 SQL GROUP BY 和 SELECT。
    
    Args:
        group_spec: $group 规范
        table_name: 表别名
        dialect: SQL 方言
        
    Returns:
        (group_by_columns, select_columns) 元组
    """
    from .core.stage_base import RenderContext
    from .dialects import get_dialect
    from .stages.group.expr import GroupExpressionParser
    
    context = RenderContext(from_alias=table_name, dialect=get_dialect(dialect))
    group_by, select, _ = GroupExpressionParser.parse(group_spec, context)
    
    return group_by, select
