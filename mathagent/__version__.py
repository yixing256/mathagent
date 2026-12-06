"""版本号单一来源（13-role-release.md §3）。

pyproject.toml 通过 [tool.setuptools.dynamic] 引用本值，
packaging/mathagent.spec 以文本方式读取本值，三处不各写一份。
"""

__version__ = "0.1.0"
