# 工作簿读取依赖

用户已批准加入 openpyxl，两份依赖白名单均允许 3.1 至 4 之前的版本。用途是按工作表及区域读取常用 XLSX。标准库手工解析 XML 难以正确处理共享字符串和日期，使用 Office 自动化则要求安装 Excel。选择纯 Python 的 openpyxl 和 et-xmlfile（MIT），锁定版本见 requirements-xlsx.lock。只读模式使用单元格缓存值，公式不重新计算。发行包增量和独立环境冒烟待发布验收。此本地记录不替代远程审批记录。
