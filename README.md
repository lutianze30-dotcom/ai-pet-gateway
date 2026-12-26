# AI 桌宠联动网关 (ai-pet-gateway)

面向 AI 编程工具的轻量级桌面桌宠联动网关：支持音画同步气泡、双引擎语音合成（TTS）、本地零依赖 HTTP REST API、全场景探头提醒及可选副屏镜像。

> **一句话定位**：让任何 AI 工具（Antigravity、Cursor、VS Code、Codex、聊天客户端等）都能用一行命令或一次 HTTP 请求，让你的桌面 Live2D 桌宠“探头说话”。

---

## 核心特性

- **音画同步播报引擎（`rem_say.py`）**：先静默预取/生成语音 MP3，再同时触发桌宠探头 + 弹气泡 + 播放音频，彻底消除“字早出来了，声音晚好几秒”。
- **双引擎 TTS + 本地缓存（`tts_player.py`）**：支持接入 Fish Audio `s3-pro`（支持 `[happy]` / `[calm]` 等情绪标签），断网、限流或未配置密钥时**自动无感回退到免费的 `edge-tts`**（并自动剥离情绪标签避免念出括号），生成过的语音永久缓存到本地。
- **零依赖本地 HTTP 接口（`pet_api_server.py`）**：纯 Python 标准库实现，在 `http://127.0.0.1:18765` 提供 `/status`、`/say`、`/preset`，**不挑 AI 工具**，能发 POST 请求就能联动。
- **前台窗口智能显隐（`pet_watcher.py`）**：指定编辑器在前台时自动显示桌宠，切到其他软件时自动移出屏幕隐藏；后台任务完成时支持 `--peek` 临时探头几秒后自动退回。
- **安全与轻量**：无任何硬编码 API 密钥，配置文件与语音缓存默认通过 `.gitignore` 忽略。

---

## 整体架构

```mermaid
flowchart LR
    A["任意 AI 工具 / Hook / 脚本"] -->|"POST /say 或 /preset"| B["pet_api_server.py<br/>(本地 HTTP 18765)"]
    A -->|"命令行调用"| C["rem_say.py<br/>(音画同步调度)"]
    B --> C
    C --> D["tts_player.py<br/>(Fish Audio -> edge-tts 回退 + 缓存)"]
    C --> E["Live2DViewerEX ExAPI<br/>(探头 / 气泡 / 动作)"]
    F["pet_watcher.py<br/>(前台窗口监听 / 显隐控制)"] --> E
    C -.->|"可选 Wi-Fi / 串口"| G["ESP32-S3 小副屏"]
```

---

## 怎么下载与安装（小白友好步骤）

### 第 1 步：下载代码（二选一）

- **方式 A（最简单，不用装 Git）**：点击页面右上角绿色的 **`<> Code`** 按钮 → 点击 **`Download ZIP`** → 解压到任意文件夹。
- **方式 B（命令行）**：
  ```bash
  git clone https://github.com/lutianze30-dotcom/ai-pet-gateway.git
  cd ai-pet-gateway
  ```

### 第 2 步：环境准备

1. **Windows 系统 + Python 3.10+**（安装时勾选 `Add Python to PATH`）。
2. 安装 **Live2DViewerEX**（Steam 版）并加载你自己的 Live2D 模型，确保 ExAPI 已开启（默认写入 `app_port` 文件）。
3. （可选）安装免费回退语音依赖：
   ```bash
   pip install -r requirements.txt
   ```

### 第 3 步：填写配置文件

1. 把项目里的 `.env.example` 复制一份，重命名为 `.env`。
2. 用记事本打开 `.env`，按需修改：
   - **不想折腾语音 API？** 留空 `FISH_API_KEY` 即可，会自动用免费的 `edge-tts`。
   - **想换别的软件（Cursor / VS Code / Codex）？** 修改 `PET_TARGET_PROCESS` 为对应的进程名（例如 `Code.exe` 或 `Cursor.exe`）。
   - **Live2DViewerEX 装在 D/E 盘？** 修改 `LIVE2D_APP_PORT_FILE` 为你本机的实际路径。
3. （可选）把 `quotes.example.json` 复制为 `rem_quotes.json`，填入你想轮播的台词（格式为 `[["原文", "中文翻译"], ...]`）。

---

## 怎么启动与使用

### 1. 启动后台守护（自动跟随前台窗口显隐）

- 双击 **`start_pet_watcher.vbs`**（静默后台运行，无黑框），或在终端运行：
  ```bash
  python pet_watcher.py
  ```

### 2. 直接用命令行让桌宠说话

```bash
python rem_say.py "テストが完了しました！
（测试跑通啦！）" --say "[happy]テストが完了しました！" --peek
```

### 3. 启动本地 HTTP 接口（适配任意 AI 工具）

```bash
python pet_api_server.py --port 18765
```

可用接口：

| 方法 | 路径 | 说明 |
| :---: | :--- | :--- |
| `GET` | `/status` | 健康检查与可用预设列表 |
| `POST` | `/say` | 传入 `text`、`say`、`duration`、`motion`、`peek` 驱动桌宠播报 |
| `POST` | `/preset` | 触发预设事件：`build_ok` / `build_fail` / `test_ok` / `done` / `break` |

示例（`curl`）：

```bash
curl -X POST http://127.0.0.1:18765/preset   -H "Content-Type: application/json"   -d '{"event": "build_ok"}'
```

---

## 常见问题

1. **它适配所有 AI 工具吗？**
   - **HTTP 接口部分（`pet_api_server.py`）**：是的，只要工具能发 HTTP 请求或跑命令行，就能驱动桌宠。
   - **前台窗口自动显隐部分（`pet_watcher.py`）**：默认监听 `antigravity.exe`；在 `.env` 里改 `PET_TARGET_PROCESS` 就能换成任意桌面软件（如 `Code.exe`、`Cursor.exe` 等）。
2. **会不会泄露我的 API 密钥？**
   - 不会。真实 `.env` 和语音缓存 `voice_cache/` 都已写入 `.gitignore`；二次开发或上传自己仓库时，请务必确认没有把 `.env` 提交进去。
3. **本仓库包含 Live2D 模型或动漫台词吗？**
   - **不包含**。本项目仅提供网关与调度代码，模型文件与台词请自行通过官方/合规渠道准备。

---

## 文件结构

```text
ai-pet-gateway/
├── pet_watcher.py         # 前台窗口监听、显隐控制与定时台词调度
├── rem_say.py             # 音画同步播报引擎（预取 TTS + 探头 + 气泡 + 可选副屏）
├── tts_player.py          # Fish Audio 主引擎 + edge-tts 自动回退与本地缓存
├── pet_api_server.py      # 零依赖本地 HTTP REST API（默认端口 18765）
├── stop_fallback_hook.py  # Agent Stop Hook 兜底提醒脚本示例
├── start_pet_watcher.vbs  # Windows 静默后台启动脚本
├── .env.example           # 环境变量配置模板（无真实密钥）
├── quotes.example.json    # 最小示例台词文件
├── requirements.txt       # 可选依赖清单
├── LICENSE                # MIT 协议
└── README.md              # 中文使用说明
```

## License

MIT
