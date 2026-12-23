# 安全说明 / Security Policy

## 凭据与隐私保护

- **本地加密**：在 Windows 上，用户的统一身份认证密码通过系统原生 DPAPI（`CryptProtectData`）按当前 Windows 登录用户加密后存于 `%LOCALAPPDATA%\HFUT-AI-Proxy\config.json`，不会明文落盘，也无法在其他用户或机器上解密。
- **纯本地通信**：所有登录请求与大模型转发请求均直接在用户本机与学校 WebVPN (`webvpn.hfut.edu.cn`) 之间完成，不经过任何第三方中转服务器。
- **请勿上传敏感文件**：提交 Issue 或 PR 时，请勿附带 `.cookie`、`config.json`、抓包截图中的 Cookie/Token 或 API Key。

## 漏洞反馈

如发现安全问题，请通过 GitHub Security Advisories 或私信仓库维护者报告，勿在公开 Issue 中直接贴出可利用的凭据细节。
