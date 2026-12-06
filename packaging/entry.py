"""onedir 入口脚本。

单独放一个入口而不是直接把包内 __main__.py 当脚本执行，
避免 PyInstaller 下 __package__ 为空导致相对导入语义变化。
"""

from mathagent.__main__ import main

raise SystemExit(main())
