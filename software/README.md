# 软件

| 路径 | 内容 |
|---|---|
| [miniprogram/](miniprogram/README.md) | 小程序并排取景与大字辅助入口；开发者工具打开这一层 |
| [android/](android/README.md) | 手机本地程序。眼镜把画面送到这里，人在手机网页上说话和听，再交给云端识别 |
| [server/](server/README.md) | 识别网关。`/bench/` 是测试页，`/glasses/` 仍是旧的本机摄像头演示 |
| [DEPLOY.md](DEPLOY.md) | 部署 |
| [docs/看见下一步_软件技术文档_v1.7.md](docs/看见下一步_软件技术文档_v1.7.md) | 软件技术文档 v1.7 |
| [docs/看见下一步_当前判定说明.md](docs/看见下一步_当前判定说明.md) | 当前识别、记忆和两端页面的判定 |

本地测试（在 `server` 目录）：

```powershell
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

改 `server/` 的 Pull Request 会在 GitHub 上跑同一组测试。密钥放在 `server/.env`，不要提交。
