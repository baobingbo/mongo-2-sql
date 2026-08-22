"""
Count Stage Module

处理 MongoDB $count 阶段，对应 SQL 的 COUNT(*) 聚合。
"""

from .stage import CountStage

__all__ = ['CountStage']
