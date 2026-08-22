"""
Mongo to SQL - Core Module

提供 MongoDB 聚合管道到 SQL 转换的核心基础设施。
"""

from .pipeline_runtime import PipelineRuntime
from .stage_base import StageProcessor
from .stage_loader import StageLoader

__all__ = [
    'PipelineRuntime',
    'StageLoader',
    'StageProcessor',
]
