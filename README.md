# ReelBoard · 素材台

> 把一堆视频素材变成一屏能看懂的接触表、波形和时间线；再把你的选择导出成人和 AI 都能直接执行的剪辑决策表（EDL）。

![ReelBoard 界面演示](docs/screenshot.png)

<sub>截图使用程序合成的演示素材，不包含任何真实用户内容。</sub>

ReelBoard 是一个**本地运行**的素材浏览 + 粗剪决策工具。它面向「不会剪、但能看出好坏」的创作者，也为 AI agent 留好了接口。它不直接替你生成最终成片，而是把你脑中的取舍变成一份**结构化、可迭代、可解释**的剪辑蓝图。

## 它解决什么问题

- 素材散落在文件夹里，光看文件名想不起来内容；
- 长视频看一遍要很久，没法「同时看到整段」；
- 让 AI 直接剪辑，结果无法解释、无法局部修改，每次只能推倒重来；
- 你说不清自己想要什么，但能看出哪里不对。

ReelBoard 的做法：

1. 把每段素材压成一张接触表（横屏 6×2 / 竖屏 8×1 帧），加上波形、时间刻度和可选的台词转写，在一屏里看到全部内容；
2. 你在波形轨道上拖出区间，加入时间线；**时间线的顺序就是成片顺序**；
3. 时间线自动保存为 `projects/current.json`，也可以导出为 `.reelboard.json`；
4. 这份 JSON 就是 EDL：人可以拿去剪映里精修，AI 可以读它出下一版（自动渲染、剪映草稿、多版 A/B/C）。

## 现在能做什么

- 递归扫描素材目录，读取时长、分辨率、帧率、音轨、文件大小和日期；
- 生成**接触表缩略图**、**音频波形**和时间刻度（长素材用快速 seek，不整段解码）；
- 读取视频同目录同名的 `.srt` / `.vtt` / `.json` 字幕；可选本地 `faster-whisper` 转写；
- 在波形轨道上**拖动框选**区间；单击预览该位置 4 秒；支持播放全片；
- 时间线支持拖动排序、上下移动、单段预览、按顺序连续预览、清空；
- 自动保存到 `projects/current.json`，同时有 localStorage 兜底；支持导入 / 导出 EDL；
- 按文件名 / 台词搜索；按日期、名称、时长排序；
- 素材、缩略图、项目都留在本机，不上传。

## 快速开始

环境：**Python 3.10+** 和 **ffmpeg**。

> Windows 上如果装了剪映专业版，ReelBoard 会自动复用剪映自带的 ffmpeg，不用单独安装。其他系统请先安装 ffmpeg（或通过 `--ffmpeg` / 环境变量 `REELBOARD_FFMPEG` 指定）。

```powershell
# 一步扫描并启动网页（Windows 也可以用 reelboard.cmd，它会自动寻找 Python）
python reelboard.py run "D:\你的素材目录"
```

浏览器会自动打开（默认 `http://127.0.0.1:8765/`）。如果默认端口被占用且没有显式指定 `--port`，会自动尝试后面的端口，终端会打印实际地址。

Windows 上可以直接用批处理入口，省得处理 Python PATH：

```powershell
reelboard.cmd run "D:\你的素材目录"
```

也可以分两步：

```powershell
python reelboard.py scan "D:\你的素材目录"
python reelboard.py serve
```

扫描完成后刷新页面即可看到新素材。`scan` 默认递归子目录；未变化的文件会复用上次的缩略图、波形和元数据，只处理新增或修改过的素材。

### 常用参数

```text
scan / run:
  --data DIR          生成数据目录（默认 ./data）
  --workers N         并行处理的素材数（默认 4）
  --no-waveform       不生成波形（只想要缩略图时更快）
  --no-recursive      只扫当前目录
  --force             忽略复用，全部重新处理
  --ffmpeg PATH       指定 ffmpeg
  --whisper MODEL     本地转写模型：tiny / base / small / medium …
  --language LANG     转写语言，如 zh / en（不填自动检测）

serve / run:
  --port N            端口（默认 8765；未指定时被占用会自动向后尝试）
  --no-open           不自动打开浏览器
  --root DIR          覆盖素材根目录（默认使用 index.json 里记录的 source）
```

### 可选：本地转写

```powershell
pip install -r requirements-optional.txt
python reelboard.py scan "D:\素材" --whisper small --language zh
```

已有字幕就不需要 Whisper：把 `视频同名.srt` / `.vtt` / `.json` 放在视频旁边，下次扫描（或删掉 `data/index.json` 后重扫）即可看到台词。JSON 格式：

```json
{
  "segments": [
    { "start": 0.0, "end": 1.2, "text": "这是第一句。" }
  ]
}
```

转写结果保存在 `data/transcripts/<clipId>.json`，后续扫描会优先读同目录字幕，其次读转写结果。

## 使用方式

1. 左侧素材库浏览每段素材。接触表上方是文件名、时长、分辨率、帧率、大小和日期。
2. 在每张卡片底部的**波形轨道**上拖动框选区间；单击任意位置会从那里预览 4 秒。选区右侧会显示精确的入点 / 出点。
3. 点「+ 加入时间线」。可以重复加入同一素材的不同区间。
4. 右侧时间线：拖动条目排序，或用 ↑ / ↓ 微调；▶ 单段预览；「×」移除；「预览时间线」会按顺序连续播放每一段。
5. 项目名可以改；所有改动会自动保存到 `projects/current.json`。需要留档或交给别的工具时，点「导出 EDL」。

> 浏览器预览依赖编码格式：H.264 / MP4 最稳。HEVC / MKV 等浏览器不支持时只会提示无法播放，缩略图、波形、选段和 EDL 仍可正常使用。

## EDL / 项目格式

`projects/current.json` 的示例：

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
      "out": 7.2
    }
  ]
}
```

- 所有时间单位都是**秒**；`in` / `out` 是源文件内时间；
- `items` 数组顺序就是成片顺序；
- `file` 相对 `source`（即 `data/index.json` 中的素材根目录）；
- `clipId` 对应 `data/index.json` 里的素材；`note` 可选，当前 UI 不写入但导入 / 导出会保留。

`data/index.json` 记录素材索引（时长、尺寸、缩略图路径、波形峰值、转写、字幕来源等），由 `scan` 生成，不纳入 Git。

### 给 AI agent 的接口

agent 只要读两个文件就能接手：

1. `data/index.json`：有哪些素材、每段多长、转写内容、缩略图在哪里；
2. `projects/current.json`：当前粗剪顺序和每段的入点 / 出点。

比如让 Codex 按 EDL 用 ffmpeg 渲染一版成片，或者把 EDL 转换成剪映草稿，都是直接读这两个文件。详细的数据契约、协作约定和任务优先级见 [AGENTS.md](AGENTS.md)。

**注意**：页面打开时不要直接修改 `projects/current.json`，因为页面下一次自动保存会覆盖它。推荐流程是「导出 EDL → 修改文件 → 用页面里的『导入』载入」；或者先停止页面编辑再改文件。后续如需外部修改热加载 / 冲突处理，会在 Issue 中单独设计。

## 目录结构

```text
reelboard.py                CLI 入口：scan / serve / run
reelboard.cmd               Windows 启动入口（自动寻找 Python）
reelboard_core/
  scanner.py                扫描、ffmpeg 探测、接触表、波形、字幕解析、index.json
  server.py                 本地 HTTP 服务、Range 流媒体、项目 API
  transcription.py          可选 faster-whisper 封装
web/
  index.html                单页壳
  styles.css                深色编辑台样式
  app.js                    全部前端逻辑（vanilla JS，无构建）
tests/                      单元测试 + HTTP 接口测试
data/                       扫描生成的数据（不入库）
projects/                   当前项目文件（不入库）
docs/screenshot.png         界面演示截图（合成演示素材）
```

## 路线图

需求与验收标准都在 GitHub Issues 中维护，按优先级大致为：

- [ ] **[#1 剪映草稿导出](https://github.com/shihao-Amber/reelboard/issues/1)**：把 EDL 转成剪映工程，在剪映时间线里继续精修（当前最优先）
- [ ] **[#2 EDL → 成片渲染](https://github.com/shihao-Amber/reelboard/issues/2)**：按 items 用 ffmpeg 拼接、字幕、配乐音量 ducking、转场，支持多版输出
- [ ] **[#3 镜头切分与自动标签](https://github.com/shihao-Amber/reelboard/issues/3)**：PySceneDetect / 视觉模型做镜头边界、场景描述，按内容找画面
- [ ] **[#4 风格规则库与多版本](https://github.com/shihao-Amber/reelboard/issues/4)**：把吐槽沉淀成 `style.md`，让 agent 出 A/B/C 方案并解释改动
- [ ] **[#5 转写体验](https://github.com/shihao-Amber/reelboard/issues/5)**：Whisper 进度 / 断点续转 / 页面内校对
- [ ] **[#6 素材库体验](https://github.com/shihao-Amber/reelboard/issues/6)**：虚拟滚动、批量选择、缩略图密度切换
- [ ] **[#7 CI 与 PR 模板](https://github.com/shihao-Amber/reelboard/issues/7)**：接入 GitHub Actions（当前推送令牌缺少 workflow 权限）
- [ ] **[#8 外部修改冲突处理](https://github.com/shihao-Amber/reelboard/issues/8)**：页面与 agent 同时修改 `projects/current.json` 时的检测与合并
- [ ] **[#9 预览代理转码](https://github.com/shihao-Amber/reelboard/issues/9)**：为浏览器不兼容格式生成低码率预览代理

欢迎用 Issue 模板提新需求。

## 已知限制

- 浏览器能否直接预览取决于封装和编码；H.264 MP4 最稳。接触表、波形、选段和 EDL 不依赖预览。
- 首次扫描会对每个素材调用 ffmpeg 抽帧和提取音频，素材多或单条很长时需要等待；
- 单轨，没有字幕轨、音乐轨、转场、多机位；
- 自动保存没有版本历史；需要留档时请用「导出 EDL」；
- 自动保存依赖本地服务；脱离服务时会退回浏览器 localStorage。

## 开发与测试

```bash
python -m unittest discover -s tests -v
node --check web/app.js
python -m py_compile reelboard.py reelboard_core/*.py
```

前端没有构建步骤，改完刷新浏览器即可。数据格式、实现约束和协作方式见 [AGENTS.md](AGENTS.md)。

## 协作方式：GitHub 是大本营

- 所有需求和缺陷先在 **Issues** 里建条目（已提供模板）；
- 改动走分支 + PR，PR 关联 Issue；
- `main` 保持可运行；合并前在本地跑 Python 测试和前端语法检查（CI workflow 待接入，见 [#7](https://github.com/shihao-Amber/reelboard/issues/7)）；
- 这个项目会同时由你和 Codex 等 agent 维护，agent 可以直接读取 [AGENTS.md](AGENTS.md) 后接任务。

仓库地址：<https://github.com/shihao-Amber/reelboard>

## License

[MIT](LICENSE)
