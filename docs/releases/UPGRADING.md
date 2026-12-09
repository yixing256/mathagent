# MathAgent 升级与回滚

MathAgent 使用 PyInstaller `onedir` 交付。`mathagent.exe` 与
`_internal/` 中的运行库属于同一个版本，必须一起替换。

## 升级前

1. 关闭所有正在运行的 MathAgent，并确认任务管理器中不再有
   `mathagent.exe`。
2. 保留上一版完整发布 ZIP 和对应的 `SHA256SUMS.txt`，不要只保留解压后的
   文件夹。
3. 备份仍在使用的工程目录。工程文件位于用户选择的路径，不在程序安装
   目录内；升级程序不会主动移动或删除这些文件。
4. 下载新版本 ZIP 后，将文件名旁的校验值
   `mathagent-<version>-win64.zip` 与 `SHA256SUMS.txt` 对照：

   ```powershell
   (Get-FileHash .\mathagent-<version>-win64.zip -Algorithm SHA256).Hash.ToLower()
   Get-Content .\SHA256SUMS.txt
   ```

   两处 SHA-256 必须完全一致。不一致时不要解压或运行。

## 整包替换

1. 将新 ZIP 解压到临时目录，确认存在
   `mathagent\mathagent.exe` 和完整的 `mathagent\_internal\`。
2. 将旧的程序文件夹改名保留，例如
   `mathagent-before-<旧版本>`。
3. 将解压得到的整个 `mathagent` 文件夹放到原程序位置。不要只替换
   `mathagent.exe`，也不要从旧目录复制单个 DLL。
4. 双击新的 `mathagent.exe`，检查能否启动、打开已有工程、查看历史运行
   记录并导出结果。
5. 新版本运行正常后，再按需要清理旧的程序文件夹；上一版 ZIP 仍应保留。

工程格式版本不兼容时，程序应提示“不支持的工程版本”。遇到该提示时不要
修改或删除 `manifest.json`、`runs/`；保留工程备份并用上一版程序打开或
联系维护人员处理。

## 回滚

1. 关闭当前 MathAgent，确认没有残留的 `mathagent.exe` 进程。
2. 将当前程序文件夹改名保留。
3. 解压上一版完整 ZIP，得到原来的 `mathagent` 文件夹，放回原程序位置。
4. 启动旧版，确认工程和历史运行记录仍可打开。

回滚必须使用完整旧版目录，不能只换回旧 `mathagent.exe`。若新版本已经
改写过不兼容的工程文件，应同时恢复升级前备份的工程目录。

## 升级后检查

- 主窗口可打开，无缺少 DLL 或 Qt 平台插件提示。
- 新建工程、打开已有工程和保存运行记录正常。
- 求解、取消、超时提示和结果导出正常。
- 关于信息中的版本与 ZIP 文件名一致。
- 关闭程序后没有残留 `mathagent.exe` 进程。
