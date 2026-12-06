# Glasses

看见下一步的眼镜方案都放在这个文件夹。正文仍是中文，文件名用英文。

| 文件 | 内容 |
|---|---|
| [soft-hardware-plan.md](soft-hardware-plan.md) | 现行软硬件策划：现在做到哪、下一步做什么、对外不要说什么 |
| [progress.md](progress.md) | 2026-11-02 硬件进度：样机接到哪，仓库里的固件草图到哪 |
| [hardware-plan-v1.md](hardware-plan-v1.md) | 3D 打印眼镜硬件策划：重量、充电、对标、三期 |
| [customer-talking-points-v1.md](customer-talking-points-v1.md) | 客户交流话术 |
| [neckband-plan-v1.md](neckband-plan-v1.md) | 挂脖眼镜详细方案 |
| [wiring-v1.md](wiring-v1.md) | 现在要焊的线：电池、IP5306、Super Mini、VL53L8CX、以后的摄像头 |
| [bringup-api.md](bringup-api.md) | 联调接口：摄像头 `POST /frame`，ESP32 `POST /tof` |
| [esp32-s3-cam/frame_bridge](esp32-s3-cam/frame_bridge/frame_bridge.ino) | ESP32-S3-CAM 拍摄 JPEG 并送到 `/frame` |
| [see-next-step-glasses-plan-v1.docx](see-next-step-glasses-plan-v1.docx) | 完整 Word 策划案 v1.1（含可换多模态、MemOS） |
| [memos-long-memory-plan-v1.md](memos-long-memory-plan-v1.md) | 与记忆张量 MemOS 合并：长期记忆层 |
| [tests/bringup-checklist.md](tests/bringup-checklist.md) | 样机上机检查。软件自动测试在仓库的 GitHub Actions |

相关代码在 `software/`：

- 手机接收 WiFi 图并调用网关：`software/android/`
- 测试页（本机摄像头调试，以及 `/frame`、`/tof` 的反馈）：`http://127.0.0.1:8000/bench/`
- 旧的本机摄像头演示：`software/server/static/glasses/`
- 打开旧演示：`http://127.0.0.1:8000/glasses/` 或 `https://watchapi.divesee.com/glasses/`
- 造型展示：`http://127.0.0.1:8000/glasses/look.html`
