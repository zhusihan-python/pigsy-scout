"""在线采集的合成故障与离线供给：照常执行命令行，但替换发请求的环节。

在仓库根目录运行（不属于正常运行入口）：
  python3 -m tests.online_faults --pages FILE run --config ...        # 用 FILE 里的页响应代替网络
  python3 -m tests.online_faults --fail-page 2 run --config ...      # 第 2 个请求直接报 HTTP 503，不发给来源
  python3 -m tests.online_faults --crash-on-commit run --config ...  # 提交前进程直接退出，退出码 70

FILE 是 JSON 数组，按页序排列：[{"url": 该页的请求地址, "package": release package}, ...]。
三个选项可以叠加。DieOnCommit 与 tests/crash_on_commit.py 里的相同，这里没有改动那个文件。
"""

import json
import os
import sys

from pigsy_scout import cli, harvest, store


class OfflinePages:
    """按地址返回准备好的页响应，记下请求过的地址；可以让第几个请求失败。"""

    def __init__(self, pages, fail_on=None):
        self.bodies = {
            page["url"]: page["package"]
            if isinstance(page["package"], bytes)
            else json.dumps(page["package"], ensure_ascii=False).encode("utf-8")
            for page in pages
        }
        self.fail_on = fail_on
        self.requests = []

    def get(self, url):
        self.requests.append(url)
        if len(self.requests) == self.fail_on:
            raise harvest.HarvestError(f"模拟第 {self.fail_on} 个请求失败：HTTP 503　{url}")
        if url not in self.bodies:
            raise harvest.HarvestError(f"离线页里没有这个地址：{url}")
        return self.bodies[url]


class DieOnCommit:
    """除 commit 以外的调用原样转给真实连接；一到 commit 进程立即退出。"""

    def __init__(self, conn):
        self._conn = conn

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def commit(self):
        os._exit(70)


def fail_real_requests(number):
    """真实请求照常发出，但第 number 个在发出前直接报错。"""

    real = harvest.http_get
    seen = 0

    def get(url):
        nonlocal seen
        seen += 1
        if seen == number:
            raise harvest.HarvestError(f"模拟第 {number} 个请求失败：HTTP 503　{url}")
        return real(url)

    harvest.http_get = get


def main(argv) -> int:
    path, fail_on = None, None
    while argv and argv[0] != "run":
        flag = argv.pop(0)
        if flag == "--pages":
            path = argv.pop(0)
        elif flag == "--fail-page":
            fail_on = int(argv.pop(0))
        elif flag == "--crash-on-commit":
            connect = store.connect
            store.connect = lambda path, **kwargs: DieOnCommit(connect(path, **kwargs))
        else:
            raise SystemExit(f"未知选项：{flag}")
    if path is not None:  # 离线页代替网络，可以让其中第 fail_on 个请求失败
        with open(path, encoding="utf-8") as handle:
            pages = json.load(handle)
        harvest.http_get = OfflinePages(pages, fail_on=fail_on).get
    elif fail_on is not None:  # 真实请求照常发出，第 fail_on 个在发出前报错
        fail_real_requests(fail_on)
    return cli.main(argv)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
