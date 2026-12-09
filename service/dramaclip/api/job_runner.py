"""兼容重导出：线程化作业启动壳已下沉 `flows/job_runner.py`。

它是「编排执行体」的一部分（造作业、跑线程、看门狗收尾），不是 RPC 词汇；
下沉后 flows 在自己层里用，api 侧同名 import 保持调用点不迁移。
"""

from __future__ import annotations

from dramaclip.flows.job_runner import first_active_job, launch_threaded_job

__all__ = ["first_active_job", "launch_threaded_job"]
