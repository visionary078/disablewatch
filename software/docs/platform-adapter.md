# 跨平台适配接口

这份文档定义手机、网页和未来 iOS 客户端共同使用的边界。平台代码可以不同，硬件和云端看到的 HTTP 字段保持一致。Android 目前是参考实现；iOS、Web 或小程序只要实现同一组接口，就可以接入同一套摄像头、ToF 和触摸控制链路。

## 适配层怎么分工

平台适配层只负责四件事：接收硬件事件、保存最近一帧和测距值、把控制动作转成手机上的语音/识别能力、向界面提供统一状态。相机和 ToF 不需要知道 Android 类名，也不应该直接调用平台 UI。

- **硬件层**：ESP32-CAM 上传 JPEG；ESP32-C3 上传 ToF 毫米值和触摸事件。
- **平台接收层**：监听本地 HTTP，维护最近状态，并把识别请求转给云端。
- **系统能力层**：调用 Android SpeechRecognizer、iOS Speech/AVAudioSession，或 Web 的 Web Speech API；没有麦克风模块时使用手机麦克风。
- **界面层**：显示相机预览、ToF 新鲜度、按钮状态、语音状态和识别结果。

Android 的实现位于 `software/android/app/src/main/java/com/seenext/phonehub/`。跨平台代码应依赖下面的协议，不要依赖 `HubServer`、`TouchControlState` 或其他 Android 类名。

## 统一 HTTP 接口

接口默认由手机或电脑上的本地接收服务提供，示例地址为 `http://<平台设备IP>:8788`。如果服务启用了 `APP_TOKEN`，所有业务请求带 `X-App-Token` 或 `Authorization: Bearer <token>`。

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `POST` | `/frame` | 摄像头上传 JPEG；正文可为 `image/jpeg` 或包含 JPEG 的 multipart |
| `POST` | `/tof` | 上传 ToF 测距，正文为 `{"mm":842}` 或纯文本毫米值 |
| `POST` | `/button` | 上传独立按钮状态和按下次数 |
| `POST` | `/control` | 上传触摸 C3 的开机、语音和精准识别动作 |
| `POST` | `/say` | 平台语音识别得到文字后，直接提交一次精准识别 |
| `GET` | `/status` | 读取硬件和平台联调状态 |
| `GET` | `/speech` | 读取最近一次播报、方向、风险和错误 |
| `GET` | `/frame.jpg` | 读取最近一张相机 JPEG |
| `POST` | `/infer` | 云端识别接口；平台通常通过网关调用 |

`/status` 至少应提供 `has_frame`、`frame_seq`、`frame_age_ms`、`tof_mm`、`tof_fresh`、`tof_age_ms`、`button_pressed`、`button_presses`、`button_fresh`、`voice_status`、`device_enabled` 和 `precise_active`。这样调试页无需知道硬件串口细节，也能同时显示三个模块。

## 触摸控制协议

触摸 C3 向 `/control` 发送以下 JSON：

```json
{
  "boot_id": "本次开机随机标识",
  "seq": 12,
  "action": "precise_toggle",
  "enabled": true,
  "event_age_ms": 0
}
```

`action` 的取值为：

- `state`：开机后的同步基线，不触发语音或识别。
- `voice_start` / `voice_stop`：长按开始和结束手机语音输入。
- `power_on` / `power_off`：短按切换软件待机状态。
- `precise_toggle`：双击切换精准识别；第一次归一化成 `precise_start`，第二次归一化成 `precise_cancel`。
- `precise_start` / `precise_cancel`：平台内部已经归一化的动作，也可由其他客户端直接发送。

平台必须按 `boot_id + seq` 去重，拒绝负序号和过期事件。新 `boot_id` 的第一包只作为状态基线，不能自动打开麦克风或启动识别。取消精准识别后，已经在后台返回的旧结果必须根据控制序号或 epoch 丢弃。

## Android、iOS 和 Web 的实现约定

**Android** 使用前台接收服务监听 8788，`TouchVoiceController` 负责手机麦克风和页面提示。应用应在运行时申请录音权限，并在离开前台时停止录音。手机没有可用系统语音服务时，仍应保留按钮、ToF、相机预览和文字测试路径。

**iOS** 可以使用 `NWListener` 或本地网络框架提供同样的 HTTP 接口，使用 `AVAudioSession` 加 `SFSpeechRecognizer` 完成长按语音输入。需要声明本地网络和麦克风/语音识别权限；后台任务只负责短请求和状态同步，不能假设后台持续录音。精准识别仍调用 `/infer` 的 `mode=precise`。

**Web/小程序** 可以复用 `/status`、`/frame.jpg`、`/speech` 和 `/say`。浏览器端的麦克风权限、自动播放限制和小程序网络白名单由各自平台处理；这些限制不应改变硬件事件字段。页面应把 `precise_active` 和 `voice_status` 直接映射为用户可见状态。

## 相机、ToF 和电源边界

摄像头独立上传 JPEG，不把信号线接到 ToF C3。ToF C3 只上传毫米值；超过约 3 秒没有新值时，平台将 `tof_fresh` 置为 false，不把旧距离带入下一帧识别。电池和升压模块只提供经过实测的公共电源，调试时一块板只选电脑 USB 或外部 5V 其中一路，避免 USB 反向供电。

硬件焊接、电压和防反灌约束见 [硬件接线说明](../../hardware/wiring-v1.md)，串口和 HTTP 联调步骤见 [硬件接口](../../hardware/bringup-api.md)。真机安装、相机供电、ToF 窗口无遮挡和 iOS 权限仍需在目标设备上验证。
