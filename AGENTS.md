# AGENTS.md — ReelBoard

本文件写给在这个仓库里工作的编码代理（Codex 等）。开始任何改动前，请先读完本文件，并查看 GitHub Issues。

## 一句话

ReelBoard 把本地视频素材扫描成可视化素材库（接触表、波形、转写），让用户在页面上选段、排粗剪，并把选择保存成人和 AI 都能直接读取的剪辑决策表（EDL）。核心原则：**人负责取舍，agent 负责执行；数据是文件，不是黑盒。**

## 协作方式（必须遵守）

- 远程仓库：<https://github.com/shihao-Amber/reelboard>
- **GitHub 是唯一事实来源。任何需求或缺陷都先在 Issues 里建条目**（使用 `.github/ISSUE_TEMPLATE/` 里的模板），再开分支实现。
- 分支命名：`feat/...`、`fix/...`、`docs/...`、`refactor/...`；通过 PR 合入 `main`，PR 描述里写 `Closes #N`。
- `main` 必须保持可运行。不要为了小改动重写数据格式；如必须变更 EDL / `index.json` 结构，需要提升 `version`、更新本文件与 README，并提供兼容旧项目的读取路径。
- 用户主要使用中文。界面文案、README、Issue、PR 说明用中文；代码标识符、API、commit message 可用英文。
- **不要提交**：`data/` 下的生成物、`projects/current.json`、素材视频、`.tmp/`、`node_modules/`、导出的个人项目文件。仓库里不放用户素材。
- 应用完全本地运行，不要引入上传、遥测、云端账号或在线 CDN 依赖。不要读取或输出用户的私密凭据。

## 本地启动

要求：Python 3.10+、ffmpeg。核心代码只用标准库。

```powershell
# 扫描 + 启动页面（推荐，自动找端口并打开浏览器）
python reelboard.py run "D:\你的素材目录" --no-open

# 分步
python reelboard.py scan "D:\你的素材目录"
python reelboard.py serve --no-open

# Windows 也可以用批处理入口；它会依次尝试 .venv、py -3、DSH runtime Python 和系统 Python
reelboard.cmd run "D:\你的素材目录"
```

Windows 上如果装了剪映专业版，`scanner.find_ffmpeg()` 会自动复用剪映自带的 ffmpeg（可能没有 ffprobe，代码有解析 `ffmpeg -i` 的兜底）。也可用 `--ffmpeg` / 环境变量 `REELBOARD_FFMPEG` 指定。页面默认在 `http://127.0.0.1:8765/`；未显式传 `--port` 且端口被占用时自动尝试后面的端口。

可选的本地转写：

```powershell
pip install -r requirements-optional.txt
python reelboard.py scan "D:\素材" --whisper small --language zh
```

## 架构地图

```
reelboard.py                     CLI: scan / serve / run
reelboard.cmd                    Windows 启动包装（自动找 Python，支持无 PATH 的 DSH runtime）
reelboard_core/
  scanner.py                     扫描、ffmpeg 探测、接触表、波形、字幕解析、index.json
  server.py                      本地 HTTP 服务、Range 流媒体、项目 API
  transcription.py               可选 faster-whisper 封装（延迟导入）
web/
  index.html                     单页壳
  styles.css                     全部样式（深色编辑台风格）
  app.js                         所有前端逻辑（vanilla JS，无构建）
tests/
  test_scanner.py                纯函数 / 文件收集 / 字幕加载
  test_server.py                 Range、safe_join、项目校验、HTTP 集成
```

数据流：

```
素材目录 --scan--> data/index.json + data/filmstrips/*.jpg
页面读取 index.json，读取 /media/* 预览
用户在页面拖选 + 排序 --> projects/current.json（自动保存） + 可导出 .reelboard.json
agent / 剪映草稿导出 / 渲染器 读取 projects/current.json
```

## 数据契约（破坏性修改需谨慎）

### `data/index.json`（由扫描生成，不入库）

```json
{
  "version": 1,
  "tool": "ReelBoard",
  "scannedAt": "2026-12-15T08:00:00",
  "source": "D:\\Footage",
  "ffmpeg": "C:\\...\\ffmpeg.exe",
  "clipCount": 1,
  "totalDuration": 12.5,
  "clips": [
    {
      "id": "a1b2c3d4e5f6",
      "file": "day1/001.mp4",
      "name": "001.mp4",
      "duration": 12.5,
      "width": 1080,
      "height": 1920,
      "fps": 30,
      "size": 12345678,
      "mtime": 1790000000.0,
      "hasAudio": true,
      "filmstrip": "filmstrips/a1b2c3d4e5f6.jpg",
      "stripFrames": 8,
      "stripCols": 8,
      "stripRows": 1,
      "peaks": [0.1, 0.4],
      "transcript": [{ "start": 0.0, "end": 1.2, "text": "……" }],
      "transcriptSource": "srt"
    }
  ]
}
```

- 时间单位一律为**秒**（浮点数）。`width` / `height` 是显示方向（已处理旋转）。
- `id` 由相对路径的 SHA-1 前 12 位生成，路径不变则稳定。
- `file` 相对 `source`，使用 `/` 分隔；页面用 `/media/<encoded>` 访问。
- `filmstrip` 是相对 `data/` 的路径，展示由 ffmpeg 生成的接触表（横屏 6×2、竖屏 8×1、方屏 6×2）。
- 转写来源优先级：视频同目录同名 `.srt` / `.vtt` / `.json` → `data/transcripts/<id>.json`。
- 扫描默认复用未变化文件（size + mtime）的元数据、缩略图和波形；`--force` 全部重建。

### `projects/current.json`（页面自动保存的 EDL，不入库）

```json
{
  "version": 1,
  "name": "我的粗剪",
  "source": "D:\\Footage",
  "updatedAt": "2026-12-15T08:00:00.000Z",
  "items": [
    {
      "clipId": "a1b2c3d4e5f6",
      "file": "day1/001.mp4",
      "name": "001.mp4",
      "in": 2.5,
      "out": 7.2,
      "note": "可选备注"
    }
  ]
}
```

- `items` 数组顺序就是成片顺序。
- `in` / `out` 是源文件内时间，单位秒；`out` 必须大于 `in`。
- `file` 相对 `source`；`clipId` 对应 `data/index.json` 的素材 id。缺失素材的条目仍会保留并显示为 missing，但不可预览。
- `note` 是可选的，当前 UI 不会写入，但导入/导出会保留。
- 前端在改动后约 450ms 防抖 POST 到 `/api/project`，由服务端原子写入 `projects/current.json`（临时文件 + `os.replace`）。同时写 localStorage 作为离线兜底。
- **重要**：页面打开时不要直接改 `projects/current.json`，下一次自动保存会覆盖。让用户用“导出 → 修改 → 导入”，或先停止编辑。后续如果要做外部文件热加载/冲突处理，请作为独立 Issue 设计。

### HTTP API

| 路由 | 说明 |
| --- | --- |
| `GET /`、`/styles.css`、`/app.js`、`/favicon.svg` | 静态前端 |
| `GET /data/*` | 索引、缩略图、转写文件 |
| `GET /media/*` | 原始媒体（支持单 Range，用于 `<video>` 拖动） |
| `GET /api/project` | 读取当前项目；不存在时返回 404 JSON |
| `POST /api/project` | 校验并保存项目（请求体上限 10MB） |
| `GET /api/info` | 当前素材目录、数量、扫描时间 |
| `GET /api/health` | 健康检查 |

所有文件访问必须走 `safe_join()`；默认只监听 `127.0.0.1`。

## 实现约束

- **Python 核心只用标准库**。`faster-whisper` 是唯一可选依赖，必须延迟导入；未安装时给出可操作的中文提示。
- **前端无框架、无构建步骤、无 CDN**。保持 `web/app.js` 可直接 `node --check`，改完刷新页面即可。不要引入 React/Vue/构建链，除非先开 Issue 讨论。
- **安全**：所有拼进 `innerHTML` 的用户数据都要经过 `escapeHtml`；不要用未解码的 URL 路径直接拼文件路径；服务端负责校验项目结构。
- **兼容性**：路径可能包含中文、空格、盘符；代码在 Windows 和 POSIX 都应工作。调用 ffmpeg 用参数列表，不要 `shell=True`。
- **长素材性能**：接触表通过多个 `-ss` 输入 + `xstack` 快速抽帧，不要退回整段解码；失败时才有 `fps/tile` 兜底。波形用 4kHz 单声道 PCM。
- **预览可靠性**：浏览器不能播放的编码不应影响选段、缩略图、波形和 EDL；错误只提示，不抛到页面外。依赖浏览器 H.264/MP4 最稳。
- **UX 文案**：中文。时间显示为 `m:ss` / `h:mm:ss`，数据里保持秒。拖选在波形轨道上进行；单击预览 4 秒；Esc 关闭播放器。窄屏（≤980px）顶栏和时间线会堆叠，改布局时注意别产生横向溢出。
- **不要提交测试产物或生成数据**。如果你在本地跑了扫描，`git status` 里不应出现 `data/`、`projects/current.json`。

## 测试

```bash
python -m unittest discover -s tests -v
node --check web/app.js
python -m py_compile reelboard.py reelboard_core/*.py
```

- 改动 `scanner.py` 的解析/收集/字幕逻辑：在 `tests/test_scanner.py` 加用例。
- 改动 HTTP 路由、Range、校验：在 `tests/test_server.py` 加用例。
- 改动前端交互：用 `python reelboard.py run <一个小素材目录>` 手动验证至少这些流程：拖选 → 加入时间线 → 重排 → 预览 → 刷新后恢复 → 导出/导入 → 搜索。条件允许时用真实浏览器自动化再跑一遍。仓库内没有浏览器测试依赖，这是有意的。
- 目前 GitHub Actions CI workflow 尚未接入（推送 workflow 文件需要额外的 `workflow` 权限，见 Issue #7）；提交前请在本地运行上面的检查。

## 路线图 / 可以接的任务

详见 README 与 GitHub Issues；优先级大致如下：

1. **剪映草稿导出**（最重要）：把 EDL 转成可在剪映专业版打开的精修工程，让人在剪映时间线里继续改。建议新增 `reelboard_core/jianying.py` 或 `exporters/`，把 EDL 作为规范输入（不要改 EDL 来迁就草稿格式）。调研 `pyJianYingDraft` 等库时注意锁定版本，并把剪映版本限制写进 README。
2. **EDL → 成片渲染**：用 ffmpeg 按 items 拼接，处理字幕、配乐、音量 ducking、转场，并可导出多版。
3. **镜头切分与自动标签**：PySceneDetect / 视觉模型为素材加镜头边界、场景描述，支持“按内容找画面”。
4. **风格规则库与多版本**：让用户把对预览的吐槽沉淀为 `style.md`，agent 读规则产出 A/B/C 方案并解释改动。
5. **转写与素材库体验**：Whisper 进度/断点/模型缓存、转写字幕编辑、虚拟滚动、批量选择、缩略图密度切换、导出结果可视化。

做较大功能前先开 Issue 对齐范围；不要把不相关的小改动混进同一个 PR。

## Definition of Done

- 相关测试和 `node --check web/app.js` 通过；
- 手动验证关键流程（见上）；
- 数据契约或用户可见行为变化已同步到 README / 本文件；
- `git status` 里没有生成数据或个人素材；
- PR 关联 Issue，说明改了什么、如何验证、还有什么没做。
