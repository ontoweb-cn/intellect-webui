# TC-BATCHA-SEC4：SEC-4 技能/工作区文件读取加固

- 截图/日志目录：`tests/e2e-tests/results/hermes-batch-a/`
- 测试文件：`tests/test_hermes_batch_a_sec4_file_read.py`
- 前置：pytest 自动启动独立 test server；技能目录写入测试状态目录 `profiles/e2e-batcha-sec4/skills/`
- 隔离声明（R3/R5）：profile `e2e-batcha-sec4`；技能/链接/管道文件均在测试状态目录或 `tmp_path`；finally 清理 profile 目录
- 原生弹窗约定：无
- R6 现状口径：技能接口为真实 HTTP；helper 与工作区读取为真实 Python 单元测试；macOS 平台语义以本机实跑为准

| 用例 | 目的 | 步骤（操作） | 预期结果 | 优先级 | 手册 |
|---|---|---|---|---|---|
| TC-BATCHA-401 | 技能硬链接拒绝 | 技能目录建到外部文件的硬链接，`GET /api/skills/content?name=..&file=references/hard.txt` | 400/403；响应不含外部内容 | P0 | §4.1 |
| TC-BATCHA-402 | 技能符号链接拒绝 | 技能目录建指向外部文件的符号链接并请求 | 400/403；不泄漏外部内容 | P0 | §4.1 |
| TC-BATCHA-403 | FIFO 与超大文件拒绝 | 技能目录建 FIFO、1MB+64B 文件并请求 | FIFO 返回 400/403/415；超大返回 400/413 | P1 | §4.1 |
| TC-BATCHA-404 | 畸形路径不 500 | 请求 NUL、`..%2F..%2Fetc%2Fpasswd`、`..%5C..` | 全部 400/403/404，且非 500 | P0 | §4.1 |
| TC-BATCHA-405 | 安全读取 helper 负向矩阵 | 对 `api.safe_file_read.read_text_file` 传入 symlink/hardlink/FIFO/`..`/绝对路径/NUL/超限 | 全部 `ValueError`/`OSError`；合法文件返回内容与大小 | P0 | §4.1 |
| TC-BATCHA-406 | 读后变化检测 | monkeypatch 第二次 `os.fstat` 返回 size+1 | `ValueError`（changed/mismatch） | P1 | §4.1 |
| TC-BATCHA-407 | 工作区硬链接/FIFO 拒绝 | `read_file_content(ws, "hard.txt"/"pipe.txt")`；合法普通文件正常 | 普通文件 OK；硬链接/FIFO 抛 `ValueError` | P0 | §4.2 |
| TC-BATCHA-408 | 工作区内符号链接回归 | 工作区内 `alias.txt -> real.txt` 调用 `read_file_content` | 返回 real 内容（保持既有允许策略） | P1 | §4.2 |
