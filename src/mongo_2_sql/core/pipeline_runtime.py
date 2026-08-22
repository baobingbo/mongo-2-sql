"""
Pipeline Runtime Module

管道运行时执行器，负责按顺序执行各个聚合阶段。
"""

from typing import Any

from ..dialects import get_dialect
from .stage_base import RenderContext
from .stage_loader import StageLoader


class PipelineRuntime:
    """
    管道运行时。
    
    负责按顺序执行 MongoDB 聚合管道的各个阶段，
    并将结果转换为 SQL 查询。
    """
    
    def __init__(
        self,
        collection_name: str,
        stage_loader: StageLoader | None = None,
        dialect: str = 'sqlite'
    ):
        """
        初始化管道运行时。
        
        Args:
            collection_name: MongoDB 集合名称（对应 SQL 表名）
            stage_loader: 阶段加载器实例
            dialect: SQL 方言名称（'sqlite' / 'mysql' / 'postgresql'）
        """
        self.collection_name = collection_name
        self.stage_loader = stage_loader or StageLoader()
        self.dialect = get_dialect(dialect)
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self.processed_stages = 0
        self._reset_context()
    
    def _reset_context(self) -> None:
        """（重）建渲染上下文。execute() 每次调用都会重置，保证实例可安全复用。"""
        self.context = RenderContext(
            collection_name=self.collection_name,
            from_table=self.dialect.quote_ident_smart(self.collection_name),
            from_alias='t',
            dialect=self.dialect
        )
    
    def execute(self, pipeline: list[dict[str, Any]]) -> RenderContext:
        """
        执行聚合管道。
        
        Args:
            pipeline: MongoDB 聚合管道
            
        Returns:
            渲染上下文，包含生成的 SQL 信息
        """
        self.errors = []
        self.warnings = []
        self.processed_stages = 0
        
        # 重置上下文：实例复用时不能残留上一轮的 WHERE/CTE/LIMIT 等状态
        self._reset_context()
        
        # 加载所有阶段处理器
        self.stage_loader.load_all_stages()
        
        # 按顺序处理每个阶段
        for index, stage in enumerate(pipeline):
            if not isinstance(stage, dict):
                self.errors.append(f"Stage {index}: Expected dict, got {type(stage).__name__}")
                continue
            
            # 获取阶段名称和值
            stage_names = list(stage.keys())
            
            if len(stage_names) != 1:
                self.errors.append(f"Stage {index}: Expected exactly one stage operator, got {len(stage_names)}")
                continue
            
            stage_name = stage_names[0]
            stage_value = stage[stage_name]
            
            # 获取阶段处理器
            processor = self.stage_loader.get_processor(stage_name)
            
            if processor is None:
                if self.stage_loader.is_stage_supported(stage_name):
                    self.warnings.append(f"Stage {index}: Processor for '{stage_name}' not loaded yet, skipping")
                else:
                    self.warnings.append(f"Stage {index}: Stage '{stage_name}' is not supported, skipping")
                continue
            
            # 验证阶段值
            try:
                if not processor.validate(stage_value):
                    self.errors.append(f"Stage {index}: Invalid value for '{stage_name}'")
                    continue
            except Exception as e:  # noqa: BLE001 - 校验异常需收集为错误串继续执行
                self.errors.append(f"Stage {index}: Validation error for '{stage_name}': {e}")
                continue
            
            # 处理阶段
            try:
                processor.process(stage_value, self.context)
                self.processed_stages += 1
            except Exception as e:  # noqa: BLE001 - 阶段异常需收集为错误串并快速失败
                self.errors.append(f"Stage {index}: Error processing '{stage_name}': {e}")
                break
        
        return self.context
    
    def get_sql(self) -> str:
        """
        获取生成的 SQL 查询。
        
        Returns:
            SQL 查询字符串
        """
        return self.context.to_sql()
    
    def has_errors(self) -> bool:
        """
        检查是否有错误。
        
        Returns:
            是否有错误
        """
        return len(self.errors) > 0
    
    def has_warnings(self) -> bool:
        """
        检查是否有警告。
        
        Returns:
            是否有警告
        """
        return len(self.warnings) > 0
    
    def get_errors(self) -> list[str]:
        """
        获取错误列表。
        
        Returns:
            错误信息列表
        """
        return self.errors.copy()
    
    def get_warnings(self) -> list[str]:
        """
        获取警告列表。
        
        Returns:
            警告信息列表（含渲染上下文中的方言相关警告）
        """
        merged = list(self.warnings)
        # 合并渲染上下文里的方言相关警告（如某操作符在当前方言下回退）
        ctx_warnings = getattr(self.context, "warnings", None)
        if ctx_warnings:
            merged.extend(ctx_warnings)
        return merged
    
    def get_context(self) -> RenderContext:
        """
        获取渲染上下文。
        
        Returns:
            渲染上下文
        """
        return self.context
