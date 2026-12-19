# 看见下一步 · 摄像头和 ESP32 联调接口

## 新增硬件台与触摸接口（2026-12-06）

真实热点 IP 不一定是下文示例的 192.168.43.1，先核对。新手机应用安装后打开 `http://手机IP:8788/debug/`：预览最新相机画面、ToF 新鲜度、触摸状态和手机语音状态。`GET /frame.jpg` 返回最近 JPEG，`GET /status` 新增 `frame_seq`、`frame_age_ms`、`button_boot_id`、`button_seq`、`button_pressed`、`button_presses`、`button_age_ms`、`button_fresh`、`voice_status`。预览在云端忙时仍更新，不增加模型调用。

C3 使用 `hardware/esp32-c3/tof_touch/tof_touch.ino`，每次状态变化及约 800ms 心跳 `POST /button`：

```json
{"boot_id":"本次开机随机标识","seq":1,"pressed":true,"presses":1,"event_age_ms":0}
```

`seq` 每次稳定的按下/松开递增，`presses` 只在按下递增，`event_age_ms` 为最近一次按下经过的毫秒数。首包用作基线；重复心跳不触发语音，乱序包不覆盖新状态，旧事件不启动麦克风。调试时应等心跳在线后再触摸。手机应用点「启用镜腿语音」并授权麦克风，保持应用前台，轻触开始，再触结束；也可由系统语音服务自动结束。返回前台需要重新启用。此版使用手机麦克风和手机安装的系统语音服务，触摸板本身不录音。

电脑可直接运行 `python hardware/debug_hub.py --host 0.0.0.0`，固件接收地址改为电脑局域网 IP；同样支持 `/frame`（原始 JPEG）、`/tof`、`/button`、`/status`、`/frame.jpg` 和 `/debug/`，只调试数据，不调用模型。两个接收端都只应在可信热点内使用。

**接线以更新后的 [wiring-v1.md](wiring-v1.md) 为准；旧版 NCS 接 3V3 的建议已撤回，红板控制脚需核对实物电路。**

手机开热点并打开中转应用后，地址是 `http://192.168.43.1:8788`。摄像头和 ESP32 都连这个热点，各走各的接口。不要把摄像头的信号线接到 ESP32。

应用改过之后要重新安装，旧安装包里没有 `/tof` 和 `/status`。

---

## 1. 先看两边有没有到

浏览器或电脑打开：

```text
GET http://192.168.43.1:8788/status
```

返回示例：

```json
{
  "has_frame": false,
  "frame_bytes": 0,
  "tof_mm": null,
  "tof_fresh": false,
  "tof_age_ms": -1,
  "busy": false,
  "camera_on": false,
  "speech": ""
}
```

`has_frame` 变成 true，说明摄像头的图到了。`tof_fresh` 变成 true，说明 ESP32 的毫米数在 3 秒内到过。两边可以分开测，不必等另一边。

---

## 2. 摄像头 → `POST /frame`

约每 2.5 秒发一张 JPEG。必须带 `Content-Length`。

正文可以直接是 JPEG，以 `FF D8` 开头。也可以是 `multipart/form-data`，里面夹一张 JPEG。

```text
POST http://192.168.43.1:8788/frame
Content-Type: image/jpeg
```

| 返回 | 含义 | 摄像头该怎么做 |
|---|---|---|
| 202 `{"status":"forward"}` | 这一帧已经交给识别 | 等下一拍 |
| 204 | 先留下，这一拍不上传 | 等下一拍，不要排队 |
| 429 | 上一帧还在识别 | 丢掉这一帧，不要排队 |
| 400 | 不是 JPEG，或大于 2 MB | 检查输出是不是 JPEG |

图到了之后，手机才会把最近一次还新鲜的测距一起交给网关。网关字段是 `tof_mm`。用户听到的仍然是「一臂内 / 较近 / 较远」，不是毫米。

---

## 3. ESP32-C3 → `POST /tof`

程序在 `hardware/esp32-c3/tof_bridge/tof_bridge.ino`。

烧录前改热点名称、密码。`TEST_MM` 保持 0。只有接上 VL53L8CX 的读数函数之后，才会上传真实距离。要先证明网络通，临时把 `TEST_MM` 改成 `800`，看 `/status` 里 `tof_mm` 是否为 800，测完改回 0。

```text
POST http://192.168.43.1:8788/tof
Content-Type: application/json

{"mm":842}
```

纯文本 `842` 也可以。合法范围是 1 到 8000 毫米。0、负数和更大的数会返回 400，不会被当成距离。

超过 3 秒没有新数，下一帧识别不再带旧距离，避免人已经走开还在说「一臂内」。

串口 115200。上电后应看到热点是否连上，以及 `POST /tof` 的 HTTP 状态码。`200` 是手机收下了。

I2C：SDA 是 GPIO6，SCL 是 GPIO7，7 位芯片地址 `0x29`。扫不到时先按更新后的 `wiring-v1.md` 核对模块接口电平、模式配置和启用脚，不直接将控制脚拉到 3V3。

---

## 4. 一条链路通了是什么样

1. `/status` 里 `has_frame` 为 true。
2. `/status` 里 `tof_fresh` 为 true。
3. 眼镜浏览器打开 `http://192.168.43.1:8788/`，能听到一句短话。
4. 话里没有毫米、米或步。

摄像头还没到、电池还没做时，第 1 步做不成。ESP32 可以先单独把 `/tof` 打通。
