"""
Sort By Count Stage Module

处理 MongoDB $sortByCount 阶段，等价于 $group + $sort 的组合。
"""

from .stage import SortByCountStage

__all__ = ['SortByCountStage']
