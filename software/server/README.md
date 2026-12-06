# 看见下一步（独立远程 API 版）

这是一个面向视障用户的图片行动辅助 Demo：上传图片或调用摄像头拍照，输入任务，软件调用**远程多模态模型 API**，再把模型结果做结构化解析、安全清洗和中文语音播报。

## 路演网站

访问 `/roadshow/` 查看人文纪实路演网站，体验取景区的上滑、左滑按住与下滑。A3 竖版海报提供 [PDF](static/roadshow/poster.pdf) 和 [PNG](static/roadshow/poster.png)。路演页面使用模拟场景和识别结果，不需要业务口令或摄像头权限。也可直接打开 [路演首页](static/roadshow/index.html) 离线演示。海报源文件和打印方式见 [路演目录说明](static/roadshow/README.md)。

## 现在与本地模型完全解耦

本版本：

- 不加载 MiniCPM-o 或其他本地模型权重。
- 不需要 `torch`、`torch_npu`、`transformers`、CUDA、NPU 或 llama.cpp。
- 软件可以单独安装和运行，只需能访问一个支持图片输入的远程模型 API。
- 支持多个模型配置，并可在网页中切换。
- 支持临时覆盖模型 ID，同一个 API 地址下可切换其他模型。
- 保留原有安全规则、结构化 JSON、FastAPI、Gradio、浏览器中文播报、Mock 和测试。

> 模型接口要求：兼容 OpenAI 风格的 `POST /chat/completions`，并支持 `image_url` 数据 URI 图片输入。模型本身必须具备视觉理解能力。

## 架构

```text
微信小程序（手机自己的摄像头）
或 手机本地程序（眼镜送来的 JPEG + 手机网页上的这句话，client=phone）
或 旧演示 /glasses（本机摄像头）
      │ 第一视角照片 + 语音 + 任务
      ▼
FastAPI server.py（鉴权、主任务记忆、清洗、TTS/ASR）
      │
      ▼
远程视觉模型（当前主路径：硅基流动 Qwen/Qwen3-VL-30B-A3B-Instruct，看图，无思考输出）
```

## 连续对话与危险提醒

两条 agent 通道共用一把服务端模型 Key，各自发起独立请求。普通话语在空闲通道间轮换；一条通道忙时，新的一句交给另一条。两条都忙时，网页最多暂存三句，队列满会明确提示。开始下一轮说话会停止旧播报，迟到的结果不能关闭新的录音或恢复旧任务。

通道共享已完成的短对话，也能看到前一条尚未回答的问题。网页仍使用当前按钮或手势开始说话，不必等待上一句模型返回；这不是常驻的免操作收音模式。断句静音窗口为 600 毫秒，避免 200 毫秒的小停顿把一句话截断。

手机滑动阈值按画面宽度的 4% 计算，并限制在 12–20 CSS 像素；触屏优先使用 Touch 事件，忽略同一操作产生的兼容 Pointer 事件。视频上方的透明手势层负责接收触摸，说话按钮区域也可以滑动，滑动后的兼容点击不会重复触发按钮。右滑取消当前寻找，上滑开启或确认，下滑关闭；左滑快速松手会开始一句录音，说完停顿自动结束，长时间按住则仍支持松手结束。输入框和连接设置不触发手势，多指触摸和系统中断会取消当前手势。

实时巡视保持原图比例，长边 640、低分辨率视觉输入和 192 token 预算；精确确认长边 1280、高分辨率输入和 512 token 预算。上一轮完成后间隔 100 毫秒采集最新帧，不积压巡视请求。巡视总期限 4 秒，精确确认 8 秒；过期结果不播报、不提交位置。明确的任务和确认语句不追加模型分类。设备中文声音优先，失败时回退云端。

首次打开 `/glasses/` 时会显示语音操作指南，可在连接设置中重新打开。允许手机浏览器使用摄像头和麦克风，等语音模式提示结束、页面开始收音后再说话。页面显示转写文字并在松手后恢复视觉识别。麦克风权限、无声输入和转写服务故障会给出不同提示。画面持续过暗或过亮时提供光线提示。

语音转写默认总等待上限为 8 秒；临时网络故障最多自动重试一次，鉴权和限流错误不重试。此上限用于避免接口故障时等待 30 秒，并不保证云端识别总能成功。

默认 `RISK_SECOND_REVIEW=0`，不再追加模型复核，也不借用另一通道等待审核。单次看图后本地规则检查风险、描述中的台阶等明确危险和移动承诺，优先返回停下与手杖确认提醒；没有检出障碍不能证明通道安全。双 agent 的轮换、共享任务、忙时分流、取消、迟到抑制和已有回答方向冲突检查保留。需要回退旧版时设 `RISK_SECOND_REVIEW=1`；`safety_review.status=disabled`、`approved=null` 表示没有独立复核，不是审核通过。

硅基流动看图、闲聊和 SenseVoice 语音识别可共用 `MODEL_API_KEY`。ASR 地址留空或与看图同源时会复用该 Key，并自动选 `FunAudioLLM/SenseVoiceSmall`；旧的 `whisper-1` 默认值会替换掉。不同平台的 ASR 必须单独配置密钥。语音服务的鉴权失败、限流和网络故障会显示服务错误，不会统一误报“没听清”；`/asr` 会返回结构化的 `detail.code` 和 `detail.message`。

网页停止录音后，浏览器转写若在音频转换或云端转写期间才返回，仍会立即提交当前这句话，并取消云端等待；两路结果只提交一次。取消录音或开始新一轮后，旧回调不会覆盖当前任务。

## 1. 安装

Python 3.10 或更高版本：

```bash
python -m venv .venv
```

Windows PowerShell：

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Linux/macOS：

```bash
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## 2. 配置远程模型

### 最简单方式：环境变量

Windows PowerShell：

```powershell
$env:MODEL_API_BASE_URL="https://你的服务地址/v1"
$env:MODEL_NAME="你的视觉模型ID"
$env:MODEL_API_KEY="你的API密钥"
python app.py
```

Linux/macOS：

```bash
export MODEL_API_BASE_URL="https://你的服务地址/v1"
export MODEL_NAME="你的视觉模型ID"
export MODEL_API_KEY="你的API密钥"
python app.py
```

`MODEL_API_BASE_URL` 应填写到 API 的版本根路径，例如以 `/v1` 结尾。程序会自动请求：

```text
{MODEL_API_BASE_URL}/chat/completions
```

如果填写的地址已经以 `/chat/completions` 结尾，程序会直接使用该完整地址。

### 多模型配置

编辑 `model_profiles.json`：

```json
{
  "default_profile": "primary",
  "profiles": {
    "primary": {
      "label": "主视觉模型",
      "provider": "openai_compatible",
      "base_url": "https://provider-a.example/v1",
      "model": "vision-model-a",
      "api_key_env": "MODEL_API_KEY"
    },
    "backup": {
      "label": "备用视觉模型",
      "provider": "openai_compatible",
      "base_url": "https://provider-b.example/v1",
      "model": "vision-model-b",
      "api_key_env": "BACKUP_MODEL_API_KEY"
    }
  }
}
```

再设置密钥：

```powershell
$env:MODEL_API_KEY="主模型密钥"
$env:BACKUP_MODEL_API_KEY="备用模型密钥"
```

启动后，“模型 API 选择”区域会显示 `primary` 和 `backup`。API 密钥不会返回给浏览器，也不会出现在 `/health` 或 `/models` 的响应中。

配置项：

| 字段 | 说明 |
|---|---|
| `provider` | 当前使用 `openai_compatible` |
| `base_url` | API 版本根地址或完整 chat-completions 地址 |
| `base_url_env` | 可选；存在该环境变量时覆盖 `base_url` |
| `model` | 默认视觉模型 ID |
| `model_env` | 可选；存在该环境变量时覆盖 `model` |
| `api_key_env` | 保存 API 密钥的环境变量名 |
| `timeout` | 请求超时秒数 |
| `max_tokens` | 最大输出 token 数 |
| `temperature` | 模型温度 |
| `headers` | 可选额外 HTTP 请求头 |
| `extra_body` | 可选附加请求体字段，适配兼容服务的扩展参数 |

不要把真实密钥写入 Git。优先使用环境变量。

## 3. 启动网页软件

```bash
python app.py --host 0.0.0.0 --port 7860
```

Windows 也可以运行：

```powershell
.\scripts\run_app.ps1
```

浏览器打开 `http://127.0.0.1:7860`。

常用参数：

```bash
python app.py \
  --config model_profiles.json \
  --profile primary \
  --api-url https://你的服务地址/v1 \
  --model 你的视觉模型ID \
  --port 7860
```

命令行参数与环境变量会覆盖当前选中配置。密钥建议只通过环境变量传入。

## 4. 启动本软件的 FastAPI 接口

```bash
python server.py --host 0.0.0.0 --port 8000
```

Windows：

```powershell
.\scripts\run_server.ps1
```

检查状态：

```bash
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/models
```

识别、语音、播报和记忆不再核对使用密码。监控页 `/monitor` 在设置了 `APP_TOKEN` 时仍要请求头 `X-App-Token`。部署步骤见仓库根目录 [`DEPLOY.md`](../DEPLOY.md)。

图片推理：

```bash
curl -X POST http://127.0.0.1:8000/infer \
  -F "image=@examples/entrance_01.jpg" \
  -F "question=入口在哪个方向？请先提醒风险。" \
  -F "model_profile=primary" \
  -F "mode=precise"
```

实时巡视把 `mode` 设为 `live`，可附带粗粒度 `distance_band`（一臂内 / 较近 / 较远 / 无法判断），播报仍不会出现米数。

可选语音合成。配置了 `DOUBAO_API_KEY` 时用豆包语音合成 2.0（小何），否则用 edge-tts 的晓晓：

```bash
curl -X POST http://127.0.0.1:8000/tts \
  -H "Content-Type: application/json" \
  -d '{"text":"注意前方有展示架。入口在右前方，请先停下确认。"}' \
  --output speech.mp3
```

临时切换同一服务中的另一个模型：

```bash
curl -X POST http://127.0.0.1:8000/infer \
  -F "image=@examples/entrance_01.jpg" \
  -F "question=请识别入口方向" \
  -F "model_profile=primary" \
  -F "model=另一个视觉模型ID"
```

## 5. Mock 模式

不调用任何模型，用于检查页面、摄像头、端口和语音播报：

```bash
python app.py --mock
```

## 5.1 测试页

硬件还没接上时，打开 `http://127.0.0.1:8000/bench/`。这一页用电脑或手机自己的摄像头把一帧和这句话交给 `/infer`，用来调说话。摄像头和测距板以后把 JPEG 送到同一个服务的 `POST /frame`，把毫米数送到 `POST /tof`，页面上能看到到没到，以及会说成刚好半臂、一臂远、较近还是较远。

这是测试页，不是以后戴上用的那一版。手机浏览器要开摄像头，地址需要是 https，或者用本机的 localhost。

## 6. 测试

```bash
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

测试不会访问外网，也不会调用真实模型 API。

## 7. 批量评测

将合法授权的测试图片放进 `examples/`，并与 `examples/cases.json` 文件名保持一致：

```bash
python benchmark.py --profile primary
```

结果输出到 `benchmark_results.json`。

## 项目结构

```text
app.py                  # Gradio 产品页面，可选模型配置
server.py               # 软件自身的 FastAPI 接口
model_api.py            # 远程模型 API 抽象、路由与请求实现
minicpmo_runner.py      # 业务解析、安全清洗和兼容入口
prompts.py              # 任务 Prompt 与 JSON 约束
model_profiles.json     # 多模型配置，不保存真实密钥
benchmark.py            # 场景批量评测
tests/                  # 不联网的单元测试
scripts/                # Windows/Linux 启动脚本
```

## 安全边界

本软件只提供环境信息辅助，不替代导盲杖、导盲犬、无障碍设施或人工协助。视觉模型可能产生误判；对于道路穿越、车辆、台阶和其他高风险环境，用户必须停下并使用可靠辅助方式再次确认。
测试链路启用 `APP_TOKEN` 时，`/frame`、`/tof`、`/status`、`/frame.jpg` 都需要 `X-App-Token`（或 Bearer）口令。测试页在连接设置里填写；固件直连云端时填写新增的 `APP_TOKEN` 常量，实际口令不要提交。未配置口令的本机调试行为保持不变。
眼镜页不再填写使用密码，也不会下发服务器口令。监控页单独使用 `APP_TOKEN`。

## MCP 接口

`/mcp` 提供看图、文字答疑和取消寻找工具。调用者使用独立 MCP 访问令牌，模型 Key 留在服务器；默认关闭。配置、客户端示例与验证范围见 [MCP.md](MCP.md)。


### 寻找与确认闭环

寻找语料和助手短句维护在 `services/search_dialogue.py`。识别与任务完成分开：

- `target_match=candidate`：有相似候选（如透明杯深色冰饮），保留候选方位，明确说明尚不能确认咖啡，询问是不是用户要找的。
- `target_visible=true`、`target_match=exact`、方向和置信度达标：`task.stage=located`，保留目标，询问用户是否找到。
- 用户说“找到了／拿到了／就是这杯”：`task.stage=completed`、`task.completed=true`、`task.found=true`，才结束寻找。
- 用户说“还是没找到／在哪里”：保留原目标重新定位，完成后也可恢复。“不是这个”排除当前候选。“不找了”仍取消。

`task.found` 和 `decision=done` 表示用户确认完成；视觉定位使用 `task.located` 和 `decision=located`。客户端不得用“看到桌子”或方向单独推断完成。新增识别字段缺失时保守继续寻找。双通道迟到回复和安全否决仍优先于定位，不沿用旧帧方向补全未确认目标。

`task.awaiting_confirmation` 可跨实时帧和闲聊保留，候选离开画面不自动等于否定。带标点、表情的「我还是没有找到。😔」及目标名称的纠正保留原任务；有候选上下文时「对，就是这个」可完成确认。最终寻找语料先清洗、再执行本地风险规则；回退开启旧复核时，拒绝会清除候选字段和等待状态。辅助人设与完整语料状态表见 [寻找对话与语料](../docs/寻找对话与语料.md)。

低延迟模型候选：豆包 Seed 2.0 Mini（`doubao-seed-2-0-mini-260428`），关闭深度思考；需用同一批场景测端到端 P50/P95、误认率和漏认率后再替换线上默认模型。本次未更改线上模型或密钥。


### 亲友联系与延迟观测

手机 `/glasses/` 提供独立的亲友设置和联系入口，摄像头关闭也能点按求助。姓名和电话仅保存在本机；点按或说“联系亲友”后，须在 30 秒内再次明确确认才打开 `tel:` 系统拨号入口。模型危险判断不能授予拨号许可。取消、过期、删除或修改联系人使原确认失效。拨号后暂停画面播报，返回点“继续识别”；网页不能确认电话已接通。

`/infer` 可选接收 `frame_age_ms`（采集后至请求发出前的毫秒数），返回 `expired` 与 `timings`（服务端、分类、视觉、画面年龄）。现有客户端不传时按 0 处理。手机本机 `state.metrics` 记录采集到返回、返回到实际开始播放的耗时；不上传联系人或电话。风险重复提示按障碍和方向在五秒内合并，新危险立即提醒。

有已接入测距数据的页面桥接器可发 `seenext:tof` 自定义事件，`detail={mm,capturedAt}`，时间为当前页面毫秒时间戳。仅有效、不到一秒且处于半臂内的读数触发本机提醒，不请求模型；无效、过期或较远读数不推断安全。此事件入口不代表测距硬件已完成上机验证。

同图实测脚本：`python scripts/benchmark_latency.py --images /path/to/private-test-images --model Qwen/Qwen3.8-27B --rounds 3 --output /tmp/latency-results.json`。凭据从服务器环境读取，图片和结果不要提交到仓库。模型配置的 `fast_moe`、`fast_8b` 仅作为可切换试验档位；以实际成功请求、误认和超时结果选型。Instruct 型号不发送其不支持的 `enable_thinking` 字段。

2026-12-06 在原服务器用同一组六个输入各跑三轮；输入包括咖啡照片裁剪、暗化版本及公开楼梯照片，不是六个独立道路场景。以下为服务器本机 `/infer` 耗时，P95 使用线性插值；不含手机上传、语音转写和实际朗读启动时间。

| 配置 | 有效返回 | P50 | P95 |
|---|---:|---:|---:|
| 原主线 Qwen3.8-27B，含独立复核 | 18/18 | 6250 ms | 10980 ms |
| 新流程 Qwen3.8-27B，无额外复核 | 15/18 | 4551 ms | 7928 ms |
| 新流程 Qwen3-VL-30B-A3B-Instruct | 18/18 | 1938 ms | 3387 ms |
| 新流程 Qwen3-VL-8B-Instruct | 14/18 | 3734 ms | 7608 ms |

原主线未启用新期限；新流程的无效返回包含超时或过期，因此该列不能直接理解为模型准确率。获选 30B-A3B 的简短巡视为 762–1293 ms，完整咖啡候选寻找为 2582–3727 ms；楼梯三轮均提醒停下，无法核实身份的咖啡保持候选。小样本不足以证明道路安全或泛化准确率，真机麦克风、拨号和测距硬件仍需验证。楼梯图片来源：[TU Dresden 公开页面](https://tu-dresden.de/studium/vor-dem-studium/uni-testen/master-tag/programm/fakultaet-mathematik)，测试照片不随仓库发布。
