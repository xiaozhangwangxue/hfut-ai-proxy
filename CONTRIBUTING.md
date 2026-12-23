# 贡献指南 / Contributing

感谢关注 **HFUT-AI-Proxy**！欢迎通过 Issue 和 Pull Request 参与改进。

## 开发环境

```bash
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m unittest discover -s tests
python app.py
```

## 提交前检查

1. 运行核心单元测试：`python -m unittest discover -s tests`
2. 确认没有提交任何个人学号、密码、Cookie、API Key 或本地日志（`.env` / `.cookie` / `*.log`）。
3. 保持界面与文档简洁清晰，勿在公开仓库引入私人域名或内网敏感凭证。
