# MCP 接入

服务端现在提供 Streamable HTTP 接口 `/mcp`，与现有 FastAPI 服务使用同一个地址和端口。模型 API Key 仅配置在服务器，调用者只拿自己的 MCP 访问令牌。

## 服务端配置

安装更新后的依赖：

```sh
pip install -r requirements-server.txt
```

服务器继续配置 `MODEL_API_KEY`。网页不再使用 `APP_TOKEN`。另设置：

```sh
export MCP_CLIENT_TOKENS='{"alice":"replace-with-an-independent-random-token-at-least-32-chars","bob":"replace-with-a-different-independent-random-token-at-least-32-chars"}'
export MCP_ALLOWED_HOSTS='localhost,localhost:*,127.0.0.1,127.0.0.1:*,mcp.example.com'
python server.py --host 127.0.0.1 --port 8000
```

示例令牌必须替换。可用 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 为每个调用者生成独立令牌，把实际值写入服务器环境变量，不提交到 Git。`MCP_CLIENT_TOKENS={}` 时接口关闭，返回 503。令牌不足 32 字符、重复，或与模型 Key 相同会阻止启动。

对外使用 HTTPS，并将 `MCP_ALLOWED_HOSTS` 配成实际域名；非标准端口须带端口。保留 Host/Origin 校验。网页 MCP 客户端还需准确配置 `MCP_ALLOWED_ORIGINS`，当前没有启用跨域 CORS，浏览器直连需要部署方另行配置受信来源。

更新或撤销某个调用者：修改对应令牌条目，重启服务。调用方会话按名字隔离；更换令牌、保持名字可以保留会话身份。

## 客户端配置

适用于支持远程 Streamable HTTP 和自定义 Authorization 请求头的 MCP 客户端：

```json
{
  "mcpServers": {
    "see-next-step": {
      "url": "https://mcp.example.com/mcp",
      "headers": {"Authorization": "Bearer <只给该调用者的MCP令牌>"}
    }
  }
}
```

具体配置入口随客户端而异。这里只有独立 Bearer 令牌认证，没有 OAuth 登录/动态注册；仅支持 OAuth 的客户端需要另外接入授权服务。不要把令牌放在网址里，也不要把 `MODEL_API_KEY` 交给调用者。

## 可用工具

MCP 会话编号用调用者独立令牌参与 HMAC 计算。匿名网页请求不能只根据调用者名字和会话名称推算编号，从而覆盖或取消 MCP 任务。更换调用者令牌会开始新的会话。

| 工具 | 输入与用途 |
|---|---|
| `analyze_image` | 必填 `image_base64`（不含 data URL 前缀）；可选 `spoken_text`、`session_id`、`mime_type`、`mode`、`tof_mm`。复用 `/infer` 的寻找、方向、播报及丢帧规则。图片格式为 JPEG、PNG 或 WEBP，沿用上传上限。 |
| `ask_question` | `text` 与可选 `session_id`。文字答疑，不用虚构照片代替视觉输入。 |
| `cancel_task` | 可选 `session_id`。只取消该调用者对应会话的寻找，旧请求不会恢复任务。 |

没有模型 Key 参数，没有任意模型地址参数，也不返回服务器口令或原始模型响应。两个调用者即使提交相同的 `session_id`，也不能读取或取消彼此的任务。

## 验证范围

自动测试覆盖 MCP 初始化、列工具、真实协议工具调用、独立令牌鉴权、调用方隔离、取消、非法图片、上传限制和 Host/Origin 检查。测试使用 Mock 模型，没有消耗付费模型额度。尚未部署到公网或用外部 MCP 客户端做实网联调。

协议实现采用 [官方 MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)，与 FastAPI 共用生命周期，启动会话管理器后才接收请求。
