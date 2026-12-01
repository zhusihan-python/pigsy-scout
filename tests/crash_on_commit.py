"""合成故障：照常执行命令行，但事务提交前进程直接退出，不提交、不清理。

在仓库根目录运行：python3 -m tests.crash_on_commit run --config ... [--db ...] [--input ...]
退出码 70 表示已在提交点中断。只用于 M1.md 回放表第 4 步，不属于正常运行入口。
"""

import os
import sys

from pigsy_scout import cli, store


class DieOnCommit:
    """除 commit 以外的调用原样转给真实连接；一到 commit 进程立即退出。"""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def commit(self):
        os._exit(70)


_connect = store.connect
store.connect = lambda path, **kwargs: DieOnCommit(_connect(path, **kwargs))

sys.exit(cli.main(sys.argv[1:]))
