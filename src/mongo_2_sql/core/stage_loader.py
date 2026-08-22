"""
Stage Loader Module

内置阶段处理器映射（静态、直接引用类）。

相比原先的 importlib 动态加载：
- 不再有「加载失败仅 print 警告后静默成功」的双轨隐患；
- 阶段缺失 / 导入错误会在首次调用时直接抛出，可在运行期静态发现；
- 去掉冗余的字符串路径解析与备用 import 分支。
"""


from .stage_base import StageProcessor


def _builtin_stage_classes() -> dict[str, type[StageProcessor]]:
    """
    返回内置阶段名 -> 阶段处理器类的静态映射。

    阶段类在此处才导入（延迟导入），避免在 ``core`` 包导入期
    触发 ``stages`` 的急切加载，从而规避潜在的循环导入。
    """
    from ..stages.add_fields.stage import AddFieldsStage, SetStage
    from ..stages.count.stage import CountStage
    from ..stages.group.stage import GroupStage
    from ..stages.limit.stage import LimitStage, SkipStage
    from ..stages.lookup.stage import LookupStage
    from ..stages.match.stage import MatchStage
    from ..stages.project.stage import ProjectStage
    from ..stages.sort.stage import SortStage
    from ..stages.sort_by_count.stage import SortByCountStage
    from ..stages.unwind.stage import UnwindStage

    return {
        '$match': MatchStage,
        '$project': ProjectStage,
        '$group': GroupStage,
        '$sort': SortStage,
        '$limit': LimitStage,
        '$lookup': LookupStage,
        '$unwind': UnwindStage,
        '$skip': SkipStage,
        '$addFields': AddFieldsStage,
        '$set': SetStage,
        '$count': CountStage,
        '$sortByCount': SortByCountStage,
    }


class StageLoader:
    """
    阶段加载器。

    提供所有可用的阶段处理器。映射为静态（直接引用类），
    不再依赖 importlib 运行时解析。
    """

    def __init__(self, stages_package: str = 'mongo_2_sql.stages'):
        """
        初始化阶段加载器。

        Args:
            stages_package: 阶段处理器所在的包路径（保留以兼容旧签名）
        """
        self.stages_package = stages_package
        self._processors: dict[str, StageProcessor] = {}
        self._custom_classes: dict[str, type[StageProcessor]] = {}

    def load_all_stages(self) -> dict[str, StageProcessor]:
        """
        加载所有可用的阶段处理器。

        Returns:
            阶段名称到处理器实例的映射
        """
        if self._processors:
            return self._processors

        classes = {**_builtin_stage_classes(), **self._custom_classes}
        for name, cls in classes.items():
            self._processors[name] = cls()

        return self._processors

    def get_processor(self, stage_name: str) -> StageProcessor | None:
        """
        获取指定阶段的处理器。

        Args:
            stage_name: 阶段名称（如 '$match'）

        Returns:
            阶段处理器实例，如果不存在则返回 None
        """
        if stage_name in self._processors:
            return self._processors[stage_name]

        classes = {**_builtin_stage_classes(), **self._custom_classes}
        if stage_name in classes:
            processor = classes[stage_name]()
            self._processors[stage_name] = processor
            return processor

        return None

    def register_processor(
        self, stage_name: str, processor_class: type[StageProcessor]
    ) -> None:
        """
        注册自定义阶段处理器。

        Args:
            stage_name: 阶段名称
            processor_class: 处理器类
        """
        self._custom_classes[stage_name] = processor_class
        self._processors[stage_name] = processor_class()

    def list_available_stages(self) -> list:
        """
        列出所有可用的内置阶段。

        Returns:
            内置阶段名称列表
        """
        return list(_builtin_stage_classes().keys())

    def is_stage_supported(self, stage_name: str) -> bool:
        """
        检查内置阶段是否受支持。

        Args:
            stage_name: 阶段名称

        Returns:
            是否受支持
        """
        return stage_name in _builtin_stage_classes()
