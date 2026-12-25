# noca-controllers 启停脚本（副本）

这里是 `noca-controllers-windows-v0.0.1` 发行包里附带的两个批处理文件的**原样副本**，放在仓库里方便查阅/恢复：

| 文件 | 说明 |
|---|---|
| `start-noca.bat` | 设置 `credentials/` 下的 token 与 TLS 环境变量，调用同目录的 `run_executables.bat` 启动 8000（Computer Interaction）/ 8001（Browser Use）/ 8002（Terminal Use）三个服务；三个端口都已监听时直接退出，不重启。 |
| `stop-noca.bat` | 按进程名结束三个 controller（`computer_controller.exe` / `browser_controller.exe` / `terminal_controller.exe`）。 |

使用方法：把这两个文件放回 NOCA 安装目录（与 `run_executables.bat`、`computer_controller.exe`、`credentials\` 同级）后运行 `start-noca.bat`。
仅靠这两个文件不能启动服务——还需要发行包里的三个 `*_controller.exe`、`run_executables.bat` 以及 `credentials/`。
