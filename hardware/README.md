# Glasses

看见下一步的眼镜方案都放在这个文件夹。正文仍是中文，文件名用英文。

| 文件 | 内容 |
|---|---|
| [soft-hardware-plan.md](soft-hardware-plan.md) | 现行软硬件策划：现在做到哪、下一步做什么、对外不要说什么 |
| [hardware-plan-v1.md](hardware-plan-v1.md) | 3D 打印眼镜硬件策划：重量、充电、对标、三期 |
| [customer-talking-points-v1.md](customer-talking-points-v1.md) | 客户交流话术 |
| [neckband-plan-v1.md](neckband-plan-v1.md) | 挂脖眼镜详细方案 |
| [wiring-v1.md](wiring-v1.md) | 现在要焊的线：电池、IP5306、Super Mini、VL53L8CX、以后的摄像头 |
| [debug_hub.py](debug_hub.py) | 电脑本地硬件调试：画面、ToF、触摸心跳；无需模型 |
| [esp32-c3/tof_touch/tof_touch.ino](esp32-c3/tof_touch/tof_touch.ino) | C3 测距与 GPIO3 触摸输入，独立采样、事件去重 |
| [esp32-cam/camera_test/camera_test.ino](esp32-cam/camera_test/camera_test.ino) | AI Thinker 布局 ESP32-CAM，JPEG 上传到接收端 |
| [bringup-api.md](bringup-api.md) | 联调接口：摄像头 `POST /frame`，ESP32 `POST /tof` |
| [esp32-s3-cam/frame_bridge](esp32-s3-cam/frame_bridge/frame_bridge.ino) | ESP32-S3-CAM 拍摄 JPEG 并送到 `/frame` |
| [see-next-step-glasses-plan-v1.docx](see-next-step-glasses-plan-v1.docx) | 完整 Word 策划案 v1.1（含可换多模态、MemOS） |
| [memos-long-memory-plan-v1.md](memos-long-memory-plan-v1.md) | 与记忆张量 MemOS 合并：长期记忆层 |
| [tests/bringup-checklist.md](tests/bringup-checklist.md) | 样机上机检查。软件自动测试在仓库的 GitHub Actions |

相关代码在 `software/`：

- 手机接收 WiFi 图并调用网关：`software/android/`
- 旧的本机摄像头演示：`software/server/static/glasses/`
- 打开旧演示：`http://127.0.0.1:8000/glasses/` 或 `https://watchapi.divesee.com/glasses/`
- 造型展示：`http://127.0.0.1:8000/glasses/look.html`

## 两块 C3 的 USB 联调

运行 `python hardware/debug_hub.py --touch-port COM6 --tof-port COM7`，打开 `http://127.0.0.1:8788/debug/`。需要 `pyserial`（`python -m pip install pyserial`）。页面可选串口、断开重连，显示真实 ToF 毫米数、变化趋势、触摸/长短按事件、工作/待机及最近串口日志；数据过期不会继续当实时值。每个串口同时只能由一个程序打开。

ToF 使用 `esp32-c3/tof_usb/` 中的 USB 调试固件，GPIO6=SDA、GPIO7=SCL、0x29，沿用原驱动接口；不依赖 WiFi。触摸使用 `esp32-c3/touch_control/`，GPIO3，长按约650ms开始语音、松开结束；双击进入精确识别，再双击取消。单击等待350ms双击判定后切换工作/待机。软件待机不切断板子电源。

摄像头区域已接好 JPEG `/frame` 接收和 `/frame.jpg` 预览。ESP32-CAM 下载底座的 USB 是供电/烧录串口，不会自动成为电脑摄像头；后续需让相机固件向电脑的局域网IP:8788/frame上传JPEG，并以 `--host 0.0.0.0` 运行接收端。相机未枚举或未发图时页面显示等待。

COM7 在 2026-12-06 切换 USB 固件前，已对将覆盖的前512KB区域备份并核验MD5；备份保存在本机忽略目录 `tests/.device-backups/com7-original-prefix-512k.bin`。新程序只写至0x6BFFF以内，其余Flash保持原状。恢复原程序时先在页面断开COM7，再用 esptool 将该备份写回地址0；不要把它当作完整4MB镜像。

2026-12-06 本机联调结果：COM6 触摸短按/长按/松开事件已实测；COM7 初始化成功并持续返回16区测距数据，期间出现少量有效值，但多数为目标状态4（一致性检查未通过），尚未验证20–50cm目标下的稳定测距。相机底座红灯亮，Windows仍未枚举新USB串口，摄像头预览未上机验证。状态定义参见 [ST UM3109 第17页](https://www.st.com/resource/en/user_manual/um3109-a-guide-for-using-the-vl53l8cx-lowpower-highperformance-timeofflight-multizone-ranging-sensor-stmicroelectronics.pdf#page=17)。硬件台10项测试、JS语法检查、ToF固件编译与烧录校验通过；页面已在本机浏览器检查。
