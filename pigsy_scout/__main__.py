"""`python3 -m pigsy_scout`：手动触发与以后的定时触发共用这一入口。"""

import sys

from .cli import main

sys.exit(main())
